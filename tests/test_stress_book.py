import stress_book


def test_build_fills_every_area(tmp_path):
    book = stress_book.build(tmp_path)

    assert len(book["cards"]) == 12
    assert len(book["planned_cards"]) == 4
    assert len(book["people"]) > 0
    assert len(book["lines"]) == 25
