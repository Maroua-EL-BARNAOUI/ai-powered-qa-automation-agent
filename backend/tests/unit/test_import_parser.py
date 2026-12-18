import pytest

from qa_agent.application.imports import HEADERS, parse_rows
from qa_agent.domain.errors import Problem


def test_duplicate_keys_are_flagged():
    row = "CART-01,CART,,Quantity check,,Enter 1,Quantity stays 1,high,boundary"
    data = (",".join(HEADERS) + f"\n{row}\n{row}\n").encode()
    first, second = parse_rows("cases.csv", data)
    assert first[2] == []
    assert second[2] == [{"field": "key", "code": "duplicate_import_key"}]


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("cases.xls", b"not an xls", "unsupported_media_type"),
        ("cases.csv", b"unknown\n", "invalid_import_header"),
        ("cases.csv", (",".join(HEADERS) + "\n").encode(), "empty_import"),
        ("cases.csv", b"\xff", "invalid_import_file"),
        ("cases.xlsx", b"not an xlsx", "invalid_import_file"),
    ],
)
def test_invalid_inputs(name, content, code):
    with pytest.raises(Problem) as error:
        parse_rows(name, content)
    assert error.value.code == code
