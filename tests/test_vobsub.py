import logging

import numpy as np
import pytest

from pgsrip.formats import Format
from pgsrip.formats.vobsub import DELAY_UNIT_MS, decode_rle_image, read_idx, read_items

from .fabricate import VobSubPicture, VobSubTrack, vobsub_pair

NAME = 'movie.idx'


def picture(start: int, **kwargs) -> VobSubPicture:
    """A 9x5 picture: pattern (1) on background (0), with an emphasis (2) border on the first row."""
    rows = ((2,) * 9, (0, 1, 1, 0, 0, 0, 1, 1, 0), (0, 1, 1, 1, 1, 1, 1, 1, 0), (0, 1, 1, 0, 0, 0, 1, 1, 0), (0,) * 9)
    return VobSubPicture(rows, start, **kwargs)


def items(tracks: list[VobSubTrack], index: int = 0, **kwargs):
    idx, sub = vobsub_pair(tracks, **kwargs)
    return read_items(idx, sub, index, NAME)


def test_decode_rle_image_reads_every_run_form_and_both_fields():
    rng = np.random.default_rng(1)
    # long runs (fill to the end of a line, 64 to 255 pixels), short runs, and an odd height
    values = np.repeat(rng.integers(0, 4, size=(7, 40)), rng.integers(1, 20, size=40), axis=1)[:, :300]
    values[3] = 2
    item = items([VobSubTrack('en', 0, (VobSubPicture(tuple(map(tuple, values.tolist())), 1000),))])[0]
    image = item.image
    decoded = decode_rle_image(image.spu, image.offsets, image.width, image.height, (0, 1, 2, 3))

    assert decoded.shape == values.shape
    np.testing.assert_array_equal(decoded, values)


def test_read_items_gives_the_times_the_box_and_the_ink():
    (item,) = items([VobSubTrack('en', 0, (picture(61_000, start_delay=9, stop_delay=176, left=200, top=380),))])

    assert item.start == 61_000 + round(9 * DELAY_UNIT_MS)
    assert item.end == 61_000 + round(176 * DELAY_UNIT_MS)
    # the palette: pattern (color 1) is white, the emphasis (color 2) is gray. Both are bright: ink.
    assert item.box == (380, 200, 384, 209)
    assert item.bitmap.tolist() == [
        [0] * 9,
        [255, 0, 0, 255, 255, 255, 0, 0, 255],
        [255, 0, 0, 0, 0, 0, 0, 0, 255],
        [255, 0, 0, 255, 255, 255, 0, 0, 255],
    ]


def test_a_dark_or_transparent_pixel_value_is_background():
    # pattern: color 0 (black), emphasis: color 1 (white) but transparent
    (item,) = items([VobSubTrack('en', 0, (picture(0, colors=(0, 0, 1, 1), alphas=(0, 15, 0, 15)),))])

    assert item.width == 0


def test_with_no_palette_the_pattern_is_the_ink():
    (item,) = items([VobSubTrack('en', 0, (picture(0),))], palette=None)

    assert item.box == (401, 101, 404, 108)
    assert item.bitmap.tolist() == [
        [0, 0, 255, 255, 255, 0, 0],
        [0, 0, 0, 0, 0, 0, 0],
        [0, 0, 255, 255, 255, 0, 0],
    ]


def test_an_spu_spans_many_packets():
    (item,) = items([VobSubTrack('en', 0, (picture(0),))], max_payload=7)

    assert item.height == 4


def test_read_items_reads_the_track_with_the_index():
    tracks = [
        VobSubTrack('es', 1, (picture(1000),)),
        VobSubTrack('en', 3, (picture(2000), picture(5000))),
    ]

    assert [item.start for item in items(tracks, index=3)] == [2000, 5000]
    assert [item.start for item in items(tracks, index=1)] == [1000]


def test_an_idx_with_one_track_gives_it_for_any_index():
    """mkvextract writes an idx with `index: 0`, whatever the track id in the mkv is."""
    assert [item.start for item in items([VobSubTrack('en', 4, (picture(1000),))], index=7)] == [1000]


def test_a_missing_track_gives_no_item(caplog):
    tracks = [VobSubTrack('es', 1, (picture(1000),)), VobSubTrack('en', 3, (picture(2000),))]

    with caplog.at_level(logging.WARNING):
        assert items(tracks, index=2) == []
    assert 'No track with index 2' in caplog.text


def test_delay_lines_move_the_next_timestamps_of_their_track():
    tracks = [
        VobSubTrack(
            'en', 0, (picture(1000), picture(2000), picture(3000)), delays={1: '00:00:10:000', 2: '-00:00:01:500'}
        ),
        VobSubTrack('fr', 1, (picture(1000),)),
    ]

    assert [item.start for item in items(tracks)] == [1000, 12000, 11500]
    assert [item.start for item in items(tracks, index=1)] == [1000]


def test_read_idx_reads_the_header_and_ignores_the_comments():
    idx = (
        b'# VobSub index file, v7\r\n# timestamp: 00:00:00:000, filepos: 000000000\r\nsize: 720x576\r\n'
        b'palette: ' + b', '.join([b'ff0000'] + [b'000000'] * 15) + b'\r\n'
        b'# Espa\xf1ol\r\nid: --, index: 2\r\ntimestamp: 00:01:02:003, filepos: 000000800\r\n'
    )

    result = read_idx(idx, NAME)

    assert result.palette is not None and result.palette[0] == (255, 0, 0)
    assert len(result.tracks) == 1
    assert (result.tracks[0].language, result.tracks[0].index, result.tracks[0].entries) == (None, 2, [(62003, 0x800)])


@pytest.mark.parametrize(
    'line', [b'palette: 000000, ffffff', b'id: en', b'delay: soon', b'timestamp: 00:00:01, filepos: 0']
)
def test_read_idx_ignores_a_bad_line(line, caplog):
    idx = b'id: en, index: 0\n' + line + b'\ntimestamp: 00:00:01:000, filepos: 000000000\n'

    with caplog.at_level(logging.WARNING):
        result = read_idx(idx, NAME)

    assert 'Ignoring' in caplog.text
    assert result.palette is None
    assert result.tracks[0].entries == [(1000, 0)]


def test_a_missing_stop_ends_at_the_next_start_or_drops_the_last_item(caplog):
    track = VobSubTrack('en', 0, (picture(1000, stop_delay=None), picture(3000, stop_delay=None)))

    with caplog.at_level(logging.WARNING):
        result = items([track])

    assert [(item.start, item.end) for item in result] == [(1000, 2999)]
    assert 'no valid end timestamp' in caplog.text


def test_the_largest_stop_delay_is_no_end_time():
    """ffmpeg writes it for a subtitle with no duration. The last item is not dropped."""
    starts = (1000, 3000, 60_000)
    result = items([VobSubTrack('en', 0, tuple(picture(start, stop_delay=0xFFFF) for start in starts))])

    assert [(item.start, item.end) for item in result] == [(1000, 2999), (3000, 13_000), (60_000, 70_000)]


def test_a_truncated_sub_drops_the_items_that_it_cuts(caplog):
    idx, sub = vobsub_pair([VobSubTrack('en', 0, (picture(1000), picture(5000)))])

    with caplog.at_level(logging.WARNING):
        result = read_items(idx, sub[: 2048 + 30], 0, NAME)

    assert [item.start for item in result] == [1000]
    assert 'truncated SPU' in caplog.text


def test_a_file_position_after_the_end_drops_the_item(caplog):
    idx, sub = vobsub_pair([VobSubTrack('en', 0, (picture(1000),))])
    idx += b'timestamp: 00:00:09:000, filepos: 0000ff000\r\n'

    with caplog.at_level(logging.WARNING):
        result = read_items(idx, sub, 0, NAME)

    assert [item.start for item in result] == [1000]


def test_an_unknown_command_keeps_the_values_before_it(caplog):
    with caplog.at_level(logging.WARNING):
        (item,) = items([VobSubTrack('en', 0, (picture(1000, extra_commands=b'\x09'),))])

    assert item.height == 4
    assert 'unknown command 0x09' in caplog.text


def test_a_change_of_colors_command_is_skipped():
    (item,) = items([VobSubTrack('en', 0, (picture(1000, extra_commands=b'\x07\x00\x06\x00\x00\x00\x00'),))])

    assert item.height == 4


@pytest.mark.parametrize(
    'path, expected',
    [
        ('movie.idx', ('movie.idx', 'movie.sub')),
        ('MOVIE.IDX', ('MOVIE.IDX', 'MOVIE.SUB')),
        ('dir.v2/movie.en.idx', ('dir.v2/movie.en.idx', 'dir.v2/movie.en.sub')),
    ],
)
def test_the_sub_file_has_the_name_of_the_idx_file(path, expected):
    assert Format.VOBSUB.paths(path) == expected
    assert Format.PGS.paths('movie.sup') == ('movie.sup',)
