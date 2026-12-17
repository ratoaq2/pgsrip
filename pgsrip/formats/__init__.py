import enum
import os


@enum.unique
class Format(enum.Enum):
    """The format of the data of a track. The value is the extension of each file of a track: the first is the main
    file.
    """

    #: Blu-ray subtitles: one `.sup` file
    PGS = ('.sup',)
    #: DVD subtitles: a `.idx` file and a `.sub` file with the same name
    VOBSUB = ('.idx', '.sub')

    @property
    def extensions(self) -> tuple[str, ...]:
        extensions: tuple[str, ...] = self.value
        return extensions

    def paths(self, path: str) -> tuple[str, ...]:
        """The path of each file of a track, from the path of its main file.

        The other files have the same name, with the extension in the same case.
        """
        base, extension = os.path.splitext(path)
        others = (e.upper() if extension.isupper() else e for e in self.extensions[1:])
        return path, *(base + e for e in others)
