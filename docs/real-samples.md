# Real samples

`tests/test_real_samples.py` decodes public PGS and VobSub samples of the FFmpeg project
(samples.ffmpeg.org and fate-suite.ffmpeg.org). The samples are real subtitles of commercial media. Do not
commit them. The repository has only their URLs, their MD5, and a summary of each track
(`tests/test_real_samples.yml`).

## Run

```
uv run pytest -q --tb=short tests/test_real_samples.py --real-samples
```

- Without `--real-samples` (or `PGSRIP_REAL_SAMPLES=1`), the tests are skipped.
- The first run downloads about 90 MB to `cache_dir('samples')` (`%LOCALAPPDATA%\pgsrip\samples` on Windows,
  `~/.cache/pgsrip/samples` on Linux). `PGSRIP_SAMPLES_DIR` sets another directory.
- A file with a wrong MD5 is downloaded again. When the new file also has a wrong MD5, the test fails: the
  sample on the server changed.
- The `.mkv` samples need MKVToolNix. Without it, they are skipped.
- No OCR: the tests stop after the decode. They do not need tesseract.

The workflow `.github/workflows/real-samples.yml` runs the tests each week, on request, and on a pull request
that changes the decoders or the sources. It keeps the samples in the GitHub Actions cache.

`test_scrubbed_real_vobsub_sample` also scrubs each VobSub `.idx` sample. The scrubbed track must give the same
items, with the same `times`, and no ink.

## The summary of a track

For each track, the test compares:

- `items`: the number of items after the decode (before OCR and cleanit).
- `first`, `last`: the times and the ink box of the first and the last item.
- `times`: a digest of the times and the window position of all the items.
- `images`: a digest of the ink box and the cropped bitmap of all the items.

The summary has no subtitle text and no image. When a change of the decoder is correct, write the new values
in `tests/test_real_samples.yml`. The assertion shows them.

The expected values were compared with the ffmpeg decoder (`dvdsub`, `pgssub`): the same items, the same start
times, and end times within 1 ms. Check a new sample in the same way before you add it.

## The samples

| Sample | Format | What it tests |
| --- | --- | --- |
| `vobsub.idx` | VobSub | idx v7 with a palette. The `.sub` is truncated: the last item is dropped. |
| `X.The.Movie.DVDivX-SChiZO.idx` | VobSub | idx v3 with no palette. 685 items. |
| `a_batrak_igazsaga_cd1.idx` | VobSub | The track index is 4, not 0. |
| `Traffic2.idx` | VobSub | 3 tracks in one idx. The language labels of the sample are wrong (ffmpeg shows the same). |
| `Traffic1.idx` | VobSub | No `.sub` file: `SourceError`. |
| `largeres_vobsub.mkv` | VobSub | 16 VobSub tracks in an MKV, 1920x1080. |
| `title03_track2.sup` | PGS | A full Blu-ray track: 2059 items. |
| `pgs_sub.sup` | PGS | One display set with no end: no item. |
| `dragon_tattoo.mkv` | PGS | A clear, then one image with no end: no item. |
| `supsample.mkv` | PGS | Red text. |

## Known failure

`test_red_text_is_ink` is a strict `xfail`. The text of `supsample.mkv` is pure red. Its luminance is under
`MIN_INK_LUMINANCE`, so the item has no ink, and the rip writes no cue for it. When a fix makes colored text
ink, remove the `xfail` and update the summary of `supsample.mkv`.
