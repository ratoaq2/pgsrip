import os
import typing

from pgsrip.diagnostics import Check
from pgsrip.formats.vobsub import read_idx
from pgsrip.media_path import MediaPath
from pgsrip.sources.base import Format, Source, SourceError, Track, parse_language


def sub_path(idx_path: str) -> str:
    """The `.sub` file of a `.idx` file: the same name, with the extension in the same case."""
    base, extension = os.path.splitext(idx_path)
    return base + ('.SUB' if extension.isupper() else '.sub')


class VobSubSource(Source):
    """A `.idx` file and the `.sub` file next to it. Each track of the idx is a track: its id is the idx `index`.

    The language comes from the idx, else from the file name. The file name gives the flags.
    """

    install_hint: typing.ClassVar[str] = ''
    #: not `.sub`: text subtitle formats (MicroDVD, SubViewer) use it too
    extensions: typing.ClassVar[tuple[str, ...]] = ('.idx',)

    @classmethod
    def check(cls) -> list[Check]:
        return []

    def probe(self, path: str) -> list[Track]:
        sub = sub_path(path)
        if not os.path.isfile(sub):
            raise SourceError(f'{os.path.basename(sub)} not found next to the .idx file')

        with open(path, mode='rb') as f:
            idx = read_idx(f.read(), path)

        media_path = MediaPath(path)
        return [
            Track(
                t.index, None, parse_language(t.language) or media_path.language, media_path.flags, format=Format.VOBSUB
            )
            for t in idx.tracks
        ]

    def extract(self, path: str, targets: dict[int, str]) -> dict[int, str]:
        return dict.fromkeys(targets, path)
