from exporter.export import rows_to_csv


def test_header():
    assert rows_to_csv([]).splitlines()[0] == "id,item,amount"
