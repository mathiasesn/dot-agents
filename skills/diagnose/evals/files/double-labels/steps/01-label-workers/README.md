# labels

Workers book each parcel with the carrier and store its label. A parcel gets exactly one label.

- A worker holds a claim on a parcel while it works. If the worker dies, another one takes the
  parcel once the claim has run out. A parcel whose booking failed is free again at once.
- Every host runs two workers, as threads of one process.
- A booking that is never used costs nothing: the carrier drops it after a day.

The database is already in production and there is no migration step, so `connect` has to work with
the tables as they are there. Run the tests with `python3 -m unittest discover`.
