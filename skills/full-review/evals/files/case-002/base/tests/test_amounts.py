from amounts import parse_amount


def test_parse_amount():
    assert parse_amount("12.50") == 1250
