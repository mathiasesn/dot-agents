# snap

Takes a snapshot of the shop: `python3 -m snap <site>` copies every file in `tables/` to
`snapshots/<name>/`. The shop is read-only meanwhile, so that the tables belong together.

- When it ends, the shop is writable again. That includes a failed copy, and somebody stopping it
  with Ctrl-C or `systemctl stop`, even if they do it twice.
- A snapshot is complete or it is not there. Nothing is written to it after it is closed.
- The first error ends it. A snapshot that can't be completed is not worth waiting for.

Run the tests with `python3 -m unittest discover`.
