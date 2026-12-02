import hashlib
import pytest

from src.engine.masker import DataMasker
from src.engine.patterns import EntityType, MaskingStrategy


@pytest.fixture
def masker() -> DataMasker:
    return DataMasker(mask_char="*")


@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("Пиши на artem@gmail.com", "Пиши на a***@gmail.com"),
        ("Короткая почта a@vk.team.", "Короткая почта ***@vk.team."),
        ("Две буквы ab@yandex.ru!", "Две буквы ***@yandex.ru!"),
        ("Невалидная fake@domain не трогается", "Невалидная fake@domain не трогается"),
    ],
)
def test_mask_emails(masker, input_text, expected):
    assert masker.mask_text(input_text).masked_text == expected


@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("Тел: +7 (999) 123-45-67", "Тел: +7 (999) ***-**-67"),
        ("Слитно 89051112233 79051112233 ок", "Слитно 8905*****33 7905*****33 ок"),
        ("Через дефис 8-999-123-45-67", "Через дефис 8-999-***-**-67"),
        ("Номер заказа 89991234567890", "Номер заказа 89991234567890"),
    ],
)
def test_mask_phones(masker, input_text, expected):
    assert masker.mask_text(input_text).masked_text == expected


@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("Карта 4111-1111-1111-1111", "Карта 4111-****-****-1111"),
        ("Карта 4111 1111 1111 1111", "Карта 4111 **** **** 1111"),
        ("Артикул 4111-1111-1111-1112", "Артикул 4111-1111-1111-1112"),
        ("Артикул 4111111111111111", "Артикул 4111********1111"),
    ],
)
def test_mask_cards(masker, input_text, expected):
    assert masker.mask_text(input_text).masked_text == expected


@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("СНИЛС: 112-233-445 95", "СНИЛС: ***-***-*** 95"),
        ("Фейк: 112-233-445 99", "Фейк: 112-233-445 99"),
        ("Маленький: 001-001-998 00", "Маленький: 001-001-998 00"),
        ("Слитно: 11223344595", "Слитно: *********95"),
    ],
)
def test_mask_snils(masker, input_text, expected):
    assert masker.mask_text(input_text).masked_text == expected


@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("Паспорт: 4510 123456 выдан", "Паспорт: **** ****** выдан"),
        ("Серия и номер 45 10 123456.", "Серия и номер ** ** ******."),
        ("Заказ 4510123456 оплачен", "Заказ 4510123456 оплачен"),
    ],
)
def test_mask_passport(masker, input_text, expected):
    assert masker.mask_text(input_text).masked_text == expected


@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("Клиент Иван Иванов оплатил счёт", "Клиент И. И. оплатил счёт"),
        ("Получатель: Петров Сергей Алексеевич.", "Получатель: П. С. А.."),
        ("Обычное предложение с Заглавной буквы", "Обычное предложение с Заглавной буквы"),
    ],
)
def test_mask_names(masker, input_text, expected):
    assert masker.mask_text(input_text).masked_text == expected


def test_empty_and_plain_text(masker):
    assert masker.mask_text("").masked_text == ""
    assert (
        masker.mask_text("Просто обычный текст без данных 12345.").masked_text
        == "Просто обычный текст без данных 12345."
    )


def test_custom_mask_char():
    custom_masker = DataMasker(mask_char="#")
    assert custom_masker.mask_text("artem@gmail.com").masked_text == "a###@gmail.com"


def test_multiple_entities_in_one_text(masker):
    text = (
        "Иван, почта ivan@mail.ru, тел +7 (999) 123-45-67, "
        "карта 4111-1111-1111-1111, СНИЛС 112-233-445 95."
    )
    expected = (
        "Иван, почта i***@mail.ru, тел +7 (999) ***-**-67, "
        "карта 4111-****-****-1111, СНИЛС ***-***-*** 95."
    )
    assert masker.mask_text(text).masked_text == expected


def test_full_strategy():
    masker = DataMasker(strategy=MaskingStrategy.FULL)
    res = masker.mask_text("Почта artem@gmail.com, тел +7 (999) 123-45-67")
    assert res.masked_text == "Почта [REDACTED_EMAIL], тел [REDACTED_PHONE]"
    assert len(res.entities) == 2


def test_hash_strategy():
    masker = DataMasker(strategy=MaskingStrategy.HASH)
    email = "artem@gmail.com"
    expected_hash = hashlib.sha256(email.encode()).hexdigest()

    res = masker.mask_text(f"Почта {email}")
    assert res.masked_text == f"Почта {expected_hash}"


def test_metadata_indices(masker):
    text = "Клиент Иван Иванов, почта artem@gmail.com"
    res = masker.mask_text(text)

    assert len(res.entities) == 2
    name_entity, email_entity = res.entities

    assert name_entity.entity_type == EntityType.NAME
    assert text[name_entity.start_index : name_entity.end_index] == "Иван Иванов"

    assert email_entity.entity_type == EntityType.EMAIL
    assert text[email_entity.start_index : email_entity.end_index] == "artem@gmail.com"