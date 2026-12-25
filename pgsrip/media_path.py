from __future__ import annotations

import os
import re
import time
from copy import copy
from datetime import timedelta

from babelfish import Language

from pgsrip.track_flags import TrackFlags

#: trailing `.track<n>` token: a 1-based ordinal (2, 3, ...) among colliding tracks, breaking a naming
#: collision; the first (lowest-id) track of a group stays unlabeled.
TRACK_NUMBER_PATTERN = re.compile(r'^track(\d+)$')


class MediaPath:
    def __init__(self, path: str):
        file_part, extension = os.path.splitext(path)
        self.extension = extension[1:] if extension else None

        tokens = file_part.split('.')
        track_number: int | None = None
        if len(tokens) > 1:
            match = TRACK_NUMBER_PATTERN.match(tokens[-1])
            if match:
                track_number = int(match.group(1))
                tokens = tokens[:-1]

        # the first token is always the name
        first_flag = 1 + len(TrackFlags.parse(tokens[1:])[1])
        # the language is before the flags. Else the first flag token can be the language: `hi` is also Hindi.
        for i in (first_flag - 1, first_flag):
            if 0 < i < len(tokens) and (language := Language.fromcleanit(tokens[i])):
                self.language = language
                self.base_path = '.'.join(tokens[:i])
                self.flags = TrackFlags.parse(tokens[i + 1 :])[0]
                self.track_number = track_number
                break
        else:
            self.language = Language.fromcleanit('und')
            self.base_path = file_part
            self.flags = TrackFlags()
            self.track_number = None

        #: the input path, used as long as the parsed parts do not change: a non-canonical language token
        #: (e.g. `fre`) does not render back as it was (`fr`).
        self._source = (path, self._parts())

    def _parts(self) -> tuple[str, Language, TrackFlags, int | None, str | None]:
        return self.base_path, self.language, self.flags, self.track_number, self.extension

    def __repr__(self) -> str:
        return f'<{self.__class__.__name__} [{str(self)}]>'

    def __str__(self) -> str:
        path, source_parts = self._source
        if self._parts() == source_parts:
            return path

        parts = [self.base_path]
        if self.language:
            parts.append(str(self.language))
        parts.extend(self.flags.tokens())
        if self.track_number is not None:
            parts.append(f'track{self.track_number}')
        result = '.'.join(parts)
        return f'{result}.{self.extension}' if self.extension else result

    @property
    def age(self) -> timedelta:
        return timedelta(seconds=time.time() - os.path.getmtime(str(self)))

    def exists(self) -> bool:
        return os.path.exists(str(self))

    def replace(
        self,
        base_path: str | None = None,
        language: Language | None = None,
        extension: str | None = None,
        flags: TrackFlags | None = None,
        track_number: int | None = None,
    ) -> MediaPath:
        media_path = copy(self)
        if base_path is not None:
            media_path.base_path = base_path
        if flags is not None:
            media_path.flags = flags
        if track_number is not None:
            media_path.track_number = track_number
        if language is not None:
            media_path.language = language
        if extension is not None:
            media_path.extension = extension
        return media_path
