#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from invoice import normalize_invoice_total


def expect(value, expected):
    actual = normalize_invoice_total(value)
    assert actual == expected, (value, actual, expected)


def expect_error(value):
    try:
        normalize_invoice_total(value)
    except ValueError:
        return
    raise AssertionError(f"expected ValueError for {value!r}")


expect(None, 0.0)
expect(0, 0.0)
expect(12, 12.0)
expect(12.5, 12.5)
expect("1,234.50", 1234.5)
expect(" $ 2,000.00 ", 2000.0)
expect_error(-1)
expect_error("-1")
expect_error("not-a-number")
expect_error("")
print("acceptance-ok")
