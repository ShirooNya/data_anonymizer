import re
from dataclasses import dataclass

from src.engine.patterns import (
    DEFAULT_RULES,
    NAME_STOP_WORDS,
    EntityType,
    MaskingRuleConfig,
    ValidatorType,
)
from src.engine.validators import is_valid_luhn, is_valid_snils

_VALIDATORS = {
    ValidatorType.LUHN: is_valid_luhn,
    ValidatorType.SNILS: is_valid_snils,
}

_LEADING_WORD_RE = re.compile(r"^\S+\s+")


@dataclass(frozen=True)
class DetectedEntity:
    entity_type: EntityType
    start: int
    end: int
    value: str
    rule: MaskingRuleConfig


class EntityDetector:
    def __init__(self, rules: tuple[MaskingRuleConfig, ...] = DEFAULT_RULES):
        self.rules = rules

    def detect(
        self,
        text: str,
        entity_types: set[EntityType] | frozenset[EntityType] | None = None,
    ) -> list[DetectedEntity]:
        candidates: list[DetectedEntity] = []

        for rule in self.rules:
            if entity_types is not None and rule.entity_type not in entity_types:
                continue

            validator = _VALIDATORS.get(rule.validator)

            for match in rule.pattern.finditer(text):
                start, end = match.start(), match.end()
                if start == end:
                    continue
                value = match.group(0)

                if rule.entity_type == EntityType.NAME:
                    trimmed = self._trim_name_stop_word(value, start)
                    if trimmed is None:
                        continue
                    value, start = trimmed

                if validator and not validator(value):
                    continue

                candidates.append(
                    DetectedEntity(
                        entity_type=rule.entity_type,
                        start=start,
                        end=end,
                        value=value,
                        rule=rule,
                    )
                )

        return self._resolve_overlaps(candidates)

    @staticmethod
    def _trim_name_stop_word(value: str, start: int) -> tuple[str, int] | None:
        words = value.split()
        if words[0].lower() not in NAME_STOP_WORDS:
            return value, start

        # После отсечения служебного слова должно остаться минимум 2 слова (имя + фамилия)
        if len(words) < 3:
            return None

        prefix_match = _LEADING_WORD_RE.match(value)
        if not prefix_match:
            return None

        shift = prefix_match.end()
        return value[shift:], start + shift

    @staticmethod
    def _resolve_overlaps(candidates: list[DetectedEntity]) -> list[DetectedEntity]:
        # Побеждает правило с большим priority; при равенстве — более длинный матч
        ordered = sorted(
            candidates,
            key=lambda e: (-e.rule.priority, -(e.end - e.start), e.start),
        )

        accepted: list[DetectedEntity] = []
        for candidate in ordered:
            if any(candidate.start < a.end and candidate.end > a.start for a in accepted):
                continue
            accepted.append(candidate)

        return sorted(accepted, key=lambda e: e.start)