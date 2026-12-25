import re

import numpy as np
import pytest

from pgsrip.formats.scrub import Redaction, ScrubError, to_runs
from pgsrip.formats.scrub_vobsub import encode_field, scrub_vobsub
from pgsrip.formats.vobsub import (
    FIRST_SUBSTREAM_ID,
    decode_rle_image,
    read_control,
    read_idx,
    read_items,
    read_spu,
    spu_packets,
)

from .fabricate import VobSubPicture, VobSubTrack, vobsub_pair, vobsub_spu

NAME = 'movie.idx'


def noise(start: int, width: int = 300, height: int = 40, seed: int = 0) -> VobSubPicture:
    """A picture with many runs of the pattern (1) and the background (0): its RLE data is large."""
    values = np.random.default_rng(seed).integers(0, 2, size=(height, width))
    return VobSubPicture(tuple(map(tuple, values.tolist())), start)


def track(*pictures: VobSubPicture, language: str = 'en', index: int = 0) -> VobSubTrack:
    return VobSubTrack(language, index, pictures)


def places(items):
    return [(i.start, i.end, i.x_offset, i.y_offset) for i in items]


def spu_sizes(idx, sub):
    return [len(read_spu(sub, position, FIRST_SUBSTREAM_ID)) for _, position in read_idx(idx, NAME).tracks[0].entries]


def ink(items):
    return sum(int((i.bitmap == 0).sum()) for i in items)


def test_encode_field_is_decoded_back():
    values = np.repeat(np.random.default_rng(1).integers(0, 4, size=(7, 40)), 9, axis=1)
    values[3] = 2
    rows = [to_runs(row) for row in values]
    top, bottom = encode_field(rows[0::2]), encode_field(rows[1::2])

    decoded = decode_rle_image(b'\x00' * 4 + top + bottom, (4, 4 + len(top)), 360, 7, (0, 1, 2, 3))

    assert np.array_equal(decoded, values)


def test_scrub_keeps_the_times_and_removes_the_ink():
    idx, sub = vobsub_pair([track(noise(1000), noise(4000, seed=1))])

    new_idx, new_sub, stats = scrub_vobsub(idx, sub, 0, NAME)

    before, after = read_items(idx, sub, 0, NAME), read_items(new_idx, new_sub, 0, NAME)
    assert places(after) == places(before)
    assert ink(before) > 0
    assert ink(after) == 0
    assert str(stats).startswith('2/2 subtitles, 2/2 images redacted')


def test_scrub_draws_placeholder_text():
    idx, sub = vobsub_pair([track(noise(1000))])

    new_idx, new_sub, _ = scrub_vobsub(idx, sub, 0, NAME, Redaction.SYNTHETIC)

    (before,), (after,) = read_items(idx, sub, 0, NAME), read_items(new_idx, new_sub, 0, NAME)
    assert 0 < ink([after]) < ink([before])
    assert not np.array_equal(after.bitmap, before.bitmap)


def test_scrub_keeps_the_images_of_the_selected_subtitles():
    idx, sub = vobsub_pair([track(noise(1000), noise(4000, seed=1))])

    new_idx, new_sub, _ = scrub_vobsub(idx, sub, 0, NAME, keep_images={1})

    before, after = read_items(idx, sub, 0, NAME), read_items(new_idx, new_sub, 0, NAME)
    assert ink(after[:1]) == 0
    assert np.array_equal(after[1].bitmap, before[1].bitmap)


def test_scrub_writes_only_the_selected_subtitles():
    idx, sub = vobsub_pair([track(noise(1000), noise(4000, seed=1), noise(7000, seed=2))])

    new_idx, new_sub, stats = scrub_vobsub(idx, sub, 0, NAME, only={0, 2})

    assert [i.start for i in read_items(new_idx, new_sub, 0, NAME)] == [1000, 7000]
    assert str(stats).startswith('2/3 subtitles')


def test_scrub_copies_only_the_selected_track():
    # small pictures: each SPU is in one packet
    english, french = noise(1000, width=100, height=20), noise(1000, width=100, height=20, seed=1)
    idx, sub = vobsub_pair([track(english), track(french, language='fr', index=1)])

    new_idx, new_sub, _ = scrub_vobsub(idx, sub, 1, NAME, Redaction.NONE)

    assert [(t.language, t.index) for t in read_idx(new_idx, NAME).tracks] == [('fr', 1)]
    assert vobsub_spu(french) in new_sub
    assert vobsub_spu(english) not in new_sub


def test_scrub_keeps_a_truncated_spu_truncated():
    idx, sub = vobsub_pair([track(noise(1000), noise(4000, seed=1))])
    # the size of the first SPU is larger than its data: the read stops at the padding of its sector
    packet = spu_packets(sub, 0, FIRST_SUBSTREAM_ID)[0]
    size = int.from_bytes(sub[packet.payload : packet.payload + 2], 'big') + 100
    sub = sub[: packet.payload] + size.to_bytes(2, 'big') + sub[packet.payload + 2 :]

    new_idx, new_sub, _ = scrub_vobsub(idx, sub, 0, NAME)

    assert places(read_items(new_idx, new_sub, 0, NAME)) == places(read_items(idx, sub, 0, NAME))


def test_scrub_keeps_a_subtitle_after_the_end_of_the_sub_file():
    idx, sub = vobsub_pair([track(noise(1000), noise(4000, seed=1))])
    sub = sub[: len(sub) // 2]

    new_idx, new_sub, stats = scrub_vobsub(idx, sub, 0, NAME)

    assert len(read_idx(new_idx, NAME).tracks[0].entries) == 2
    assert str(stats).startswith('2/2 subtitles, 1/2 images redacted')


@pytest.mark.parametrize('redaction', list(Redaction))
@pytest.mark.parametrize('swapped', [False, True], ids=['last timestamp', 'first timestamp'])
def test_scrub_keeps_a_subtitle_cut_inside_a_packet(swapped, redaction):
    idx, sub = vobsub_pair([track(noise(1000), noise(4000, seed=1))])
    sub = sub[: len(sub) - 1000]
    if swapped:
        first, second = re.findall(rb'filepos: \w+', idx)
        idx = idx.replace(first, b'first').replace(second, first).replace(b'first', second)

    new_idx, new_sub, _ = scrub_vobsub(idx, sub, 0, NAME, redaction)

    assert spu_sizes(new_idx, new_sub) == spu_sizes(idx, sub)
    assert places(read_items(new_idx, new_sub, 0, NAME)) == places(read_items(idx, sub, 0, NAME))


@pytest.mark.parametrize('redaction', [Redaction.ALL, Redaction.SYNTHETIC])
@pytest.mark.parametrize(
    'damage',
    [
        # the control position is the start of the image
        pytest.param({2: b'\x00\x04'}, id='control position'),
        # also a command 0x07, with a size of 1024 bytes of the image
        pytest.param({2: b'\x00\x04', 8: b'\x07\x04\x00\xff'}, id='skipped command'),
    ],
)
def test_scrub_removes_the_image_of_a_damaged_spu(damage, redaction):
    idx, sub = vobsub_pair([track(noise(1000))])
    payload = spu_packets(sub, 0, FIRST_SUBSTREAM_ID)[0].payload
    image = sub[payload + 12 : payload + 1500]
    damaged = bytearray(sub)
    for position, value in damage.items():
        damaged[payload + position : payload + position + len(value)] = value

    new_idx, new_sub, _ = scrub_vobsub(idx, bytes(damaged), 0, NAME, redaction)

    assert not any(image[i : i + 8] in new_sub for i in range(len(image) - 8))
    # the parser finds the same damage
    before, after = (read_spu(data, 0, FIRST_SUBSTREAM_ID) for data in (bytes(damaged), new_sub))
    assert read_control(after) == read_control(before)


def test_scrub_removes_the_image_that_a_wrong_packet_header_covers():
    idx, sub = vobsub_pair([track(noise(1000))])
    packet = spu_packets(sub, 0, FIRST_SUBSTREAM_ID)[0]
    image = sub[packet.payload + 20 : packet.payload + 200]
    damaged = bytearray(sub)
    # the header data ends 200 bytes later. The packet is valid only when the substream id is there.
    damaged[packet.pes + 8] += 200
    damaged[packet.payload + 199] = FIRST_SUBSTREAM_ID

    _, new_sub, _ = scrub_vobsub(idx, bytes(damaged), 0, NAME)

    assert not any(image[i : i + 8] in new_sub for i in range(len(image) - 8))


@pytest.mark.parametrize('size', [0, 1, 2, 3])
def test_scrub_keeps_a_wrong_spu_size(size):
    idx, sub = vobsub_pair([track(noise(1000), noise(4000, seed=1))])
    payload = spu_packets(sub, 0, FIRST_SUBSTREAM_ID)[0].payload
    sub = sub[:payload] + size.to_bytes(2, 'big') + sub[payload + 2 :]

    new_idx, new_sub, _ = scrub_vobsub(idx, sub, 0, NAME)

    assert spu_sizes(new_idx, new_sub) == spu_sizes(idx, sub)


def test_scrub_of_a_missing_track_is_an_error():
    idx, sub = vobsub_pair([track(noise(1000)), track(noise(1000), language='fr', index=1)])

    with pytest.raises(ScrubError, match='No track with index 5'):
        scrub_vobsub(idx, sub, 5, NAME)
