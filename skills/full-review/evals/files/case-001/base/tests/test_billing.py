from billing import split_invoice


def test_even_split():
    assert split_invoice(300, 3) == [100, 100, 100]
