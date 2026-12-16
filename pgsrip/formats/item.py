"""The subtitle image that the OCR engines read, with no detail of its format."""

from __future__ import annotations

import functools
import typing

import numpy as np
import numpy.typing as npt

from pgsrip.utils import format_time

#: a palette entry at least this bright is ink (black in the decoded image), else background (white)
MIN_INK_LUMINANCE = 128
#: a subtitle with no end time ends before the next one, when the next one starts within this gap
MAX_END_FIX_GAP_MS = 10_000


class Box(typing.NamedTuple):
    """A rectangle in pixels. The bottom row and the right column are not in it."""

    top: int
    left: int
    bottom: int
    right: int


class Image(typing.Protocol):
    """The encoded data of a subtitle image. `Item` decodes it on first use."""

    def decode(self) -> npt.NDArray[np.uint8]:
        """The image: 0 (ink) or 255 (background) for each pixel."""


class Item:
    """One subtitle image, with its start and end time: the input of the OCR engines. `read_items` makes it."""

    def __init__(self, index: int, start: int, end: int, image: Image, x_offset: int, y_offset: int, name: str):
        self.index = index
        #: in milliseconds
        self.start = start
        #: in milliseconds
        self.end = end
        self.image = image
        #: the position of the window on the screen
        self.x_offset = x_offset
        self.y_offset = y_offset
        #: the subtitle of the item, for the log messages
        self.name = name

    @functools.cached_property
    def _ink(self) -> tuple[tuple[int, int], npt.NDArray[np.uint8]]:
        """The (top, left) origin of the ink box in the image, and the image cropped to it.

        PGS objects often span the whole frame width: OCR only the ink. Only the cropped image is kept in
        memory.
        """
        data = self.image.decode()
        ink = data == 0
        rows = np.flatnonzero(ink.any(axis=1))
        cols = np.flatnonzero(ink.any(axis=0))
        if not len(rows):
            return (0, 0), data[:0, :0].copy()

        return (int(rows[0]), int(cols[0])), data[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1].copy()

    @property
    def bitmap(self) -> npt.NDArray[np.uint8]:
        return self._ink[1]

    @property
    def height(self) -> int:
        return int(self.bitmap.shape[0])

    @property
    def width(self) -> int:
        return int(self.bitmap.shape[1])

    @property
    def box(self) -> Box:
        """The box of the ink on the screen."""
        top, left = self._ink[0]
        top, left = self.y_offset + top, self.x_offset + left

        return Box(top, left, top + self.height, left + self.width)

    def __repr__(self) -> str:
        return f'<{self.__class__.__name__} [{self}]>'

    def __str__(self) -> str:
        return f'{self.name} [{format_time(self.start)} --> {format_time(self.end)}]'
