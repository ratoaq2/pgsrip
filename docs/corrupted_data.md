# Corrupted data handling

Malformed PGS (bad muxing, truncated segments) is the norm, not exceptional. Degrade gracefully:

- `make_item` reads the optional fields of `formats/pgs.py` (`to_int` → `None` on empty slices). It fixes a
  missing end time, or logs and drops a bad item. An `Item` is made only with plain values.
- `read_segments` stops at a bad `PG` marker, at a short segment header, and at an unknown segment type, with a
  warning. The display sets before that point are read.
- `read_items` drops a display set with no PCS, with a composition state or an object sequence type that does
  not exist, or with a PCS or a WDS that is too short (`DisplaySet.error`), with a warning. `formats/scrub.py`
  keeps these display sets byte for byte: they reproduce the bug.
- The palette of an item is the PDS with the `palette_id` of the PCS, else the last PDS. An item with no PDS is
  dropped, with a warning.
- The debug files (`Segment.to_json`) write `invalid` for a field that cannot be read.
- Don't tighten these into hard failures without confirming that's actually wanted.

## VobSub

`formats/vobsub.py` follows the same rules: log and drop a bad item, do not stop the rip.

- `read_idx` ignores a line that it cannot read (palette, `id:`, `delay:`, `timestamp:`), with a warning.
- An idx with no `palette:` line (idx v3) is frequent. Then the ink is the pattern (pixel value 1), when it is
  visible. The real samples of samples.ffmpeg.org show the text in the pattern, and the outline or the shadow
  in the emphasis values.
- `read_spu` stops at a byte that is not a start code, or at the end of the data. `make_item` drops an SPU that is
  shorter than its size (a truncated `.sub`, or a `filepos` after the end of the file).
- After an unknown or truncated command, `read_control` continues at the next control sequence. The values
  before the bad command stay. An item is dropped only when it has no start command, no display area, no RLE
  offsets, or no colors.
- A missing stop command: the item ends before the next item, with the PGS rule (`MAX_END_FIX_GAP_MS`), else it
  is dropped.
- A missing pixel of a truncated RLE image gets the pixel value 0 (background).
