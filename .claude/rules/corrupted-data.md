---
paths:
  - "pgsrip/formats/pgs.py"
  - "pgsrip/formats/vobsub.py"
  - "pgsrip/media.py"
---

# Corrupted data

Malformed PGS and VobSub input is normal. Log and drop a bad item. Do not stop the whole rip. Do not change a
graceful fallback into an error unless the user agrees.

Read `docs/corrupted_data.md` before you change parsing, `make_item`, or the `None` handling.
