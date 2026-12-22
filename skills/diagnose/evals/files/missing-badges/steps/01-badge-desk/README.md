# badges

The front desk takes a photo and makes a badge. The doors ask `current` whose photo to show, and
let nobody in without a badge.

- A person has one badge: the last one that was made for them, at whichever desk. A badge is made
  when `save` starts. Its card can finish printing after the card of a later badge.
- A badge stops working 365 days after it was made. `expire` runs every night.

All desks share one database, and their clocks can be a few seconds apart. The warehouse desk still
runs version 1 (`legacy/v1.py`, a copy for reference). It gets this version in the spring; until
then we can't change it.

Run the tests with `python3 -m unittest discover`.
