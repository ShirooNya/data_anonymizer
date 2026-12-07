import hashlib
from dataclasses import dataclass

from src.engine.detector import DetectedEntity, EntityDetector
from src.engine.patterns import DEFAULT_RULES, EntityType, MaskingRuleConfig, MaskingStrategy


@dataclass(frozen=True)
class MaskedEntityResult:
    entity_type: EntityType
    start_index: int
    end_index: int
    replacement: str
    strategy: MaskingStrategy


@dataclass(frozen=True)
class MaskingResult:
    masked_text: str
    entities: list[MaskedEntityResult]


class DataMasker:
    def __init__(
        self,
        mask_char: str | None = None,
        strategy: MaskingStrategy | None = None,
        rules: tuple[MaskingRuleConfig, ...] = DEFAULT_RULES,
    ):
        self.mask_char = mask_char
        self.strategy = strategy
        self.detector = EntityDetector(rules=rules)

    def mask_text(
        self,
        text: str,
        entity_types: set[EntityType] | frozenset[EntityType] | None = None,
    ) -> MaskingResult:
        detected = self.detector.detect(text, entity_types=entity_types)
        if not detected:
            return MaskingResult(masked_text=text, entities=[])

        applied = [self._apply_strategy(entity) for entity in detected]

        # Заменяем с конца к началу, чтобы не сдвигать индексы предыдущих сущностей
        masked = text
        for entity, (replacement, _) in zip(reversed(detected), reversed(applied)):
            masked = masked[: entity.start] + replacement + masked[entity.end :]

        entities_meta = [
            MaskedEntityResult(
                entity_type=entity.entity_type,
                start_index=entity.start,
                end_index=entity.end,
                replacement=replacement,
                strategy=effective_strategy,
            )
            for entity, (replacement, effective_strategy) in zip(detected, applied)
        ]

        return MaskingResult(masked_text=masked, entities=entities_meta)

    def _apply_strategy(self, entity: DetectedEntity) -> tuple[str, MaskingStrategy]:
        strategy = self.strategy if self.strategy is not None else entity.rule.strategy
        mask_char = self.mask_char if self.mask_char is not None else entity.rule.mask_char

        if strategy == MaskingStrategy.FULL:
            return f"[REDACTED_{entity.entity_type.value}]", strategy

        if strategy == MaskingStrategy.HASH:
            return hashlib.sha256(entity.value.encode("utf-8")).hexdigest(), strategy

        return self._partial_mask(entity, mask_char), strategy

    def _partial_mask(self, entity: DetectedEntity, mask_char: str) -> str:
        value = entity.value
        et = entity.entity_type

        if et == EntityType.EMAIL:
            if "@" not in value:
                return mask_char * len(value)
            local_part, domain = value.split("@", maxsplit=1)
            # Фиксированная длина маски исключает утечку длины локальной части
            masked_local = (
                mask_char * 3
                if len(local_part) <= 2
                else f"{local_part[0]}{mask_char * 3}"
            )
            return f"{masked_local}@{domain}"

        if et == EntityType.PHONE:
            digit_count = sum(ch.isdigit() for ch in value)
            if digit_count <= 6:
                return self._mask_digits_range(value, 0, digit_count - 1, mask_char)
            return self._mask_digits_range(value, 4, digit_count - 3, mask_char)

        if et == EntityType.CREDIT_CARD:
            digit_count = sum(ch.isdigit() for ch in value)
            if digit_count <= 8:
                return self._mask_digits_range(value, 0, digit_count - 1, mask_char)
            return self._mask_digits_range(value, 4, digit_count - 5, mask_char)

        if et == EntityType.SNILS:
            return self._mask_digits_range(value, 0, 8, mask_char)

        if et == EntityType.PASSPORT:
            return "".join(mask_char if ch.isdigit() else ch for ch in value)

        if et == EntityType.NAME:
            return " ".join(f"{word[0]}." for word in value.split())

        return mask_char * len(value)

    @staticmethod
    def _mask_digits_range(
        value: str,
        start_digit: int,
        end_digit: int,
        mask_char: str,
    ) -> str:
        result: list[str] = []
        digit_idx = 0
        for ch in value:
            if ch.isdigit():
                result.append(mask_char if start_digit <= digit_idx <= end_digit else ch)
                digit_idx += 1
            else:
                result.append(ch)
        return "".join(result)
