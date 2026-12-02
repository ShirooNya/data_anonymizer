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


@dataclass(frozen=True)
class MaskingResult:
    masked_text: str
    entities: list[MaskedEntityResult]


class DataMasker:
    def __init__(
        self,
        mask_char: str = "*",
        strategy: MaskingStrategy = MaskingStrategy.PARTIAL,
        rules: tuple[MaskingRuleConfig, ...] = DEFAULT_RULES,
    ):
        self.mask_char = mask_char
        self.strategy = strategy
        self.detector = EntityDetector(rules=rules)

    def mask_text(self, text: str) -> MaskingResult:
        detected = self.detector.detect(text)
        if not detected:
            return MaskingResult(masked_text=text, entities=[])

        replacements = [self._apply_strategy(entity) for entity in detected]

        # Заменяем с конца к началу, чтобы не сдвигать индексы предыдущих сущностей
        masked = text
        for entity, replacement in zip(reversed(detected), reversed(replacements)):
            masked = masked[: entity.start] + replacement + masked[entity.end :]

        entities_meta = [
            MaskedEntityResult(
                entity_type=entity.entity_type,
                start_index=entity.start,
                end_index=entity.end,
                replacement=replacement,
            )
            for entity, replacement in zip(detected, replacements)
        ]

        return MaskingResult(masked_text=masked, entities=entities_meta)

    def _apply_strategy(self, entity: DetectedEntity) -> str:
        if self.strategy == MaskingStrategy.FULL:
            return f"[REDACTED_{entity.entity_type.value}]"

        if self.strategy == MaskingStrategy.HASH:
            return hashlib.sha256(entity.value.encode("utf-8")).hexdigest()

        return self._partial_mask(entity)

    def _partial_mask(self, entity: DetectedEntity) -> str:
        value = entity.value
        et = entity.entity_type

        if et == EntityType.EMAIL:
            local_part, domain = value.split("@", maxsplit=1)
            # Фиксированная длина маски исключает утечку длины локальной части
            masked_local = (
                self.mask_char * 3
                if len(local_part) <= 2
                else f"{local_part[0]}{self.mask_char * 3}"
            )
            return f"{masked_local}@{domain}"

        if et == EntityType.PHONE:
            return self._mask_digits_range(value, start_digit=4, end_digit=8)

        if et == EntityType.CREDIT_CARD:
            return self._mask_digits_range(value, start_digit=4, end_digit=11)

        if et == EntityType.SNILS:
            return self._mask_digits_range(value, start_digit=0, end_digit=8)

        if et == EntityType.PASSPORT:
            return "".join(self.mask_char if ch.isdigit() else ch for ch in value)

        if et == EntityType.NAME:
            return " ".join(f"{word[0]}." for word in value.split())

        return self.mask_char * len(value)

    def _mask_digits_range(self, value: str, start_digit: int, end_digit: int) -> str:
        result: list[str] = []
        digit_idx = 0
        for ch in value:
            if ch.isdigit():
                result.append(self.mask_char if start_digit <= digit_idx <= end_digit else ch)
                digit_idx += 1
            else:
                result.append(ch)
        return "".join(result)