"""VobSub (DVD subtitles): the `.idx` text index and the `.sub` MPEG-2 program stream.

The `.idx` gives the palette, and for each track its language, its `index`, and the time and the file
position of each subtitle. At each file position, the `.sub` has the PES packets of one SPU (subtitle
picture) of the substream `0x20 + index`. An SPU has a 2-bit RLE image and control sequences.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import typing

import numpy as np
import numpy.typing as npt

from pgsrip.formats.item import MAX_END_FIX_GAP_MS, MIN_INK_LUMINANCE, Item
from pgsrip.utils import format_time

logger = logging.getLogger(__name__)

#: the delay of a control sequence counts units of 1024 ticks of a 90 kHz clock
DELAY_UNIT_MS = 1024 / 90
#: the largest delay (12 minutes) of a stop command: the subtitle has no end time. ffmpeg writes it.
NO_STOP_DELAY = 0xFFFF
#: the substream id of the idx track with index 0
FIRST_SUBSTREAM_ID = 0x20
PACK_START_CODE = 0xBA
PRIVATE_STREAM_1 = 0xBD

TIMESTAMP_PATTERN = re.compile(r'^(-)?(\d+):(\d+):(\d+):(\d+),\s*filepos:\s*([0-9a-fA-F]+)$')
DELAY_PATTERN = re.compile(r'^([+-])?(\d+):(\d+):(\d+):(\d+)$')
ID_PATTERN = re.compile(r'^([^,]*),\s*index:\s*(\d+)$')


@dataclasses.dataclass
class IdxTrack:
    """A track of a `.idx` file: its language code, its index, and the (time in ms, file position) of each SPU."""

    language: str | None
    index: int
    entries: list[tuple[int, int]] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Idx:
    #: 16 (red, green, blue) colors, or None (an old idx has no palette)
    palette: list[tuple[int, int, int]] | None
    tracks: list[IdxTrack]


def to_ms(hours: str, minutes: str, seconds: str, ms: str) -> int:
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(ms)


def read_idx(data: bytes, name: str) -> Idx:
    """Parse a `.idx` file. A line that cannot be read is ignored, with a warning."""
    palette: list[tuple[int, int, int]] | None = None
    tracks: list[IdxTrack] = []
    delay = 0
    # the idx has ASCII values. Its comments can have any 8-bit encoding.
    for number, line in enumerate(data.decode('latin-1').splitlines(), start=1):
        key, _, value = line.strip().partition(':')
        key, value = key.strip().lower(), value.strip()
        if not key or key.startswith('#'):
            continue

        if key == 'palette':
            try:
                colors = [int(c.strip(), 16) for c in value.split(',')]
            except ValueError:
                colors = []
            if len(colors) == 16:
                palette = [(c >> 16 & 0xFF, c >> 8 & 0xFF, c & 0xFF) for c in colors]
            else:
                logger.warning('%s Ignoring the palette of line %d: %s', name, number, value)
        elif key == 'id':
            match = ID_PATTERN.match(value)
            if match:
                language = match.group(1).strip()
                tracks.append(IdxTrack(language if language and language != '--' else None, int(match.group(2))))
                delay = 0
            else:
                logger.warning('%s Ignoring the track of line %d: %s', name, number, value)
        elif key == 'delay':
            match = DELAY_PATTERN.match(value)
            if match:
                sign = -1 if match.group(1) == '-' else 1
                delay += sign * to_ms(*match.group(2, 3, 4, 5))
            else:
                logger.warning('%s Ignoring the delay of line %d: %s', name, number, value)
        elif key == 'timestamp':
            match = TIMESTAMP_PATTERN.match(value)
            if match and tracks:
                sign = -1 if match.group(1) else 1
                time = sign * to_ms(*match.group(2, 3, 4, 5)) + delay
                tracks[-1].entries.append((time, int(match.group(6), 16)))
            else:
                logger.warning('%s Ignoring the timestamp of line %d: %s', name, number, value)

    return Idx(palette, tracks)


class Packet(typing.NamedTuple):
    """A packet of an SPU in the `.sub` data: its bytes, with the pack header before it, and its SPU bytes."""

    start: int
    end: int
    #: the position of the PES header
    pes: int
    #: the position of the first SPU byte, after the substream id
    payload: int


def spu_packets(data: bytes, position: int, substream_id: int) -> list[Packet]:
    """The PES packets of the SPU that starts at the file position, in the substream.

    The packets are shorter than the SPU size when the data is corrupted or truncated.
    """
    packets: list[Packet] = []
    spu_length = 0
    size: int | None = None
    pack: int | None = None
    i = position
    while i + 6 <= len(data) and (size is None or spu_length < size):
        if data[i : i + 3] != b'\x00\x00\x01':
            break

        code = data[i + 3]
        if code == PACK_START_CODE:
            pack = i
            # MPEG-2: 14 bytes and the stuffing bytes. MPEG-1: 12 bytes.
            i += 14 + (data[i + 13] & 0x07) if i + 13 < len(data) and data[i + 4] & 0xC0 == 0x40 else 12
            continue

        start = i if pack is None else pack
        pack = None
        pes = i
        length = int.from_bytes(data[i + 4 : i + 6], 'big')
        packet = data[i + 6 : i + 6 + length]
        end = i + 6 + len(packet)
        i += 6 + length
        if code != PRIVATE_STREAM_1 or len(packet) < 3:
            continue

        # the MPEG-2 PES header: 2 flag bytes, the header data length, the header data
        payload = packet[3 + packet[2] :]
        if not payload or payload[0] != substream_id:
            continue

        packets.append(Packet(start, end, pes, end - len(payload) + 1))
        spu_length += len(payload) - 1
        if size is None and spu_length >= 2:
            size = int.from_bytes(join_packets(data, packets)[:2], 'big')

    return packets


def join_packets(data: bytes, packets: list[Packet]) -> bytes:
    return b''.join(data[p.payload : p.end] for p in packets)


def read_spu(data: bytes, position: int, substream_id: int) -> bytes:
    """The SPU that starts at the file position: the payloads of its PES packets, in the substream.

    The result is shorter than the SPU size when the data is corrupted or truncated.
    """
    spu = join_packets(data, spu_packets(data, position, substream_id))
    return spu[: int.from_bytes(spu[:2], 'big')] if len(spu) >= 2 else spu


class Area(typing.NamedTuple):
    left: int
    top: int
    width: int
    height: int


@dataclasses.dataclass
class Control:
    """The values of the control sequences of an SPU. The delays are in units of `DELAY_UNIT_MS`."""

    start: int | None = None
    stop: int | None = None
    #: the palette index of each pixel value 0 (background), 1 (pattern), 2 and 3 (emphasis)
    colors: tuple[int, int, int, int] | None = None
    #: the alpha (0 is transparent, 15 is opaque) of each pixel value
    alphas: tuple[int, int, int, int] | None = None
    area: Area | None = None
    #: the position of the RLE data of the top field and of the bottom field, in the SPU
    offsets: tuple[int, int] | None = None
    #: why the parse stopped before its end, for a corrupted SPU
    error: str | None = None
    #: the positions of the bytes that the parser read. `scrub_vobsub` does not change these bytes.
    read: set[int] = dataclasses.field(default_factory=set)


def nibbles(b1: int, b2: int) -> tuple[int, int, int, int]:
    """The 4 nibbles of 2 bytes, for the pixel values 0 to 3: the last nibble is for the value 0."""
    return b2 & 0x0F, b2 >> 4, b1 & 0x0F, b1 >> 4


def read_control(spu: bytes) -> Control:
    """Parse the control sequences of an SPU. Keep the first start and the first stop after it.

    After a bad command, the parse continues at the next sequence: the length of the bad command is not known.
    """
    control = Control()
    position = int.from_bytes(spu[2:4], 'big')
    seen: set[int] = set()
    while position not in seen and position + 4 <= len(spu):
        seen.add(position)
        control.read.update(range(position, position + 4))
        delay = int.from_bytes(spu[position : position + 2], 'big')
        next_position = int.from_bytes(spu[position + 2 : position + 4], 'big')
        i = position + 4
        while i < len(spu):
            command = spu[i]
            control.read.add(i)
            if command == 0xFF:
                break

            arguments = {0x03: 2, 0x04: 2, 0x05: 6, 0x06: 4, 0x07: 2}.get(command, 0)
            if i + 1 + arguments > len(spu):
                control.error = f'truncated command {command:#04x}'
                break

            b = spu[i + 1 : i + 1 + arguments]
            control.read.update(range(i + 1, i + 1 + arguments))
            if command == 0x00:  # forced display: not used
                pass
            elif command == 0x01:
                if control.start is None:
                    control.start = delay
            elif command == 0x02:
                if control.start is not None and control.stop is None:
                    control.stop = delay
            elif command == 0x03:
                control.colors = nibbles(b[0], b[1])
            elif command == 0x04:
                control.alphas = nibbles(b[0], b[1])
            elif command == 0x05:
                left, right = b[0] << 4 | b[1] >> 4, (b[1] & 0x0F) << 8 | b[2]
                top, bottom = b[3] << 4 | b[4] >> 4, (b[4] & 0x0F) << 8 | b[5]
                control.area = Area(left, top, right - left + 1, bottom - top + 1)
            elif command == 0x06:
                control.offsets = int.from_bytes(b[:2], 'big'), int.from_bytes(b[2:], 'big')
            elif command == 0x07:
                # change of the colors and the contrast inside the area: the size of the command is the
                # first word. The image does not change.
                arguments = max(int.from_bytes(b, 'big'), 2)
            else:
                control.error = f'unknown command {command:#04x}'
                break
            i += 1 + arguments

        position = next_position

    return control


class VobSubImage(typing.NamedTuple):
    """The RLE data of an SPU image, and the color (0 ink, 255 background) of each pixel value."""

    spu: bytes
    offsets: tuple[int, int]
    width: int
    height: int
    lut: tuple[int, ...]

    def decode(self) -> npt.NDArray[np.uint8]:
        return decode_rle_image(self.spu, self.offsets, self.width, self.height, self.lut)


def decode_rle_image(
    spu: bytes, offsets: tuple[int, int], width: int, height: int, lut: tuple[int, ...]
) -> npt.NDArray[np.uint8]:
    """The image of the interlaced 2-bit RLE data. A missing pixel gets the pixel value 0 (background)."""
    values = np.zeros((height, width), dtype=np.uint8)
    for field, offset in enumerate(offsets):
        # a position in nibbles
        n = offset * 2
        for row in range(field, height, 2):
            x = 0
            while x < width and n // 2 < len(spu):
                code = 0
                # 1 to 4 nibbles: the shorter codes have a value of 4 or more after each nibble
                for limit in (0x4, 0x10, 0x40, 0x100):
                    byte = spu[n // 2] if n // 2 < len(spu) else 0
                    code = code << 4 | (byte >> 4 if n % 2 == 0 else byte & 0x0F)
                    n += 1
                    if code >= limit:
                        break
                length = code >> 2 or width - x  # 0: to the end of the line
                values[row, x : x + length] = code & 0x03
                x += length
            # each line ends on a byte boundary
            n += n % 2

    return np.array(lut, dtype=np.uint8)[values]


def luminance(color: tuple[int, int, int]) -> int:
    """The luminance (BT.601) of a color, from 0 to 255. Integer math: a gray of 128 is 128."""
    red, green, blue = color
    return (299 * red + 587 * green + 114 * blue) // 1000


def make_lut(
    colors: tuple[int, int, int, int], alphas: tuple[int, int, int, int], palette: list[tuple[int, int, int]] | None
) -> tuple[int, ...]:
    """The color (0 ink, 255 background) of each pixel value. Ink is a visible and bright color.

    With no palette, ink is the pattern (pixel value 1), if it is visible.
    """
    if palette is None:
        return tuple(0 if value == 1 and alphas[value] else 255 for value in range(4))

    return tuple(
        0 if alphas[value] and luminance(palette[colors[value]]) >= MIN_INK_LUMINANCE else 255 for value in range(4)
    )


def find_track(idx: Idx, index: int) -> IdxTrack | None:
    """The idx track with this index. An idx with one track (from mkvextract) gives that track for any index."""
    track = next((t for t in idx.tracks if t.index == index), None)
    return idx.tracks[0] if track is None and len(idx.tracks) == 1 else track


def read_items(idx_data: bytes, sub_data: bytes, index: int, name: str) -> list[Item]:
    """The items of the idx track with this index. An idx with one track (from mkvextract) gives that track.

    A corrupted item is fixed, or dropped.
    """
    idx = read_idx(idx_data, name)
    track = find_track(idx, index)
    if track is None:
        logger.warning('%s No track with index %d in the idx', name, index)
        return []

    substream_id = FIRST_SUBSTREAM_ID + track.index
    spus = [(time, read_spu(sub_data, position, substream_id)) for time, position in track.entries]
    controls = [read_control(spu) for _, spu in spus]
    starts = [time + round((c.start or 0) * DELAY_UNIT_MS) for (time, _), c in zip(spus, controls, strict=True)]
    items = []
    for i, ((time, spu), control) in enumerate(zip(spus, controls, strict=True)):
        next_start = starts[i + 1] if i + 1 < len(starts) else None
        item = make_item(i, time, spu, control, next_start, idx.palette, name)
        if item is not None:
            items.append(item)

    return items


def make_item(
    index: int,
    time: int,
    spu: bytes,
    control: Control,
    next_start: int | None,
    palette: list[tuple[int, int, int]] | None,
    name: str,
) -> Item | None:
    """The item of an SPU. Fix a missing end time with the start of the next item. None when it is corrupted."""
    start = time + round((control.start or 0) * DELAY_UNIT_MS)
    end = time + round(control.stop * DELAY_UNIT_MS) if control.stop is not None else None
    if control.stop == NO_STOP_DELAY:
        end = start + MAX_END_FIX_GAP_MS
        if next_start is not None and next_start >= start:
            end = min(end, max(start + 1, next_start - 1))
    label = f'{name} [{format_time(start)} --> {format_time(end)}]'

    errors = []
    if len(spu) < 4 or int.from_bytes(spu[:2], 'big') != len(spu):
        errors.append('truncated SPU')
    if control.error:
        # the values before the error stay: the item is dropped only when one of them is missing
        logger.warning('Corrupted control sequence of %s: %s', label, control.error)
    if control.start is None:
        errors.append('no start command')
    if control.area is None or control.area.width <= 0 or control.area.height <= 0:
        errors.append('no display area')
    if control.offsets is None:
        errors.append('no RLE offsets')
    if control.colors is None or control.alphas is None:
        errors.append('no colors')
    if end is None or end <= start:
        if next_start is not None and start + MAX_END_FIX_GAP_MS >= next_start:
            end = max(start + 1, next_start - 1)
            logger.info('Fixed item %s: the end timestamp is the start of the next item', label)
        else:
            errors.append('no valid end timestamp')

    for error in errors:
        logger.warning('Corrupted item %s: %s', label, error)
    area, offsets, colors, alphas = control.area, control.offsets, control.colors, control.alphas
    if errors or end is None or area is None or offsets is None or colors is None or alphas is None:
        return None

    image = VobSubImage(spu, offsets, area.width, area.height, make_lut(colors, alphas, palette))
    return Item(index, start, end, image, area.left, area.top, name)
