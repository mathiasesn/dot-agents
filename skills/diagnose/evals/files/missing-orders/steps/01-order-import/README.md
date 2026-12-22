# orders

`python3 -m orders shop.csv orders.db` loads the shop's nightly file. It loads the whole file or nothing:
a bad row or an order number that is already stored stops the import with exit code 1.
The shop deletes the file after a day. Run the tests with `python3 -m unittest discover`.
