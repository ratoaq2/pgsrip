"""Fabricate MKV media and tesseract OCR output for the end-to-end rip test suite.

No pytest imports: this module only builds bytes, dicts and argv lists, so it can be
driven from a plain script while debugging.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import typing

from babelfish import Language
from trakit.api import trakit  # noqa: F401  registers the `cleanit` babelfish language converter

from pgsrip.formats.pgs import read_display_sets
from pgsrip.formats.scrub import Redaction, scrub_display_sets

if typing.TYPE_CHECKING:
    from pgsrip.engines.tesseract import Composite
    from pgsrip.formats.item import Box, Item
    from pgsrip.media import Subtitle

SAMPLE = os.path.join(os.path.dirname(__file__), 'samples', 'placeholder.en.sup')

BACKENDS = ('fake', 'real')

TSV_KEYS = (
    'level',
    'page_num',
    'block_num',
    'par_num',
    'line_num',
    'word_num',
    'left',
    'top',
    'width',
    'height',
    'conf',
    'text',
)

#: default conf reported for a cue whose confidences[] entry is unset.
DEFAULT_CONFIDENCE = 96


@dataclasses.dataclass(frozen=True)
class TrackSpec:
    language: str = 'en'  # IETF tag, exactly what `mkvmerge --language` takes
    name: str | None = None  # --track-name / the track_name property, fed to trakit
    forced: bool = False
    default: bool = False
    hearing_impaired: bool = False
    commentary: bool = False
    descriptive: bool = False
    original: bool = False
    enabled: bool = True
    cues: int = 3  # 0 gives an unreadable track
    texts: tuple[str, ...] = ()  # what the fake OCR reads back, one per cue, '\n' for two lines
    confidences: tuple[int, ...] = ()  # first-pass confidence per cue
    codec: str = 'HDMV PGS'  # 'VobSub' gives a VobSub track (`vobsub_payload`)
    type: str = 'subtitles'  # fake only
    track_id: int | None = None  # fake only: a non-contiguous mkvmerge id
    language_ietf: str | None = None  # fake only: a raw, possibly unparseable tag
    language_alpha3: str | None = None  # fake only: a raw 639-2/B code


@dataclasses.dataclass(frozen=True)
class MediaSpec:
    name: str = 'movie.mkv'
    tracks: tuple[TrackSpec, ...] = ()


_PAYLOAD_CACHE: dict[int, bytes] = {}


def payload(cues: int = 3) -> bytes:
    """The PGS bytes of a track holding `cues` subtitles, sliced out of the committed sample."""
    if cues not in _PAYLOAD_CACHE:
        with open(SAMPLE, 'rb') as f:
            display_sets = read_display_sets(f.read(), SAMPLE)
        data, _ = scrub_display_sets(display_sets, Redaction.NONE, only=set(range(2 * cues)))
        _PAYLOAD_CACHE[cues] = data

    return _PAYLOAD_CACHE[cues]


def write_payload(track: TrackSpec, path: str) -> None:
    """Write the data of the track: the .sup file, or for VobSub the .idx file and the .sub file next to it."""
    if track.codec == VOBSUB_CODEC:
        idx, sub = vobsub_payload(track.cues)
        with open(path, mode='wb') as f:
            f.write(idx)
        with open(os.path.splitext(path)[0] + '.sub', mode='wb') as f:
            f.write(sub)
        return

    with open(path, mode='wb') as f:
        f.write(payload(track.cues))


def _track_id(spec: TrackSpec, index: int) -> int:
    return spec.track_id if spec.track_id is not None else index


def track_json(spec: TrackSpec, track_id: int) -> dict[str, typing.Any]:
    """A single track entry the way `mkvmerge -i -F json` would emit it."""
    lang = Language.fromcleanit(spec.language) if spec.language else None
    ietf = spec.language_ietf if spec.language_ietf is not None else (spec.language or '')
    alpha3 = spec.language_alpha3 if spec.language_alpha3 is not None else (str(lang.alpha3b) if lang else '')

    properties: dict[str, typing.Any] = {
        'default_track': spec.default,
        'forced_track': spec.forced,
        'enabled_track': spec.enabled,
        'language': alpha3,
        'language_ietf': ietf,
    }
    if spec.name is not None:
        properties['track_name'] = spec.name
    if spec.hearing_impaired:
        properties['flag_hearing_impaired'] = True
    if spec.commentary:
        properties['flag_commentary'] = True
    if spec.descriptive:
        properties['flag_text_descriptions'] = True
    if spec.original:
        properties['flag_original'] = True

    return {'id': track_id, 'type': spec.type, 'codec': spec.codec, 'properties': properties}


class FakeMkvToolNix:
    """Answers `mkvmerge`/`mkvextract` invocations for registered media.

    It takes the place of `pgsrip.sources.mkvtoolnix.check_output`.
    """

    def __init__(self) -> None:
        self.media: dict[str, MediaSpec] = {}

    def register(self, path: str, spec: MediaSpec) -> None:
        self.media[os.path.normcase(os.path.abspath(path))] = spec

    def _spec(self, path: str) -> MediaSpec:
        return self.media[os.path.normcase(os.path.abspath(path))]

    def check_output(self, cmd: list[str], *args: typing.Any, **kwargs: typing.Any) -> bytes:
        if cmd[0] == 'mkvmerge':
            spec = self._spec(cmd[-1])
            tracks = [track_json(t, _track_id(t, i)) for i, t in enumerate(spec.tracks)]
            return json.dumps({'tracks': tracks}).encode()

        if cmd[0] == 'mkvextract':
            spec = self._spec(cmd[1])
            # `mkvextract <path> tracks id:sup_file ...`; on Windows `sup_file` starts with `C:\`, so
            # partition instead of split.
            for target in cmd[3:]:
                id_str, _, out_file = target.partition(':')
                track_id = int(id_str)
                track = next(t for i, t in enumerate(spec.tracks) if _track_id(t, i) == track_id)
                write_payload(track, out_file)
            return b''

        raise ValueError(f'Unexpected command: {cmd}')


def fabricate_fake(
    media_dir: str, media_specs: list[MediaSpec], toolnix: FakeMkvToolNix, monkeypatch: typing.Any
) -> None:
    """Register every media under media_dir with toolnix, and point `pgsrip.sources.mkvtoolnix.check_output` at it."""
    monkeypatch.setattr('pgsrip.sources.mkvtoolnix.check_output', toolnix.check_output)
    for spec in media_specs:
        path = os.path.join(media_dir, spec.name)
        # `api.scan` calls `os.path.isfile`, so a real (empty) file has to exist on disk.
        with open(path, mode='wb'):
            pass
        toolnix.register(path, spec)


def _tsv_rows_for_item(item: Item, box: Box, text: str, conf: int) -> list[dict[str, typing.Any]]:
    if not text:
        return []

    top, left, bottom, right = box
    lines = text.split('\n')
    line_height = max(1, (bottom - top) // len(lines))
    rows: list[dict[str, typing.Any]] = []
    for line_num, line in enumerate(lines):
        words = line.split()
        if not words:
            continue

        word_width = max(1, (right - left) // len(words))
        line_top = top + line_num * line_height
        for word_num, word in enumerate(words):
            rows.append(
                {
                    'level': 5,
                    'page_num': 0,
                    'block_num': item.index,
                    'par_num': 0,
                    'line_num': line_num,
                    'word_num': word_num,
                    'left': left + word_num * word_width,
                    'top': line_top,
                    'width': word_width,
                    'height': line_height,
                    'conf': conf,
                    'text': word,
                }
            )

    return rows


class FakeTesseract:
    """Answers `TesseractEngine.read_pass`'s tesseract calls with text fabricated from `TrackSpec.texts`."""

    def __init__(self, toolnix: FakeMkvToolNix) -> None:
        self.toolnix = toolnix
        # (subtitle path, confidence) for every `process()` call, in order: the OCR retry ladder.
        self.passes: list[tuple[str, int]] = []
        # every composite `Composite.from_items` returned, in order: one tesseract call each.
        self.composites: list[Composite] = []
        self._subtitle: typing.Any = None

    def _track_spec_for(self, subtitle: typing.Any) -> TrackSpec:
        spec = self.toolnix._spec(str(subtitle.source_path))
        track_id = subtitle.track.id
        for i, t in enumerate(spec.tracks):
            if _track_id(t, i) == track_id:
                return t

        raise KeyError(f'No track {track_id} registered for {subtitle.source_path}')

    def wrap_decode(self, original_decode: typing.Callable[[Subtitle], list[Item]]) -> typing.Any:
        """The engines do not know the subtitle: `api.decode` tells the fake which track is ripped."""

        def decode(subtitle: Subtitle) -> list[Item]:
            self._subtitle = subtitle
            return original_decode(subtitle)

        return decode

    def wrap_process(self, original_process: typing.Callable[..., typing.Any]) -> typing.Callable[..., typing.Any]:
        def process(
            engine: typing.Any, items: list[Item], language: typing.Any, confidence: int, *args: typing.Any
        ) -> typing.Any:
            self.passes.append((str(self._subtitle.output_base), confidence))
            return original_process(engine, items, language, confidence, *args)

        return process

    def wrap_from_items(self, original_from_items: typing.Callable[..., list[Composite]]) -> typing.Any:
        def from_items(*args: typing.Any) -> list[Composite]:
            composites = original_from_items(*args)
            self.composites.extend(composites)
            return composites

        return from_items

    def image_to_data(self, image: typing.Any, **config: typing.Any) -> dict[str, list[typing.Any]]:
        spec = self._track_spec_for(self._subtitle)
        # identity, not pixels: identical bitmaps drawn at the same place in two composites look the same.
        composite = next(c for c in self.composites if c.image is image)

        rows: list[dict[str, typing.Any]] = []
        for item, box in composite.placed:
            text = spec.texts[item.index] if item.index < len(spec.texts) else ''
            conf = spec.confidences[item.index] if item.index < len(spec.confidences) else DEFAULT_CONFIDENCE
            rows.extend(_tsv_rows_for_item(item, box, text, conf))

        if not rows:
            return {key: [] for key in TSV_KEYS}

        return {key: [row[key] for row in rows] for key in TSV_KEYS}


# --- real MKVToolNix backend -------------------------------------------------------------------

MIN_MKVMERGE_VERSION = 57  # the `*-flag` option family landed in MKVToolNix 57.0.0


def mkvmerge_version() -> int:
    """The installed mkvmerge major version, or raise when it cannot be determined."""
    output = subprocess.check_output(['mkvmerge', '--version']).decode()
    match = re.search(r'mkvmerge v(\d+)', output)
    if not match:
        raise RuntimeError(f'Cannot parse mkvmerge version from: {output}')

    return int(match.group(1))


def mkvmerge_args(spec: TrackSpec) -> list[str]:
    """The mkvmerge options that set spec's flags on input TID 0."""
    yes_no = {True: 'yes', False: 'no'}
    args = ['--language', f'0:{spec.language}']
    if spec.name is not None:
        args += ['--track-name', f'0:{spec.name}']
    args += ['--default-track-flag', f'0:{yes_no[spec.default]}']
    args += ['--forced-display-flag', f'0:{yes_no[spec.forced]}']
    args += ['--track-enabled-flag', f'0:{yes_no[spec.enabled]}']
    if spec.hearing_impaired:
        args += ['--hearing-impaired-flag', '0:yes']
    if spec.commentary:
        args += ['--commentary-flag', '0:yes']
    if spec.descriptive:
        args += ['--text-descriptions-flag', '0:yes']
    if spec.original:
        args += ['--original-flag', '0:yes']

    return args


def fabricate_real(media_dir: str, payload_dir: str, media_specs: list[MediaSpec]) -> None:
    """Mux a real .mkv per media spec with mkvmerge, writing per-track .sup payloads into payload_dir.

    payload_dir must not be media_dir or a subdirectory of it: `api.scan` recurses into .sup
    files and would rip them as extra media.
    """
    os.makedirs(payload_dir, exist_ok=True)
    for spec in media_specs:
        cmd = ['mkvmerge', '-o', os.path.join(media_dir, spec.name)]
        for i, track in enumerate(spec.tracks):
            extension = 'idx' if track.codec == VOBSUB_CODEC else 'sup'
            payload_path = os.path.join(payload_dir, f'{os.path.splitext(spec.name)[0]}-{i}.{extension}')
            write_payload(track, payload_path)
            cmd += mkvmerge_args(track) + [payload_path]

        # mkvmerge exits 1 on warnings, so a plain check_output/check=True would treat those as failures.
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if result.returncode > 1:
            output = result.stdout.decode(errors='replace')
            raise RuntimeError(f'mkvmerge failed ({result.returncode}) for {spec.name}: {output}')


# --- VobSub -----------------------------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class VobSubPicture:
    """One subtitle of a fabricated VobSub track: its pixel values (0 to 3, rows of columns) and its times."""

    values: tuple[tuple[int, ...], ...]
    start: int  # ms, the idx timestamp
    stop_delay: int | None = 176  # in units of 1024/90000 s, None for no stop command
    start_delay: int = 0
    left: int = 100
    top: int = 400
    colors: tuple[int, int, int, int] = (0, 1, 2, 3)  # palette index of the pixel values 0 to 3
    alphas: tuple[int, int, int, int] = (0, 15, 15, 15)
    extra_commands: bytes = b''  # put before the end of the first control sequence


@dataclasses.dataclass(frozen=True)
class VobSubTrack:
    language: str | None
    index: int
    pictures: tuple[VobSubPicture, ...]
    delays: dict[int, str] = dataclasses.field(default_factory=dict)  # picture position -> `delay:` value


def _rle_code(length: int, value: int) -> list[int]:
    """The nibbles of one run. A length of 0 fills the line."""
    code = length << 2 | value
    count = 1 if 0 < length < 4 else 2 if 4 <= length < 16 else 3 if 16 <= length < 64 else 4
    return [(code >> (4 * shift)) & 0x0F for shift in reversed(range(count))]


def _rle_rows(rows: list[tuple[int, ...]]) -> bytes:
    nibbles: list[int] = []
    for row in rows:
        x = 0
        while x < len(row):
            value = row[x]
            length = 1
            while x + length < len(row) and row[x + length] == value and length < 255:
                length += 1
            # a run to the end of a line uses the fill code
            nibbles += _rle_code(0 if x + length == len(row) and length > 3 else length, value)
            x += length
        if len(nibbles) % 2:
            nibbles.append(0)

    return bytes(nibbles[i] << 4 | nibbles[i + 1] for i in range(0, len(nibbles), 2))


def _pack_nibbles(values: tuple[int, int, int, int]) -> bytes:
    return bytes([values[3] << 4 | values[2], values[1] << 4 | values[0]])


def vobsub_spu(picture: VobSubPicture) -> bytes:
    """The SPU bytes of a picture: interlaced RLE data, then 2 control sequences."""
    rows = list(picture.values)
    top, bottom = _rle_rows(rows[0::2]), _rle_rows(rows[1::2])
    width, height = len(rows[0]), len(rows)
    left, right, upper, lower = picture.left, picture.left + width - 1, picture.top, picture.top + height - 1
    area = bytes(
        [
            left >> 4,
            (left & 0x0F) << 4 | right >> 8,
            right & 0xFF,
            upper >> 4,
            (upper & 0x0F) << 4 | lower >> 8,
            lower & 0xFF,
        ]
    )
    first_control = 4 + len(top) + len(bottom)
    commands = (
        b'\x01'
        + b'\x03'
        + _pack_nibbles(picture.colors)
        + b'\x04'
        + _pack_nibbles(picture.alphas)
        + b'\x05'
        + area
        + b'\x06'
        + (4).to_bytes(2, 'big')
        + (4 + len(top)).to_bytes(2, 'big')
        + picture.extra_commands
        + b'\xff'
    )
    second_control = first_control + 4 + len(commands)
    stop = (
        b''
        if picture.stop_delay is None
        else picture.stop_delay.to_bytes(2, 'big') + second_control.to_bytes(2, 'big') + b'\x02\xff'
    )
    next_control = second_control if stop else first_control
    body = top + bottom + picture.start_delay.to_bytes(2, 'big') + next_control.to_bytes(2, 'big') + commands + stop
    return (4 + len(body)).to_bytes(2, 'big') + first_control.to_bytes(2, 'big') + body


def _pes_packets(spu: bytes, substream_id: int, pts: int, max_payload: int) -> bytes:
    """The SPU in PES packets of private stream 1, each one after a MPEG-2 pack header."""
    data = b''
    for offset in range(0, len(spu), max_payload):
        chunk = spu[offset : offset + max_payload]
        pts_bytes = bytes(
            [
                0x21 | (pts >> 29 & 0x0E),
                pts >> 22 & 0xFF,
                0x01 | (pts >> 14 & 0xFE),
                pts >> 7 & 0xFF,
                0x01 | (pts << 1 & 0xFE),
            ]
        )
        header = b'\x81\x80\x05' + pts_bytes if offset == 0 else b'\x81\x00\x00'
        pes = header + bytes([substream_id]) + chunk
        data += b'\x00\x00\x01\xba' + bytes.fromhex('44000400040101 89c3f8') + b'\x00\x00\x01\xbd'
        data += len(pes).to_bytes(2, 'big') + pes

    return data


#: 16 colors: black, white, gray, dark gray, then black
VOBSUB_PALETTE = ('000000', 'ffffff', '808080', '202020') + ('000000',) * 12


def vobsub_pair(
    tracks: list[VobSubTrack], palette: tuple[str, ...] | None = VOBSUB_PALETTE, max_payload: int = 2000
) -> tuple[bytes, bytes]:
    """The `.idx` and the `.sub` bytes of the tracks. Each SPU starts in its own 2048-byte sector, as on a DVD."""
    sub = b''
    lines = ['# VobSub index file, v7 (do not modify this line!)', 'size: 720x480']
    if palette is not None:
        lines.append(f'palette: {", ".join(palette)}')
    for track in tracks:
        lines += ['', f'id: {track.language or "--"}, index: {track.index}']
        for position, picture in enumerate(track.pictures):
            if position in track.delays:
                lines.append(f'delay: {track.delays[position]}')
            ms = picture.start
            timestamp = f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}:{ms % 1000:03d}'
            lines.append(f'timestamp: {timestamp}, filepos: {len(sub):09x}')
            sub += _pes_packets(vobsub_spu(picture), 0x20 + track.index, picture.start * 90, max_payload)
            sub += b'\x00' * (-len(sub) % 2048)

    return '\r\n'.join(lines).encode('ascii') + b'\r\n', sub


VOBSUB_CODEC = 'VobSub'
#: 180 units of 1024/90000 s: exactly 2048 ms
VOBSUB_STOP_DELAY = 180


def vobsub_payload(cues: int = 3) -> tuple[bytes, bytes]:
    """The `.idx` and the `.sub` bytes of an English VobSub track with `cues` subtitles.

    The subtitles start at 1 s, 4 s, 7 s, ..., like `payload`. Each one shows for 2048 ms.
    """
    rows = ((0, 1, 1, 1, 0), (0, 1, 0, 1, 0), (0, 1, 1, 1, 0))
    pictures = tuple(VobSubPicture(rows, 1000 + 3000 * i, VOBSUB_STOP_DELAY) for i in range(cues))
    return vobsub_pair([VobSubTrack('en', 0, pictures)])
