import numpy as np
import pytest

from pgsrip.formats.pgs import (
    MAX_OBJECT_GAP,
    PaletteEntry,
    SegmentType,
    decode_rle_image,
    read_display_sets,
    read_items,
    read_segments,
    to_time,
)
from pgsrip.formats.scrub import encode_runs

from .test_media import clear_set
from .test_scrub import HEIGHT, display_set, ods, pcs, pds, segment, text_image_data, wds
from .test_scrub import PALETTES as PDS_PALETTES

DISPLAY_SETS = 200
SEGMENTS_PER_DISPLAY_SET = 5


class CountingBytes(bytes):
    """Bytes that add up how much data every slice of them, and of their slices, copies."""

    def __new__(cls, data, copied=None):
        instance = super().__new__(cls, data)
        instance.copied = copied if copied is not None else [0]

        return instance

    def __getitem__(self, index):
        value = super().__getitem__(index)
        if not isinstance(index, slice):
            return value

        self.copied[0] += len(value)

        return CountingBytes(value, self.copied)


@pytest.fixture
def name():
    return 'mymedia.en.sup'


def test_read_segments_copies_each_byte_a_constant_number_of_times(name):
    """Regression for #136: dropping the parsed prefix with `b = b[size:]` copied the rest of the
    stream once per segment. That is quadratic, and it hung on 30 MB files."""
    data = CountingBytes(b''.join(display_set(number=i, pts=i * 90000) for i in range(DISPLAY_SETS)))

    segments = list(read_segments(data, name))

    assert len(segments) == DISPLAY_SETS * SEGMENTS_PER_DISPLAY_SET
    assert data.copied[0] < 2 * len(data)


# palette 0 is dark (background, 255), palette 1 is bright (ink, 0)
PALETTES = [PaletteEntry(16, 128, 128, 0), PaletteEntry(255, 128, 128, 255)] + [PaletteEntry(0, 0, 0, 0)] * 254
# every run form: 1 pixel of color 1, 3 of color 0, 2 of color 1, 256 of color 0, 256 of color 1
FIRST_ROW = b'\x01' + b'\x00\x03' + b'\x00\x82\x01' + b'\x00\x41\x00' + b'\x00\xc1\x00\x01' + b'\x00\x00'
FIRST_ROW_PIXELS = [0] + [255] * 3 + [0] * 2 + [255] * 256 + [0] * 256
WIDTH = len(FIRST_ROW_PIXELS)


def test_every_run_form_is_decoded():
    second_row = b'\x00' + bytes([0x40 | (WIDTH >> 8), WIDTH & 0xFF]) + b'\x00\x00'

    image = decode_rle_image(FIRST_ROW + second_row, PALETTES)

    assert image.dtype == np.uint8
    assert image.tolist() == [FIRST_ROW_PIXELS, [255] * WIDTH]


def test_a_truncated_image_is_padded_with_palette_0():
    image = decode_rle_image(FIRST_ROW + b'\x01' * 10, PALETTES)

    assert image.tolist() == [FIRST_ROW_PIXELS, [0] * 10 + [255] * (WIDTH - 10)]


def test_to_time_truncates_to_int_milliseconds() -> None:
    assert to_time(100000 / 90) == 1111
    assert to_time(None) is None


def unknown_segment(pts=0):
    return b'PG' + pts.to_bytes(4, 'big') + b'\x00' * 4 + b'\x99' + b'\x00\x00'


@pytest.mark.parametrize(
    'corrupted, count',
    [
        # reading stops at a segment of an unknown type, like at a bad PG marker
        (unknown_segment(pts=4 * 90000) + segment(SegmentType.END, b'', pts=4 * 90000), 1),
        # a display set with no PCS
        (segment(SegmentType.WDS, wds(), pts=4 * 90000) + segment(SegmentType.END, b'', pts=4 * 90000), 2),
        # a composition state that does not exist
        (segment(SegmentType.PCS, pcs(state=0x20), pts=4 * 90000) + segment(SegmentType.END, b'', pts=4 * 90000), 2),
        # a window segment with no data
        (
            segment(SegmentType.PCS, pcs(number=2), pts=4 * 90000)
            + segment(SegmentType.WDS, b'', pts=4 * 90000)
            + segment(SegmentType.END, b'', pts=4 * 90000),
            2,
        ),
    ],
    ids=['unknown segment type', 'no PCS', 'bad composition state', 'empty WDS'],
)
def test_a_corrupted_display_set_is_dropped_with_a_warning(corrupted, count, name, caplog):
    data = b''.join(
        [
            display_set(number=0, pts=0),
            clear_set(number=1, pts=3 * 90000),
            corrupted,
            display_set(number=3, pts=5 * 90000),
            clear_set(number=4, pts=7 * 90000),
        ]
    )

    display_sets = list(read_display_sets(data, name))
    items = read_items(display_sets, name)

    assert [item.start for item in items] == [0, 5000][:count]
    assert [record.levelname for record in caplog.records] == ['WARNING']
    assert all(ds.to_json() for ds in display_sets)


def test_a_display_set_with_no_palette_is_dropped_with_a_warning(name, caplog):
    no_palette = b''.join(
        [
            segment(SegmentType.PCS, pcs(number=2), pts=4 * 90000),
            segment(SegmentType.WDS, wds(), pts=4 * 90000),
            segment(SegmentType.ODS, ods(text_image_data()), pts=4 * 90000),
            segment(SegmentType.END, b'', pts=4 * 90000),
        ]
    )
    data = b''.join(
        [
            display_set(number=0, pts=0),
            clear_set(number=1, pts=3 * 90000),
            no_palette,
            clear_set(number=3, pts=5 * 90000),
            display_set(number=4, pts=6 * 90000),
            clear_set(number=5, pts=8 * 90000),
        ]
    )

    items = read_items(read_display_sets(data, name), name)

    assert [item.start for item in items] == [0, 6000]
    assert all(item.height for item in items)
    assert [record.levelname for record in caplog.records] == ['WARNING']


def new_image_set(number, pts):
    """A normal display set with a new image: it shows the image with no epoch start."""
    return shown_set(pcs(number=number, state=0x00, objects=[(0, 0, 0)]), ods(text_image_data()), pts=pts)


def test_a_new_image_with_no_clear_before_it_is_a_new_item(name):
    data = display_set(number=0, pts=0) + new_image_set(number=1, pts=2 * 90000) + clear_set(number=2, pts=4 * 90000)

    items = read_items(read_display_sets(data, name), name)

    assert [(item.start, item.end) for item in items] == [(0, 2000), (2000, 4000)]


def test_a_clear_before_a_new_image_ends_the_item(name):
    data = (
        display_set(number=0, pts=0)
        + clear_set(number=1, pts=1 * 90000)
        + new_image_set(number=2, pts=5 * 90000)
        + clear_set(number=3, pts=6 * 90000)
    )

    items = read_items(read_display_sets(data, name), name)

    assert [(item.start, item.end) for item in items] == [(0, 1000), (5000, 6000)]


def block_ods(object_id, width, height):
    """An object that is all ink."""
    return ods(encode_runs([[(1, width)]] * height), width, height, object_id=object_id)


def shown_set(composition, *objects, palettes=PDS_PALETTES, pts=0):
    return b''.join(
        [
            segment(SegmentType.PCS, composition, pts=pts),
            segment(SegmentType.WDS, wds(x=0, y=0), pts=pts),
            segment(SegmentType.PDS, pds(palettes), pts=pts),
            *(segment(SegmentType.ODS, data, pts=pts) for data in objects),
            segment(SegmentType.END, b'', pts=pts),
        ]
    )


SHOWS_OBJECT_0 = pcs(objects=[(0, 100, 50)])
UPDATES_OBJECT_0 = pcs(state=0x00, objects=[(0, 100, 50)])


def update_set(palette, pts, composition=UPDATES_OBJECT_0):
    """A palette update: the object on the screen stays."""
    return b''.join(
        [
            segment(SegmentType.PCS, composition, pts=pts),
            segment(SegmentType.PDS, palette, pts=pts),
            segment(SegmentType.END, b'', pts=pts),
        ]
    )


def test_all_the_objects_of_a_display_set_are_in_the_image(name):
    # 2 objects with a different width, 10 rows apart
    composition = pcs(objects=[(0, 100, 50), (1, 120, 65)])
    data = shown_set(composition, block_ods(0, 40, 5), block_ods(1, 10, 8)) + clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    expected = np.full((23, 40), 255, dtype=np.uint8)
    expected[:5] = 0
    expected[15:, 20:30] = 0
    assert item.bitmap.tolist() == expected.tolist()
    assert item.box == (50, 100, 73, 140)


def test_the_blank_rows_between_2_distant_objects_are_cut(name):
    """The gap between the images that go to tesseract grows with the tallest item of the track."""
    composition = pcs(objects=[(0, 100, 900), (1, 120, 50)])
    data = shown_set(composition, block_ods(0, 40, 5), block_ods(1, 10, 8)) + clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    # the object at the top of the screen is first
    assert item.box[:2] == (50, 100)
    assert item.bitmap.shape == (8 + MAX_OBJECT_GAP + 5, 40)
    assert (item.bitmap[:8, 20:30] == 0).all()
    assert (item.bitmap[-5:] == 0).all()


def test_an_object_that_the_composition_does_not_show_is_not_in_the_image(name):
    data = shown_set(pcs(objects=[(1, 120, 65)]), block_ods(0, 40, 5), block_ods(1, 10, 8))
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (8, 10)


# 2 objects: the PCS is cut in the object count, in the first object, and in the second object
TWO_OBJECTS = pcs(objects=[(0, 100, 50), (1, 120, 65)])


@pytest.mark.parametrize(
    'composition',
    [pcs(), TWO_OBJECTS[:10], TWO_OBJECTS[:13], TWO_OBJECTS[:22], pcs(objects=[(0, 100, 50), (1, 1925, 65)])],
    ids=['no object', 'no object count', 'cut first object', 'cut second object', 'second object outside the screen'],
)
def test_a_corrupted_composition_gives_the_first_object(composition, name):
    data = shown_set(composition, block_ods(0, 40, 5), block_ods(1, 10, 8)) + clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (5, 40)


def test_the_crop_area_of_an_object_is_not_the_next_object(name):
    composition = bytearray(TWO_OBJECTS)
    composition[14] = 0x80  # the crop flag of the first object
    composition[19:19] = bytes(8)
    data = shown_set(bytes(composition), block_ods(0, 40, 5), block_ods(1, 10, 8))
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (23, 40)


def test_the_second_object_can_be_in_more_than_one_segment(name):
    second = block_ods(1, 10, 8)
    first_part = second[:3] + b'\x80' + second[4:15]
    last_part = second[:3] + b'\x40' + second[15:]
    data = shown_set(TWO_OBJECTS, block_ods(0, 40, 5), first_part, last_part)
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (23, 40)
    assert (item.bitmap[15:, 20:30] == 0).all()


def test_the_ink_of_objects_that_overlap_stays(name):
    composition = pcs(objects=[(0, 100, 50), (1, 100, 52)])
    data = shown_set(composition, block_ods(0, 40, 12), ods(text_image_data(), object_id=1))
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (12, 56)
    assert (item.bitmap[:, :40] == 0).all()


@pytest.mark.parametrize('rle_data', [b'', b'\x00', b'\x00\x00', b'\x00\x00\x00\x00'])
def test_an_object_with_no_pixel_does_not_stop_the_rip(rle_data, name):
    data = shown_set(TWO_OBJECTS, block_ods(0, 40, 5), ods(rle_data, 0, 0, object_id=1))
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (5, 40)


@pytest.mark.parametrize('palette_id, height', [(5, 5), (6, 0), (9, 0)], ids=['first', 'last', 'unknown'])
def test_the_palette_is_the_one_of_the_composition_else_the_last(palette_id, height, name):
    data = b''.join(
        [
            segment(SegmentType.PCS, pcs(palette_id=palette_id)),
            segment(SegmentType.WDS, wds()),
            segment(SegmentType.PDS, pds([(1, 255, 128, 128, 255)], palette_id=5)),
            segment(SegmentType.PDS, pds([(1, 16, 128, 128, 255)], palette_id=6)),
            segment(SegmentType.ODS, block_ods(0, 40, 5)),
            segment(SegmentType.END, b''),
            clear_set(number=1, pts=2 * 90000),
        ]
    )

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.height == height


@pytest.mark.parametrize(
    'composition, palette',
    [(pcs(state=0x00), b''), (pcs(state=0x00, palette_id=7, objects=[(0, 100, 50)]), pds())],
    ids=['empty palette', 'unknown palette'],
)
def test_a_corrupted_palette_update_does_not_stop_the_rip(composition, palette, name):
    data = shown_set(pcs(), block_ods(0, 40, 5)) + update_set(palette, pts=9000, composition=composition)
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert (item.start, item.end) == (0, 2000)
    assert item.bitmap.shape == (5, 40)


def test_a_bright_transparent_background_is_not_ink(name):
    """Regression for #72: the luminance of a transparent entry is not visible."""
    data = shown_set(pcs(), ods(text_image_data()), palettes=((0, 235, 128, 128, 0), *PDS_PALETTES))
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (HEIGHT - 1, 48)
    assert (item.bitmap[1::2] == 255).all()


def test_a_subtitle_that_fades_in_and_out_keeps_its_ink(name):
    # entries 3 and 4 are the colors of the subtitle before it, that fades out at the same time
    transparent = ((0, 235, 128, 128, 0), (1, 255, 128, 128, 0), (3, 255, 128, 128, 255), (4, 16, 128, 128, 255))
    data = b''.join(
        [
            shown_set(pcs(objects=[(0, 100, 50)]), ods(text_image_data()), palettes=transparent),
            # an update has only the entries that change
            update_set(pds([(1, 255, 128, 128, 100), (3, 255, 128, 128, 0), (4, 16, 128, 128, 0)]), pts=9000),
            update_set(pds([(1, 255, 128, 128, 255)]), pts=18000),
            update_set(pds([(1, 16, 128, 128, 50)]), pts=90000),
            clear_set(number=1, pts=2 * 90000),
        ]
    )

    (item,) = read_items(read_display_sets(data, name), name)

    assert (item.start, item.end) == (0, 2000)
    assert item.bitmap.shape == (HEIGHT - 1, 48)
    assert (item.bitmap[1::2] == 255).all()


@pytest.mark.parametrize('objects', [[], [(1, 100, 50)]], ids=['a clear', 'a set that shows another object'])
def test_the_palette_of_a_later_display_set_is_not_in_the_image(objects, name):
    # the later palette makes the background of the first object bright
    later = pds([(0, 235, 128, 128, 255), (1, 16, 128, 128, 255)], palette_id=1)
    data = b''.join(
        [
            shown_set(pcs(objects=[(0, 100, 50)]), ods(text_image_data()), block_ods(1, 10, 8)),
            clear_set(number=1, pts=2 * 90000),
            update_set(later, pts=3 * 90000, composition=pcs(state=0x00, palette_id=1, objects=objects)),
            clear_set(number=3, pts=4 * 90000),
        ]
    )

    items = read_items(read_display_sets(data, name), name)

    assert items[0].bitmap.shape == (HEIGHT - 1, 48)
    assert (items[0].bitmap[1::2] == 255).all()


def test_an_object_with_no_end_of_line_is_cut_at_the_screen(name):
    """The size of a corrupted object can be more than tesseract can read. Then the whole track fails."""
    corrupted = ods(b'\x01' * 40000, 1000, 40, object_id=1)
    data = shown_set(TWO_OBJECTS, block_ods(0, 40, 5), corrupted) + clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.box == (50, 100, 1080, 140)


@pytest.mark.parametrize('ids', [(0, 7), (7, 0)], ids=['last segment', 'first segment'])
def test_a_wrong_object_id_in_one_segment_does_not_split_the_object(ids, name):
    image_data = text_image_data()
    first = ods(image_data, sequence_type=0x80, object_id=ids[0])[:15]
    last = ids[1].to_bytes(2, 'big') + b'\x00\x40' + image_data[4:]
    data = shown_set(pcs(objects=[(0, 100, 50)]), first, last) + clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (HEIGHT - 1, 48)


@pytest.mark.parametrize(
    'composition, update',
    [
        (pcs(), UPDATES_OBJECT_0),
        (pcs(objects=[(0, 65000, 50)]), UPDATES_OBJECT_0),
        (pcs(objects=[(7, 100, 50)]), UPDATES_OBJECT_0),
        (SHOWS_OBJECT_0, pcs(state=0x00, objects=[(0, 65000, 50)])),
        (SHOWS_OBJECT_0, UPDATES_OBJECT_0[:11]),
    ],
    ids=['no object', 'outside the screen', 'wrong object id', 'update outside the screen', 'cut update'],
)
def test_a_subtitle_that_fades_in_with_a_corrupted_composition_keeps_its_ink(composition, update, name):
    data = shown_set(composition, block_ods(0, 40, 5), palettes=[(1, 255, 128, 128, 0)])
    data += update_set(pds([(1, 255, 128, 128, 255)]), pts=9000, composition=update)
    data += clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (5, 40)


def test_a_new_image_with_no_palette_uses_the_palette_of_an_earlier_display_set(name):
    """2 texts on the screen: the second one is replaced, with no new palette."""
    dark = ((1, 16, 128, 128, 255),)
    both = ((0, 100, 900), (1, 1700, 100))
    data = b''.join(
        [
            # an earlier epoch: its palette is not used
            shown_set(pcs(objects=((0, 100, 900),)), block_ods(0, 20, 8), palettes=dark),
            shown_set(pcs(objects=both), block_ods(0, 20, 8), block_ods(1, 8, 20), pts=2 * 90000),
            segment(SegmentType.PCS, pcs(state=0, objects=both), pts=4 * 90000),
            segment(SegmentType.WDS, wds(), pts=4 * 90000),
            segment(SegmentType.ODS, block_ods(0, 30, 8), pts=4 * 90000),
            segment(SegmentType.END, b'', pts=4 * 90000),
            clear_set(number=3, pts=6 * 90000),
        ]
    )

    items = read_items(read_display_sets(data, name), name)

    assert [(item.start, item.end) for item in items][1:] == [(2000, 4000), (4000, 6000)]
    assert (items[2].height, items[2].width) == (8, 30)


def test_an_empty_object_with_the_same_id_does_not_remove_the_image(name):
    data = shown_set(SHOWS_OBJECT_0, block_ods(0, 40, 5), ods(b'', 0, 0)) + clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (5, 40)


def test_an_object_with_no_first_segment_does_not_stop_the_rip(name):
    data = shown_set(SHOWS_OBJECT_0, b'\x00\x00\x00\x40' + text_image_data()) + clear_set(number=1, pts=2 * 90000)

    (item,) = read_items(read_display_sets(data, name), name)

    assert item.bitmap.shape == (HEIGHT - 1, 48)
