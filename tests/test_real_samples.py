"""Decode public PGS and VobSub samples, and compare with the expected values.

The samples are real subtitles: the tests download them, and the repository has only their checksums and a
summary of each track. Run with `--real-samples`. See `docs/real-samples.md`.
"""

import hashlib
import os
import shutil
import typing
import urllib.request

import pytest

from pgsrip import Media, Options, Workspace
from pgsrip.api import decode
from pgsrip.formats.item import Item
from pgsrip.formats.scrub_vobsub import scrub_vobsub
from pgsrip.formats.vobsub import read_items
from pgsrip.sources.base import SourceError
from pgsrip.utils import cache_dir, format_time

from . import from_yaml

DATA = from_yaml(__file__)


@pytest.fixture(scope='session')
def samples_dir(pytestconfig: pytest.Config) -> str:
    if not pytestconfig.getoption('--real-samples'):
        pytest.skip('needs --real-samples: the tests download public samples')

    path = os.environ.get('PGSRIP_SAMPLES_DIR') or cache_dir('samples')
    os.makedirs(path, exist_ok=True)
    return path


def md5(path: str) -> str:
    with open(path, mode='rb') as f:
        return hashlib.file_digest(f, 'md5').hexdigest()


def download(samples_dir: str, name: str) -> str:
    """The path of the sample file. Download it on first use, and check its MD5. Write an idx that has its text here."""
    sample = DATA['files'][name]
    path = os.path.join(samples_dir, name)
    if 'text' in sample:
        with open(path, mode='w', encoding='ascii') as f:
            f.write(sample['text'])
        return path

    if not os.path.isfile(path) or md5(path) != sample['md5']:
        with urllib.request.urlopen(sample['url'], timeout=300) as response, open(path, mode='wb') as f:
            shutil.copyfileobj(response, f)
        actual = md5(path)
        if actual != sample['md5']:
            os.remove(path)
            pytest.fail(f'{name}: MD5 {actual} is not {sample["md5"]}. The sample on the server changed.')
    return path


def describe(item: Item) -> str:
    top, left, bottom, right = item.box
    return f'{format_time(item.start)} --> {format_time(item.end)} ink {right - left}x{bottom - top} at {left},{top}'


def digest(lines: list[bytes]) -> str:
    return hashlib.sha256(b'\n'.join(lines)).hexdigest()[:16]


def summarize(items: list[Item]) -> dict[str, object]:
    """The values that change when the decoder changes, with no subtitle content."""
    return {
        'items': len(items),
        'first': describe(items[0]) if items else None,
        'last': describe(items[-1]) if items else None,
        'times': digest([f'{i.start} {i.end} {i.x_offset} {i.y_offset}'.encode() for i in items]),
        'images': digest([f'{i.box} '.encode() + i.bitmap.tobytes() for i in items]),
    }


def rip_tracks(path: str) -> list[dict[str, object]]:
    tracks = []
    with Workspace() as workspace:
        for subtitle in Media(path).subtitles(Options(all_tracks=True), workspace):
            with subtitle:
                tracks.append(
                    {
                        'id': subtitle.track.id,
                        'language': str(subtitle.language),
                        'format': subtitle.track.format.name.lower(),
                        **summarize(decode(subtitle)),
                    }
                )
    return tracks


@pytest.mark.parametrize('scenario', DATA['scenarios'], ids=lambda scenario: scenario['files'][0])
def test_real_sample(samples_dir: str, scenario: dict[str, object]):
    # given
    files = scenario['files']
    assert isinstance(files, list)
    if files[0].endswith('.mkv') and not shutil.which('mkvmerge'):
        pytest.skip('needs MKVToolNix')
    path = [download(samples_dir, name) for name in files][0]

    # when
    if 'error' in scenario:
        with pytest.raises(SourceError) as error:
            rip_tracks(path)
        actual: object = str(error.value)
        expected = scenario['error']
    else:
        actual = rip_tracks(path)
        expected = scenario['tracks']

    # then
    assert actual == expected


@pytest.mark.xfail(strict=True, reason='a color with a luminance under MIN_INK_LUMINANCE is never ink')
def test_red_text_is_ink(samples_dir: str):
    if not shutil.which('mkvmerge'):
        pytest.skip('needs MKVToolNix')

    with Workspace() as workspace:
        (subtitle,) = Media(download(samples_dir, 'supsample.mkv')).subtitles(Options(), workspace)
        with subtitle:
            (item,) = decode(subtitle)

    assert item.bitmap.size > 0


@pytest.mark.parametrize(
    'scenario',
    [s for s in DATA['scenarios'] if s['files'][0].endswith('.idx') and 'tracks' in s],
    ids=lambda scenario: scenario['files'][0],
)
def test_scrubbed_real_vobsub_sample(samples_dir: str, scenario: dict[str, typing.Any]):
    # given
    idx_data, sub_data = (open(download(samples_dir, name), mode='rb').read() for name in scenario['files'])

    ink = 0
    for track in scenario['tracks']:
        # when
        new_idx, new_sub, _ = scrub_vobsub(idx_data, sub_data, track['id'], 'scrubbed')
        items = read_items(new_idx, new_sub, track['id'], 'scrubbed')

        # then: the same items in the same places
        summary = summarize(items)
        assert (summary['items'], summary['times']) == (track['items'], track['times'])
        ink += sum(item.bitmap.size > 0 for item in items)

    # then: no ink
    assert ink == scenario.get('scrubbed_ink', 0)
