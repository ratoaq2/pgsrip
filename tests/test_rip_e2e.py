"""End-to-end rip tests: fabricated MKV in, ripped .srt out, driven through the CLI.

Tesseract is mocked (`fake_ocr`); MKVToolNix is mocked by default (`--media-backend fake`) and can be
run for real with `--media-backend real`/`both`. See docs/rip-e2e.md.
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
import typing

import numpy as np
import pysrt
import pytest
import yaml
from babelfish import Language
from click.testing import CliRunner

from pgsrip.api import decode, rip
from pgsrip.cli import pgsrip
from pgsrip.engines.base import Reading
from pgsrip.engines.tesseract import BORDER, MAX_TESS_DIMENSION, Composite, Gap, TesseractEngine
from pgsrip.formats.item import Item
from pgsrip.formats.pgs import read_display_sets, read_items
from pgsrip.media import Media, Workspace
from pgsrip.options import Options
from pgsrip.utils import MAX_DEFAULT_WORKERS, default_workers
from pgsrip.writers.srt import SrtWriter

from . import from_yaml
from .fabricate import (
    BACKENDS,
    MIN_MKVMERGE_VERSION,
    SAMPLE,
    TSV_KEYS,
    FakeMkvToolNix,
    FakeTesseract,
    MediaSpec,
    TrackSpec,
    fabricate_fake,
    fabricate_real,
    mkvmerge_version,
)
from .test_writers import FakeWriter

#: every language the matrix exercises, plus `osd`: with all "installed", `Tessdata.ensure` never
#: touches the network.
INSTALLED_CODES = {'eng', 'deu', 'fra', 'spa', 'por', 'chi_sim', 'chi_tra', 'jpn', 'osd'}


@pytest.fixture(autouse=True)
def tesseract_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never call tesseract and never download a traineddata file."""
    monkeypatch.setattr('pgsrip.engines.tessdata.tess.get_languages', lambda: sorted(INSTALLED_CODES))


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: typing.Any) -> None:
    temp_dir = tmp_path / 'temp'
    temp_dir.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(temp_dir))


@pytest.fixture
def toolnix() -> FakeMkvToolNix:
    return FakeMkvToolNix()


@pytest.fixture
def fake_ocr(toolnix: FakeMkvToolNix, monkeypatch: pytest.MonkeyPatch) -> FakeTesseract:
    ocr = FakeTesseract(toolnix)
    monkeypatch.setattr('pgsrip.api.decode', ocr.wrap_decode(decode))
    monkeypatch.setattr(TesseractEngine, 'read_pass', ocr.wrap_process(TesseractEngine.read_pass))
    monkeypatch.setattr(Composite, 'from_items', ocr.wrap_from_items(Composite.from_items))
    monkeypatch.setattr('pgsrip.engines.tesseract.tess.image_to_data', ocr.image_to_data)
    return ocr


@pytest.fixture
def fabricate_media(
    tmp_path: typing.Any, toolnix: FakeMkvToolNix, monkeypatch: pytest.MonkeyPatch, media_backend: str
) -> typing.Callable[[dict[str, typing.Any]], typing.Any]:
    def build(scenario: dict[str, typing.Any]) -> typing.Any:
        media_dir = tmp_path / 'media'
        media_dir.mkdir()
        specs = media_specs(scenario)
        if media_backend == 'fake':
            fabricate_fake(str(media_dir), specs, toolnix, monkeypatch)
        else:
            # a missing or too-old mkvmerge has to fail loudly, not skip: a green real-backend job
            # that tested nothing is worse than a red one.
            version = mkvmerge_version()
            assert version >= MIN_MKVMERGE_VERSION, (
                f'mkvmerge v{version} is older than the required v{MIN_MKVMERGE_VERSION}'
            )
            fabricate_real(str(media_dir), str(tmp_path / 'payloads'), specs)
            # fake_ocr still needs to know which text belongs to which track, on both backends.
            for spec in specs:
                toolnix.register(os.path.join(str(media_dir), spec.name), spec)

        for name, content in scenario.get('existing', {}).items():
            (media_dir / name).write_text(content, encoding='utf-8')

        return media_dir

    return build


@pytest.fixture
def media_backend() -> str:
    """Overridden by conftest.py's pytest_generate_tests for every test that requests it."""
    return 'fake'


def track_spec(track: dict[str, typing.Any]) -> TrackSpec:
    kwargs = dict(track)
    if 'texts' in kwargs:
        kwargs['texts'] = tuple(kwargs['texts'])
    if 'confidences' in kwargs:
        kwargs['confidences'] = tuple(kwargs['confidences'])
    return TrackSpec(**kwargs)


def media_spec(media: dict[str, typing.Any]) -> MediaSpec:
    return MediaSpec(name=media.get('name', 'movie.mkv'), tracks=tuple(track_spec(t) for t in media.get('tracks', [])))


def media_specs(scenario: dict[str, typing.Any]) -> list[MediaSpec]:
    if 'medias' in scenario:
        return [media_spec(m) for m in scenario['medias']]
    return [media_spec(scenario['media'])]


def written_subtitles(media_dir: typing.Any) -> set[str]:
    return {p.name for p in media_dir.iterdir() if p.suffix == '.srt'}


def read_cues(path: typing.Any, encoding: str | None = None) -> list[tuple[str, str, str]]:
    # never read the raw file text: pysrt writes os.linesep, which is CRLF on Windows.
    subs = pysrt.open(str(path), encoding=encoding or 'utf-8')
    return [(str(item.start), str(item.end), item.text) for item in subs]


def parameters_from_yaml(test_filename: str) -> list[typing.Any]:
    return [pytest.param(scenario, id=scenario['name']) for scenario in from_yaml(test_filename)]


@pytest.mark.parametrize('scenario', parameters_from_yaml(__file__))
def test_scenarios(
    scenario: dict[str, typing.Any],
    media_backend: str,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    # given
    if media_backend not in scenario.get('backends', list(BACKENDS)):
        pytest.skip(f'scenario is {scenario.get("backends")} only')
    media_dir = fabricate_media(scenario)

    # when
    result = CliRunner().invoke(pgsrip, ['rip', *scenario.get('args', []), str(media_dir)])

    # then
    # a failed track makes the rip exit with 1, also when the other tracks rip
    assert result.exit_code == (1 if 'failures' in scenario else 0), result.output
    for text in scenario.get('output', []) + scenario.get('failures', []):
        assert text in result.output

    expected = scenario.get('expected', {})
    assert written_subtitles(media_dir) == set(expected)
    for name, cues in expected.items():
        assert read_cues(media_dir / name, scenario.get('encoding')) == [tuple(c) for c in cues]

    if 'ocr_passes' in scenario:
        assert len(fake_ocr.passes) == scenario['ocr_passes']

    # nothing else appeared in the directory: no stray .sup extracts, no leftover temp files.
    expected_files = {s.name for s in media_specs(scenario)} | set(expected) | set(scenario.get('existing', {}))
    assert {p.name for p in media_dir.iterdir()} == expected_files


def test_all_silently_disables_one_per_language(
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any], fake_ocr: FakeTesseract
) -> None:
    """Pinned as-is: `--all --one-per-language` writes both files (`one_per_lang` vs `one_per_language` in
    `Media.subtitles` — `--all` sets `all_tracks=True`, which is also the flag `one_per_language` collapsing is
    gated on)."""
    scenario = {
        'media': {
            'name': 'movie.mkv',
            'tracks': [
                {'language': 'en', 'cues': 1, 'texts': ['Plain']},
                {'language': 'en', 'cues': 1, 'texts': ['SDH'], 'hearing_impaired': True},
            ],
        }
    }
    media_dir = fabricate_media(scenario)

    result = CliRunner().invoke(pgsrip, ['rip', '--all', '--one-per-language', str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.en.srt', 'movie.en.sdh.srt'}


def test_pgsrip_rips_without_naming_the_rip_command(
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any], fake_ocr: FakeTesseract
) -> None:
    scenario = {'media': {'name': 'movie.mkv', 'tracks': [{'language': 'en', 'cues': 1, 'texts': ['Hi there']}]}}
    media_dir = fabricate_media(scenario)

    result = CliRunner().invoke(pgsrip, [str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.en.srt'}


def test_a_corrupt_track_is_reported_with_the_scrub_command_to_run(
    media_backend: str, fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any], fake_ocr: FakeTesseract
) -> None:
    if media_backend != 'fake':
        pytest.skip('an empty payload is not a muxable .sup, this is fake-backend only')

    scenario = {'media': {'name': 'movie.mkv', 'tracks': [{'language': 'en', 'cues': 0}]}}
    media_dir = fabricate_media(scenario)

    result = CliRunner().invoke(pgsrip, ['rip', str(media_dir)])

    assert result.exit_code == 1, result.output
    assert '<CorruptDataError> No subtitle image in' in result.output
    assert 'pgsrip scrub' in result.output


def test_no_temporary_directory_is_left_behind(
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any], fake_ocr: FakeTesseract, tmp_path: typing.Any
) -> None:
    scenario = {'media': {'name': 'movie.mkv', 'tracks': [{'language': 'en', 'cues': 1, 'texts': ['Hi there']}]}}
    media_dir = fabricate_media(scenario)

    result = CliRunner().invoke(pgsrip, ['rip', str(media_dir)])

    assert result.exit_code == 0, result.output
    temp_root = tmp_path / 'temp'
    assert list(temp_root.iterdir()) == []


@pytest.fixture
def sample_items() -> list[Item]:
    with open(SAMPLE, 'rb') as f:
        display_sets = list(read_display_sets(f.read(), SAMPLE))
    return read_items(display_sets, SAMPLE)


def test_every_subtitle_image_is_composed_where_its_place_says(sample_items: list[Item]) -> None:
    """The contract the whole fake OCR rests on: the box of `placed` is where `from_items` actually drew it."""
    composites = Composite.from_items(sample_items, Gap(42, 112), MAX_TESS_DIMENSION, MAX_TESS_DIMENSION)
    assert len(composites) == 1
    assert sorted(item.index for item, _ in composites[0].placed) == [item.index for item in sample_items]
    for item, (top, left, bottom, right) in composites[0].placed:
        assert np.array_equal(composites[0].image[top:bottom, left:right], item.bitmap)


def test_composites_are_bounded_in_height(sample_items: list[Item]) -> None:
    """Issue #136: a long track must be split into several composites, each small enough for tesseract."""
    # the sample ink is about 28 x 405 px. 600 px wide fits one item per area; 340 px tall fits two areas
    # plus gap and border.
    max_width, max_height = 600, 340
    composites = Composite.from_items(sample_items, Gap(42, 112), max_width, max_height)

    assert len(composites) == 2
    assert sorted(item.index for c in composites for item, _ in c.placed) == [0, 1, 2]
    for composite in composites:
        height, width = composite.image.shape
        assert height <= max_height
        assert width <= max_width + 2 * BORDER
        for item, (top, left, bottom, right) in composite.placed:
            assert np.array_equal(composite.image[top:bottom, left:right], item.bitmap)


def test_an_area_taller_than_the_bound_gets_a_composite_of_its_own(sample_items: list[Item]) -> None:
    composites = Composite.from_items(sample_items, Gap(42, 112), 600, 1)

    assert [[item.index for item, _ in c.placed] for c in composites] == [[0], [1], [2]]


@pytest.mark.parametrize('parts', [1, 2, 3, 4])
def test_composites_split_the_areas_evenly_for_parallel_ocr(sample_items: list[Item], parts: int) -> None:
    # 600 px wide gives one area per item: 3 areas.
    composites = Composite.from_items(sample_items, Gap(42, 112), 600, MAX_TESS_DIMENSION, parts)

    assert len(composites) == min(parts, 3)
    assert sorted(item.index for c in composites for item, _ in c.placed) == [0, 1, 2]


@pytest.mark.parametrize(
    ('args', 'max_height', 'composites'),
    [
        pytest.param(['-w', '1'], 340, 2, id='the height bound splits a single worker pass'),
        pytest.param(['-w', '3'], MAX_TESS_DIMENSION, 3, id='parallel workers split the pass'),
    ],
)
def test_a_pass_split_into_several_composites_rips_every_cue_once(
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    max_height: int,
    composites: int,
) -> None:
    # the committed sample has 3 small cues: narrow the bounds instead of fabricating thousands of cues.
    from_items = Composite.from_items
    monkeypatch.setattr(
        Composite, 'from_items', lambda items, gap, _w, _h, parts: from_items(items, gap, 600, max_height, parts)
    )
    scenario = {'media': {'name': 'movie.mkv', 'tracks': [{'language': 'en', 'texts': ['One', 'Two', 'Three']}]}}
    media_dir = fabricate_media(scenario)

    result = CliRunner().invoke(pgsrip, ['rip', *args, str(media_dir)])

    assert result.exit_code == 0, result.output
    assert len(fake_ocr.passes) == 1
    assert len(fake_ocr.composites) == composites
    assert read_cues(media_dir / 'movie.en.srt') == [
        ('00:00:01,000', '00:00:03,000', 'One'),
        ('00:00:04,000', '00:00:06,000', 'Two'),
        ('00:00:07,000', '00:00:09,000', 'Three'),
    ]


def test_the_ripped_srt_has_the_expected_bytes(
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any], fake_ocr: FakeTesseract
) -> None:
    scenario = {'media': {'name': 'movie.mkv', 'tracks': [{'language': 'en', 'texts': ['Line one\nLine two', 'Café']}]}}
    media_dir = fabricate_media(scenario)

    result = CliRunner().invoke(pgsrip, ['rip', str(media_dir)])

    assert result.exit_code == 0, result.output
    expected = '1\n00:00:01,000 --> 00:00:03,000\nLine one\nLine two\n\n2\n00:00:04,000 --> 00:00:06,000\nCafé\n\n'
    assert (media_dir / 'movie.en.srt').read_bytes() == expected.replace('\n', os.linesep).encode('utf-8')


def test_a_second_writer_writes_its_missing_file_and_the_existing_srt_does_not_change(
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any], fake_ocr: FakeTesseract
) -> None:
    scenario = {
        'media': {'name': 'movie.mkv', 'tracks': [{'language': 'en', 'texts': ['One', 'Two', 'Three']}]},
        'existing': {'movie.en.srt': 'old srt'},
    }
    media_dir = fabricate_media(scenario)

    options = Options(writers=[SrtWriter(), FakeWriter()])
    with Workspace() as workspace:
        (subtitle,) = Media(str(media_dir / 'movie.mkv')).subtitles(options, workspace)
        assert rip(subtitle, options)

    assert len(fake_ocr.passes) == 1
    assert (media_dir / 'movie.en.srt').read_text(encoding='utf-8') == 'old srt'
    assert (media_dir / 'movie.en.fake').read_text(encoding='utf-8') == 'One\nTwo\nThree'


@pytest.mark.parametrize('existing', [{}, {'movie.en.srt': 'old srt'}], ids=['no file', 'existing file'])
def test_a_failed_write_leaves_no_partial_file(
    existing: dict[str, str],
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    """The next run skips a track with a subtitle file: a partial file is never completed."""
    # cp1252 has no `ł`: the write fails at the second cue
    scenario = {
        'media': {'name': 'movie.mkv', 'tracks': [{'language': 'en', 'texts': ['One', 'Paweł', 'Three']}]},
        'existing': existing,
    }
    media_dir = fabricate_media(scenario)

    result = CliRunner().invoke(pgsrip, ['rip', '--force', '--encoding', 'cp1252', str(media_dir)])

    assert result.exit_code == 1
    assert 'UnicodeEncodeError' in result.output
    files = {path.name: path.read_text(encoding='utf-8') for path in media_dir.iterdir() if path.suffix != '.mkv'}
    assert files == existing


def test_an_unknown_format_is_a_usage_error(
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any], fake_ocr: FakeTesseract
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)

    result = CliRunner().invoke(pgsrip, ['rip', '--format', 'vtt', str(media_dir)])

    assert result.exit_code == 2
    assert "Invalid value for '--format'" in result.output
    assert written_subtitles(media_dir) == set()


def test_the_default_worker_count_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, 'cpu_count', lambda: 64)
    monkeypatch.setattr(os, 'process_cpu_count', lambda: 64, raising=False)
    monkeypatch.setattr(os, 'sched_getaffinity', lambda _pid: set(range(64)), raising=False)

    assert default_workers() == MAX_DEFAULT_WORKERS


@dataclasses.dataclass(eq=False)
class FakeItem:
    height: int = 50
    width: int = 500


def test_the_retry_passes_stop_when_a_pass_would_repeat_the_last_one(monkeypatch: pytest.MonkeyPatch) -> None:
    # 20 or more items that no pass can read: the passes must stop, not repeat the same pass forever
    items: typing.Any = [FakeItem() for _ in range(25)]
    engine = TesseractEngine()
    monkeypatch.setattr(engine.tessdata, 'ensure', lambda *args, **kwargs: None)
    passes: list[tuple[int, int]] = []

    def process(
        items: list[typing.Any], language: typing.Any, confidence: int, max_width: int, *args: typing.Any
    ) -> typing.Any:
        passes.append((confidence, max_width))
        assert len(passes) <= 20, f'the passes do not stop: {passes[-3:]}'
        return {}

    monkeypatch.setattr(engine, 'read_pass', process)

    assert engine.recognize(items, Language('eng'), None) == [Reading(None)] * 25
    assert len(passes) == len(set(passes))


CONFIG_SCENARIO = {
    'media': {
        'name': 'movie.mkv',
        'tracks': [
            {'language': 'en', 'cues': 1, 'texts': ['Hello']},
            {'language': 'de', 'cues': 1, 'texts': ['Hallo']},
            {'language': 'fr', 'cues': 1, 'texts': ['Bonjour']},
        ],
    }
}


def write_config(path: typing.Any, languages: list[str]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    values = {'language': languages}
    path.write_text(json.dumps(values) if path.suffix == '.json' else yaml.safe_dump(values), encoding='utf-8')
    return str(path)


@pytest.mark.parametrize('extension', ['.json', '.yml', '.yaml'])
def test_the_config_file_in_the_current_directory_sets_the_defaults(
    extension: str,
    tmp_path: typing.Any,
    monkeypatch: pytest.MonkeyPatch,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)
    write_config(tmp_path / 'cwd' / f'pgsrip{extension}', ['de'])
    monkeypatch.chdir(tmp_path / 'cwd')

    result = CliRunner().invoke(pgsrip, [str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.de.srt'}


@pytest.mark.parametrize('extension', ['.json', '.yml', '.yaml'])
def test_the_config_file_in_the_user_config_directory_sets_the_defaults(
    extension: str,
    user_config_dir: typing.Any,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)
    write_config(user_config_dir / f'config{extension}', ['de'])

    result = CliRunner().invoke(pgsrip, [str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.de.srt'}


def test_the_config_file_in_the_current_directory_wins_over_the_user_config_directory(
    tmp_path: typing.Any,
    user_config_dir: typing.Any,
    monkeypatch: pytest.MonkeyPatch,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)
    write_config(user_config_dir / 'config.yml', ['de'])
    write_config(tmp_path / 'cwd' / 'pgsrip.yml', ['fr'])
    monkeypatch.chdir(tmp_path / 'cwd')

    result = CliRunner().invoke(pgsrip, [str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.fr.srt'}


def test_the_config_option_wins_over_the_other_config_files(
    tmp_path: typing.Any,
    user_config_dir: typing.Any,
    monkeypatch: pytest.MonkeyPatch,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)
    write_config(user_config_dir / 'config.yml', ['de'])
    write_config(tmp_path / 'cwd' / 'pgsrip.yml', ['fr'])
    config = write_config(tmp_path / 'custom.json', ['en'])
    monkeypatch.chdir(tmp_path / 'cwd')

    result = CliRunner().invoke(pgsrip, ['--config', config, str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.en.srt'}


def test_a_later_config_option_wins(
    tmp_path: typing.Any,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)
    first = write_config(tmp_path / 'first.yml', ['de'])
    second = write_config(tmp_path / 'second.yml', ['fr'])

    result = CliRunner().invoke(pgsrip, ['rip', '--config', first, '--config', second, str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.fr.srt'}


def test_the_command_line_wins_over_the_config_file(
    tmp_path: typing.Any,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)
    config = write_config(tmp_path / 'config.yml', ['de'])

    result = CliRunner().invoke(pgsrip, ['--config', config, '-l', 'fr', str(media_dir)])

    assert result.exit_code == 0, result.output
    assert written_subtitles(media_dir) == {'movie.fr.srt'}


@pytest.mark.parametrize(
    'name, content, error',
    [
        ('config.yml', 'languages: [de]\npath: movie.mkv\n', 'Unknown option in'),
        ('config.yml', 'tesseract:\n  treshold: 90\n', 'tesseract_treshold'),
        ('config.toml', 'language = ["de"]\n', 'is not a .json, .yml or .yaml file'),
        ('config.yml', '- de\n', 'must contain option names and values'),
        ('config.json', '{"language": ', 'Cannot read'),
        ('config.yml', 'srt_age: 1d\n', 'Unknown option in'),
        ('config.yml', 'formats: [vtt]\n', "Invalid value for '--format'"),
    ],
)
def test_a_wrong_config_file_is_an_error(
    name: str,
    content: str,
    error: str,
    tmp_path: typing.Any,
    fabricate_media: typing.Callable[[dict[str, typing.Any]], typing.Any],
    fake_ocr: FakeTesseract,
) -> None:
    media_dir = fabricate_media(CONFIG_SCENARIO)
    config = tmp_path / name
    config.write_text(content, encoding='utf-8')

    result = CliRunner().invoke(pgsrip, ['--config', str(config), str(media_dir)])

    assert result.exit_code == 2
    assert error in result.output
    assert written_subtitles(media_dir) == set()


def test_tesseract_restores_the_environment_after_a_rip(
    monkeypatch: pytest.MonkeyPatch, sample_items: list[Item]
) -> None:
    monkeypatch.delenv('OMP_THREAD_LIMIT', raising=False)
    seen: list[str | None] = []

    def image_to_data(image: typing.Any, **config: typing.Any) -> dict[str, list[typing.Any]]:
        seen.append(os.environ.get('OMP_THREAD_LIMIT'))
        return {key: [] for key in TSV_KEYS}

    monkeypatch.setattr('pgsrip.engines.tesseract.tess.image_to_data', image_to_data)
    engine = TesseractEngine()
    monkeypatch.setattr(engine.tessdata, 'ensure', lambda *args, **kwargs: None)
    engine.recognize(sample_items, Language('eng'), None)

    # one tesseract process for each composite, in parallel: each one must use one core
    assert seen and set(seen) == {'1'}
    assert 'OMP_THREAD_LIMIT' not in os.environ
