from __future__ import annotations

import os
import typing

import click
from cleanit import Config

from pgsrip.diagnostics import Check
from pgsrip.plugin import PluginOption
from pgsrip.postprocessors.base import PostProcessor, PostProcessorFactory

if typing.TYPE_CHECKING:
    from pgsrip.cue import Cue
    from pgsrip.sources.base import Track


#: only the OCR errors: pgsrip rips the subtitles as they are, and does not clean them
DEFAULT_TAGS = ('ocr',)


class CleanitPostProcessor(PostProcessor, PostProcessorFactory):
    """The default post-processor: applies the cleanit rules of the track language to each cue."""

    options: typing.ClassVar[tuple[PluginOption, ...]] = (
        PluginOption('config', click.Path(), default=None, help='Path of the cleanit configuration file.'),
        PluginOption(
            'tag',
            multiple=True,
            default=DEFAULT_TAGS,
            aliases=('-t', '--tag'),
            help='Rule tag to use: ocr, tidy, no-sdh, no-lyrics, no-spam, no-style, minimal (ocr and tidy), default '
            '(all except no-style), all, or a tag of your cleanit configuration file. Use it more than one time for '
            'more tags.',
        ),
    )

    def __init__(self, config_path: str | None = None, tags: typing.Collection[str] | None = None):
        self.config = Config.from_path(config_path) if config_path else Config()
        self.tags = set(tags or DEFAULT_TAGS)

    @classmethod
    def from_settings(cls, settings: dict[str, typing.Any]) -> CleanitPostProcessor:
        path: str | None = settings['config']
        if path and not os.path.isfile(path):
            raise ValueError(f'Invalid cleanit configuration: {path}')

        try:
            post_processor = cls(path, settings['tag'])
        except Exception as e:
            # cleanit adds a note with the file or the rule. The text of a schema error has the full schema: `message`
            # is the reason only.
            place = ' '.join(['Invalid cleanit configuration', *getattr(e, '__notes__', [])])
            raise ValueError(f'{place}: {getattr(e, "message", e)}') from e

        if not post_processor.config.select_rules(tags=post_processor.tags):
            raise ValueError(f'No cleanit rules defined for {", ".join(sorted(post_processor.tags))}')

        return post_processor

    @classmethod
    def check(cls, settings: dict[str, typing.Any]) -> list[Check]:
        """The cleanit configuration file, for `pgsrip doctor`."""
        path: str | None = settings['config']
        if not path:
            return [Check('cleanit config', 'default')]
        if not os.path.isfile(path):
            return [Check('cleanit config', f'{path} (not found)', ok=False, hint='Set --cleanit-config to a file')]

        return [Check('cleanit config', path)]

    def process(self, cues: list[Cue], track: Track) -> list[Cue]:
        rules = self.config.select_rules(tags=self.tags, languages={track.language})
        for cue in cues:
            if cue.text:
                cue.text = rules.apply(cue.text, '')[0]

        return cues

    def __repr__(self) -> str:
        return f'<{self.__class__.__name__} [tags:{self.tags}]>'
