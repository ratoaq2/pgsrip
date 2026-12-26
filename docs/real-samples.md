# Real samples

`tests/test_real_samples.py` decodes public PGS and VobSub samples of the FFmpeg project
(samples.ffmpeg.org and fate-suite.ffmpeg.org), and of the GitHub repositories SubtitleEdit/subtitleedit,
gwen-lg/subtile, and Sec-ant/BDSupReader. Many samples are real subtitles of commercial media. Do not
commit them. The repository has only their URLs, their MD5, and a summary of each track
(`tests/test_real_samples.yml`).

## Run

```
uv run pytest -q --tb=short tests/test_real_samples.py --real-samples
```

- `scripts/test.sh` also runs them.
- Without `--real-samples` (or `PGSRIP_REAL_SAMPLES=1`), the tests are skipped.
- The first run downloads about 205 MB to `cache_dir('samples')` (`%LOCALAPPDATA%\pgsrip\samples` on Windows,
  `~/.cache/pgsrip/samples` on Linux). `PGSRIP_SAMPLES_DIR` sets another directory.
- A file with a wrong MD5 is downloaded again. When the new file also has a wrong MD5, the test fails: the
  sample on the server changed.
- A URL of GitHub has a commit hash, so its file does not change.
- 3 samples of SubtitleEdit have only a `.sub`. Their idx has its text in `tests/test_real_samples.yml`. It was made
  for these tests from the times and the positions of the packets.
- The `.mkv` samples need MKVToolNix. Without it, they are skipped.
- No OCR: the tests stop after the decode. They do not need tesseract.

The workflow `.github/workflows/real-samples.yml` runs the tests on each pull request, on each push to `main`,
each week, and on request. It keeps the samples in the GitHub Actions cache.

`test_scrubbed_real_vobsub_sample` also scrubs each VobSub `.idx` sample. The scrubbed track must give the same
items, with the same `times`, and no ink. `scrubbed_ink` in the scenario of `tiny.idx` is an exception: its image is
so small that the decode of the blank image continues into the control bytes. The original image is not in the
scrubbed track.

## The summary of a track

For each track, the test compares:

- `items`: the number of items after the decode (before OCR and cleanit).
- `first`, `last`: the times and the ink box of the first and the last item.
- `times`: a digest of the times and the window position of all the items.
- `images`: a digest of the ink box and the cropped bitmap of all the items.

The summary has no subtitle text and no image. When a change of the decoder is correct, write the new values
in `tests/test_real_samples.yml`. The assertion shows them.

The expected values were compared with the ffmpeg decoder (`dvdsub`, `pgssub`): the same items, the same start
times, and end times within 1 ms. The table below gives the exceptions. Check a new sample in the same way before you add it.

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
| `sample_MKV_VobSub_PGS.mkv` | Both | A VobSub track and a PGS track in one MKV. |
| `sample_MKV_ffmpeg_VobSub_no_duration.mkv` | VobSub | The largest stop delay (65535) in each SPU: no end time, unlike ffmpeg. |
| `sample_VodSub_nonStandardLength.idx` | VobSub | Packs that are not 2048 bytes. |
| `sample_VodSub_stuffingBytes.idx` | VobSub | A stuffing byte in a pack header. |
| `sample_VodSub_windowStuffingWithoutPaddingStream.idx` | VobSub | Bytes after the last packet, with no padding stream. |
| `sample_vob_dvd_captions.vob`, `sample_vob_dvd_captions_one_pts.vob` | None | Closed captions: `SourceError`. |
| `example.idx` | VobSub | 1920x1080, with a palette. |
| `tiny.idx` | VobSub | One very small image. |
| `tiny-split.idx` | VobSub | Bytes between the 2 packets of the SPU: it is truncated, so no item. ffmpeg shows it. |
| `sample_BDSUP_multi_image.sup` | PGS | An END segment first, then 2 images with no end: no item. |
| `only_one.sup` | PGS | One item, 2048x858. |
| `sequence_without_ods.sup` | PGS | An epoch start with no image: an item with no ink. The last image has no end: no item. |
| `bdsupreader-01.sup` | PGS | 98 images that use the palette of an earlier display set. 2 objects, and vertical text. |
| `bdsupreader-02.sup` | PGS | 1280x720. |
| `bdsupreader-03.sup` | PGS | Text in 2 colors: the blue is not ink. Images in more than one segment. |
| `bdsupreader-04.sup` | PGS | Animated text: 554 acquisition points, 504 items with 2 objects. |
| `bdsupreader-09.sup` | PGS | An empty epoch start first. |

## Known failure

`test_red_text_is_ink` is a strict `xfail`. The text of `supsample.mkv` is pure red. Its luminance is under
`MIN_INK_LUMINANCE`, so the item has no ink, and the rip writes no cue for it. When a fix makes colored text
ink, remove the `xfail` and update the summary of `supsample.mkv`.
