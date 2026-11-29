# #12 CSV export is missing the last order

Reported by support: user 42 has 3 orders, but `python -m exporter.cli 42` prints only
2 rows (book, pen). The lamp order is missing. Customers use the file for expense reports.
