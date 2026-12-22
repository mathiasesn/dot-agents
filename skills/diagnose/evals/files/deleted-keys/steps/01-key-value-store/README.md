# keep

A small key-value store on local disk for one process. A write that has returned survives a crash of
the process, whatever it was doing at the time. A write that was cut off may be there or not.

- `wal.log` holds writes that are not in a table yet.
- `*.table` files hold sorted records and never change once written.
- `MANIFEST` lists the live tables, oldest first.

Run the tests with `python3 -m unittest discover`.
