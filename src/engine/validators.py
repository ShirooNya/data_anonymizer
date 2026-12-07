def is_valid_luhn(value: str) -> bool:
    digits = [int(ch) for ch in value if ch.isdigit()]
    # ISO/IEC 7812 ограничивает длину PAN диапазоном 13..19 цифр
    if not (13 <= len(digits) <= 19):
        return False

    total = 0
    for idx, num in enumerate(reversed(digits)):
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num

    return total % 10 == 0


def is_valid_snils(value: str) -> bool:
    digits = "".join(ch for ch in value if ch.isdigit())
    if len(digits) != 11:
        return False

    # Номера <= 001-001-998 по правилам ПФР не имеют контрольной суммы
    if int(digits[:9]) <= 1001998:
        return False

    total = sum(int(digits[i]) * (9 - i) for i in range(9))
    if total > 101:
        total %= 101

    expected = 0 if total in (100, 101) else total
    return expected == int(digits[9:])