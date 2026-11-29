import re


class DataMasker:
    def __init__(self, mask_char: str = "*"):
        self.mask_char = mask_char

        # 1. Email
        self.email_pattern = re.compile(
            r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
        )

        # 2. Банковские карты (16 цифр)
        self.card_pattern = re.compile(
            r"(?<!\d)(?:\d{4}[\s\-]?){3}\d{4}(?!\d)"
        )

        # 3. СНИЛС (форматы: 112-233-445 95, 112-233-445-95, 112 233 445 95)
        self.snils_pattern = re.compile(
            r"(?<!\d)\d{3}[\s\-]\d{3}[\s\-]\d{3}[\s\-]\d{2}(?!\d)"
        )

        # 4. Телефоны РФ/СНГ
        self.phone_pattern = re.compile(
            r"(?<!\d)(?:\+7|8)[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}(?!\d)"
        )

    @staticmethod
    def _is_valid_luhn(digits: str) -> bool:
        total = 0
        for index, char in enumerate(reversed(digits)):
            num = int(char)
            if index % 2 == 1:
                num *= 2
                if num > 9:
                    num -= 9
            total += num
        return total % 10 == 0

    @staticmethod
    def _is_valid_snils(digits: str) -> bool:
        """
        Проверяет 11 цифр СНИЛС по алгоритму ПФР.
        """
        if len(digits) != 11:
            return False

        # Номера до 001-001-998 включительно не имеют контрольной суммы (отсекаем нули/фейки)
        if int(digits[:9]) <= 1001998:
            return False

        # Умножаем первые 9 цифр на веса 9, 8, 7, ..., 1
        total = sum(int(digits[i]) * (9 - i) for i in range(9))

        if total > 101:
            total %= 101
        expected_checksum = 0 if total in (100, 101) else total

        actual_checksum = int(digits[9:])
        return expected_checksum == actual_checksum

    def _mask_email_match(self, match: re.Match) -> str:
        email = match.group(0)
        local_part, domain = email.split("@")

        if len(local_part) <= 2:
            masked_local = self.mask_char * 3
        else:
            masked_local = local_part[0] + (self.mask_char * 3)

        return f"{masked_local}@{domain}"

    def _mask_phone_match(self, match: re.Match) -> str:
        phone = match.group(0)
        result = []
        digit_index = 0

        for char in phone:
            if char.isdigit():
                if 4 <= digit_index <= 8:
                    result.append(self.mask_char)
                else:
                    result.append(char)
                digit_index += 1
            else:
                result.append(char)

        return "".join(result)

    def _mask_card_match(self, match: re.Match) -> str:
        card = match.group(0)
        digits_only = "".join(char for char in card if char.isdigit())

        if not self._is_valid_luhn(digits_only):
            return card

        result = []
        digit_index = 0
        for char in card:
            if char.isdigit():
                if 4 <= digit_index <= 11:
                    result.append(self.mask_char)
                else:
                    result.append(char)
                digit_index += 1
            else:
                result.append(char)

        return "".join(result)

    def _mask_snils_match(self, match: re.Match) -> str:
        snils = match.group(0)
        digits_only = "".join(char for char in snils if char.isdigit())

        if not self._is_valid_snils(digits_only):
            return snils

        # Скрываем первые 9 цифр, оставляем последние 2 (контрольное число) и разделители
        result = []
        digit_index = 0
        for char in snils:
            if char.isdigit():
                if digit_index < 9:
                    result.append(self.mask_char)
                else:
                    result.append(char)
                digit_index += 1
            else:
                result.append(char)

        return "".join(result)

    def mask_text(self, text: str) -> str:
        text = self.email_pattern.sub(self._mask_email_match, text)
        text = self.card_pattern.sub(self._mask_card_match, text)
        text = self.snils_pattern.sub(self._mask_snils_match, text)
        text = self.phone_pattern.sub(self._mask_phone_match, text)
        return text


if __name__ == "__main__":
    masker = DataMasker(mask_char="*")

    sample_text = (
        "СНИЛС клиента: 112-233-445 95 (валидный), "
        "а вот фейк: 112-233-445 99 (не должен скрыться). "
        "Карта: 4111-1111-1111-1111, почта: artem@gmail.com, тел: +7 (999) 123-45-67."
    )

    print("ДО:\n", sample_text)
    print("\nПОСЛЕ:\n", masker.mask_text(sample_text))