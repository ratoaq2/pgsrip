"""Create a small copy of a VobSub track that can reproduce a bug without sharing the media.

The new `.sub` data has only the SPUs of the timestamps of the track, each one in its packets with their pack
headers. The packets of the other tracks are not copied. The RLE image of each SPU is replaced, and the SPU keeps
its size: the positions of the fields and of the control sequences do not change. The new `.idx` data has only
the track, with the new file position of each SPU.
"""

from __future__ import annotations

import logging
import re
import typing

import numpy as np
import numpy.typing as npt

from pgsrip.formats.scrub import Redaction, ScrubError, ScrubStats, synthetic_image, to_runs
from pgsrip.formats.vobsub import (
    FIRST_SUBSTREAM_ID,
    ID_PATTERN,
    TIMESTAMP_PATTERN,
    Idx,
    IdxTrack,
    decode_rle_image,
    find_track,
    join_packets,
    make_lut,
    read_control,
    read_idx,
    read_spu,
    spu_packets,
)

logger = logging.getLogger(__name__)

#: the longest run of a 2-bit RLE code
MAX_RUN_LENGTH = 0xFF
FILEPOS_PATTERN = re.compile(r'(filepos:\s*)[0-9a-fA-F]+')
#: not a start code: `read_spu` stops at these bytes
STOP = b'\xff' * 6

Rows = typing.Sequence[typing.Sequence[tuple[int, int]]]


def encode_field(rows: Rows) -> bytes:
    """Encode rows of (pixel value, length) runs as 2-bit RLE data. The last run of a row goes to its end."""
    nibbles: list[int] = []
    for row in rows:
        for number, (value, length) in enumerate(row):
            if number == len(row) - 1:
                # the length 0: to the end of the line
                nibbles += [0, 0, 0, value]
                continue

            while length > 0:
                run = min(length, MAX_RUN_LENGTH)
                code = run << 2 | value
                count = 1 if run < 0x4 else 2 if run < 0x10 else 3 if run < 0x40 else 4
                nibbles += [code >> 4 * shift & 0x0F for shift in reversed(range(count))]
                length -= run

        # each line ends on a byte boundary
        nibbles += [0] * (len(nibbles) % 2)

    return bytes(high << 4 | low for high, low in zip(nibbles[::2], nibbles[1::2], strict=True))


def synthetic_values(
    spu: bytes, offsets: tuple[int, int], width: int, height: int, lut: tuple[int, ...], index: int
) -> npt.NDArray[np.uint8] | None:
    """Placeholder text in the ink box of the original image, or None when the colors have no ink.

    The text is in the ink box, so its RLE data has about the size of the original one.
    """
    color = next((value for value in (1, 2, 3) if lut[value] == 0), None)
    if color is None or lut[0] == 0:
        return None

    ink = decode_rle_image(spu, offsets, width, height, lut) == 0
    rows, cols = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
    values = np.zeros((height, width), dtype=np.uint8)
    if len(rows):
        top, bottom, left, right = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
        values[top:bottom, left:right] = synthetic_image(int(right - left), int(bottom - top), color, index)
    return values


def redact_spu(spu: bytes, index: int, redaction: Redaction, palette: list[tuple[int, int, int]] | None) -> bytes:
    """The SPU with no original image, with the same size.

    `spu` is the payload of the packets: it can continue after the SPU size. Only the 2 positions at its start and the
    bytes that `read_control` reads stay. All the other bytes are 0, which decode as blank lines: when the SPU is
    corrupted, any of them can be image data.
    """
    original = spu[: int.from_bytes(spu[:2], 'big')]
    control = read_control(original)
    kept = control.read | set(range(4))
    data = bytearray(value if position in kept else 0 for position, value in enumerate(spu))

    area, offsets, colors, alphas = control.area, control.offsets, control.colors, control.alphas
    if redaction != Redaction.SYNTHETIC or offsets is None or colors is None or alphas is None:
        return bytes(data)
    if area is None or area.width <= 0 or area.height <= 0:
        return bytes(data)

    values = synthetic_values(original, offsets, area.width, area.height, make_lut(colors, alphas, palette), index)
    if values is None:
        return bytes(data)

    rows = [to_runs(row) for row in values]
    fields = [encode_field(rows[field::2]) for field in range(2)]
    places = [i for start, field in zip(offsets, fields, strict=True) for i in range(start, start + len(field))]
    # the text cannot replace a byte that stays, a byte of the other field, or a byte after the SPU
    if len(set(places)) < len(places) or not set(places) <= set(range(len(original))) - kept:
        logger.debug('Placeholder text does not fit in the SPU %d, using a blank image', index)
        return bytes(data)

    for place, value in zip(places, b''.join(fields), strict=True):
        data[place] = value
    return bytes(data)


def write_idx(idx_data: bytes, idx: Idx, track: IdxTrack, positions: list[int | None]) -> bytes:
    """The `.idx` data with only the track. Each timestamp gets its new file position, or is removed for None.

    The lines that `read_idx` ignores stay: they can be the bug.
    """
    # the identity, not the equality: 2 tracks of an idx can have the same values
    selected = next(number for number, t in enumerate(idx.tracks) if t is track)
    current = -1
    timestamp = 0
    lines = []
    for line in idx_data.decode('latin-1').splitlines(keepends=True):
        key, _, value = line.strip().partition(':')
        key, value = key.strip().lower(), value.strip()
        if key == 'id' and ID_PATTERN.match(value):
            current += 1
        if current not in (-1, selected):
            continue

        if key == 'timestamp' and current == selected and TIMESTAMP_PATTERN.match(value):
            position = positions[timestamp]
            timestamp += 1
            if position is None:
                continue
            line = FILEPOS_PATTERN.sub(rf'\g<1>{position:09x}', line)
        lines.append(line)

    return ''.join(lines).encode('latin-1')


def scrub_vobsub(
    idx_data: bytes,
    sub_data: bytes,
    index: int,
    name: str,
    redaction: Redaction = Redaction.ALL,
    keep_images: typing.Container[int] = frozenset(),
    only: typing.Container[int] | None = None,
) -> tuple[bytes, bytes, ScrubStats]:
    """Scrub the idx track with this index. Return the new `.idx` and `.sub` data.

    The subtitles in keep_images keep their images. only, when it is given, selects the subtitles that are written.
    A subtitle is the number of its timestamp in the track, like `Item.index`.
    """
    idx = read_idx(idx_data, name)
    track = find_track(idx, index)
    if track is None:
        raise ScrubError(f'No track with index {index} in the idx')

    substream_id = FIRST_SUBSTREAM_ID + track.index
    sub = bytearray()
    positions: list[int | None] = []
    #: the SPU of each written subtitle, to check the result
    expected: list[int] = []
    redacted = 0
    for number, (_, position) in enumerate(track.entries):
        if only is not None and number not in only:
            positions.append(None)
            continue

        packets = spu_packets(sub_data, position, substream_id)
        spu = join_packets(sub_data, packets)
        if packets and redaction != Redaction.NONE and number not in keep_images:
            spu = redact_spu(spu, number, redaction, idx.palette)
            redacted += 1

        # a subtitle with no SPU points after the end of the new data, like the original one
        positions.append(len(sub) if packets else -1)
        original = read_spu(sub_data, position, substream_id)
        expected.append(len(original))
        start = 0
        for packet in packets:
            length = packet.end - packet.payload
            sub += sub_data[packet.start : packet.pes + 4]
            # the real length: the header of a packet cut at the end of the file still gives the full length
            sub += (packet.end - packet.pes - 6).to_bytes(2, 'big')
            sub += sub_data[packet.pes + 6 : packet.pes + 9]
            # the header data: only the PTS stays (5 bytes). With a wrong length, the other bytes can be image data.
            header = sub_data[packet.pes + 9 : packet.payload - 1]
            sub += header[:5].ljust(len(header), b'\xff')
            sub += sub_data[packet.payload - 1 : packet.payload] + spu[start : start + length]
            start += length
        if packets and (len(original) < 2 or len(original) < int.from_bytes(original[:2], 'big')):
            # a truncated SPU: the read stops here, and does not continue in the next SPU
            sub += STOP

    positions = [len(sub) if position == -1 else position for position in positions]
    new_idx = write_idx(idx_data, idx, track, positions)
    verify(new_idx, bytes(sub), name, expected)

    written = len(expected)
    stats = ScrubStats(len(track.entries), written, written, redacted, len(new_idx) + len(sub), 'subtitles')
    return new_idx, bytes(sub), stats


def verify(idx_data: bytes, sub_data: bytes, name: str, expected: list[int]) -> None:
    """Raise ScrubError when the new data does not give an SPU of the same size for each subtitle."""
    tracks = read_idx(idx_data, name).tracks
    if len(tracks) != 1:
        raise ScrubError(f'The scrubbed idx has {len(tracks)} tracks instead of 1')

    track = tracks[0]
    found = [len(read_spu(sub_data, position, FIRST_SUBSTREAM_ID + track.index)) for _, position in track.entries]
    if found != expected:
        raise ScrubError(f'The scrubbed data does not give the same {len(expected)} subtitles')
