import re
from dataclasses import dataclass
from enum import Enum


class EntityType(str, Enum):
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    CREDIT_CARD = "CREDIT_CARD"
    SNILS = "SNILS"
    PASSPORT = "PASSPORT"
    NAME = "NAME"
    CUSTOM = "CUSTOM"


class MaskingStrategy(str, Enum):
    PARTIAL = "PARTIAL"
    FULL = "FULL"
    HASH = "HASH"


class ValidatorType(str, Enum):
    NONE = "NONE"
    LUHN = "LUHN"
    SNILS = "SNILS"


@dataclass(frozen=True)
class MaskingRuleConfig:
    entity_type: EntityType
    pattern: re.Pattern[str]
    priority: int
    validator: ValidatorType = ValidatorType.NONE
    strategy: MaskingStrategy = MaskingStrategy.PARTIAL
    mask_char: str = "*"
    name: str = ""


NAME_STOP_WORDS: frozenset[str] = frozenset({
    "клиент", "пользователь", "получатель", "отправитель",
    "заказчик", "сотрудник", "менеджер", "пациент",
    "привет", "здравствуйте", "уважаемый", "уважаемая",
    "гражданин", "гражданка",
})

# Приоритет решает конфликты перекрытия: более специфичные сущности выше
DEFAULT_RULES: tuple[MaskingRuleConfig, ...] = (
    MaskingRuleConfig(
        name="Email (default)",
        entity_type=EntityType.EMAIL,
        pattern=re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"),
        priority=100,
    ),
    MaskingRuleConfig(
        name="Bank Card PAN (default)",
        entity_type=EntityType.CREDIT_CARD,
        pattern=re.compile(r"(?<!\d)(?:\d{4}[\s\-]?){3}\d{4}(?!\d)"),
        priority=90,
        validator=ValidatorType.LUHN,
    ),
    MaskingRuleConfig(
        name="SNILS (default)",
        entity_type=EntityType.SNILS,
        pattern=re.compile(r"(?<!\d)\d{3}[\s\-]?\d{3}[\s\-]?\d{3}[\s\-]?\d{2}(?!\d)"),
        priority=80,
        validator=ValidatorType.SNILS,
    ),
    MaskingRuleConfig(
        name="Phone RU (default)",
        entity_type=EntityType.PHONE,
        pattern=re.compile(
            r"(?<!\d)(?:\+?7|8)[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}(?!\d)"
        ),
        priority=70,
    ),
    MaskingRuleConfig(
        name="Passport RF (default)",
        entity_type=EntityType.PASSPORT,
        pattern=re.compile(r"(?<!\d)\d{2}\s?\d{2}\s+\d{6}(?!\d)"),
        priority=60,
    ),
    MaskingRuleConfig(
        name="Full Name RU (default)",
        entity_type=EntityType.NAME,
        pattern=re.compile(r"\b[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,2}\b"),
        priority=50,
    ),
)