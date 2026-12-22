from click._compat import term_len


def test_ascii():
    assert term_len("hello") == 5
    assert term_len("\x1b[31mab\x1b[0m") == 2


def test_wide():
    assert term_len("日本語") == 6
    assert term_len("ｆｕｌｌ") == 8
    assert term_len("a日b") == 4


def test_zero_width():
    assert term_len("é") == 1
    assert term_len("a\u200bb") == 2
    assert term_len("❤️") == 1


def test_ansi_and_wide():
    assert term_len("\x1b[1m日\x1b[0m") == 2
