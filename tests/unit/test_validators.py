import pytest

from src.engine.validators import is_valid_luhn, is_valid_snils


@pytest.mark.parametrize(
    "value, expected",
    [
        ("4111-1111-1111-1111", True),
        ("4111 1111 1111 1111", True),
        ("378282246310005", True),       # 15 digits (Amex)
        ("4000000000006", True),         # 13 digits (min PAN)
        ("4000000000000000006", True),   # 19 digits (max PAN)
        ("4111-1111-1111-1112", False),  # invalid check digit
        ("400000000006", False),         # 12 digits (too short)
        ("40000000000000000002", False), # 20 digits (exceeds ISO/IEC 7812)
        ("not-a-card", False),
        ("", False),
    ],
)
def test_is_valid_luhn(value: str, expected: bool):
    assert is_valid_luhn(value) is expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("112-233-445 95", True),
        ("112-233-445-95", True),
        ("11223344595", True),
        ("112-233-458 00", True),   # sum == 100 -> checksum 00
        ("112-233-459 00", True),   # sum == 101 -> checksum 00
        ("112-233-468 01", True),   # sum == 102 -> 102 % 101 == 01
        ("001-001-999 65", True),   # first number above PFR threshold
        ("001-001-998 64", False),  # <= 001-001-998 excluded by PFR rules
        ("112-233-445 99", False),  # invalid checksum
        ("112-233-445 9", False),   # 10 digits
        ("112-233-445 950", False), # 12 digits
        ("", False),
    ],
)
def test_is_valid_snils(value: str, expected: bool):
    assert is_valid_snils(value) is expected
