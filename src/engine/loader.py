import asyncio
import hashlib
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from src.core.config import settings
from src.engine.patterns import (
    DEFAULT_RULES,
    EntityType,
    MaskingRuleConfig,
    MaskingStrategy,
    ValidatorType,
)
from src.engine.regex_safety import UnsafeRegexError, compile_safe_regex

logger = logging.getLogger(__name__)

RuleSource = Literal["database", "fallback"]


class RuleRecord(Protocol):
    id: object
    name: str
    entity_type: EntityType
    pattern: str
    validator_type: ValidatorType
    strategy: MaskingStrategy
    mask_char: str
    priority: int


@dataclass(frozen=True)
class RuleSnapshot:
    rules: tuple[MaskingRuleConfig, ...]
    source: RuleSource
    version: str


def compute_rules_version(rules: Sequence[MaskingRuleConfig]) -> str:
    digest = hashlib.sha256()
    for rule in rules:
        row = (
            f"{rule.name}|{rule.entity_type.value}|{rule.pattern.pattern}|"
            f"{rule.validator.value}|{rule.strategy.value}|{rule.mask_char}|{rule.priority}\n"
        )
        digest.update(row.encode("utf-8"))
    return digest.hexdigest()[:16]


DEFAULT_RULE_SNAPSHOT = RuleSnapshot(
    rules=DEFAULT_RULES,
    source="fallback",
    version=compute_rules_version(DEFAULT_RULES),
)


class RuleCache:
    def __init__(
        self,
        ttl_seconds: float = 60.0,
        fallback_ttl_seconds: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.ttl_seconds = ttl_seconds
        self.fallback_ttl_seconds = fallback_ttl_seconds
        self._clock = clock
        self._snapshot: RuleSnapshot | None = None
        self._expires_at: float = 0.0
        self._generation: int = 0
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def get_rules(
        self,
        loader: Callable[[], Awaitable[Sequence[RuleRecord]]],
    ) -> RuleSnapshot:
        now = self._clock()
        if self._snapshot is not None and now < self._expires_at:
            return self._snapshot

        async with self._get_lock():
            now = self._clock()
            if self._snapshot is not None and now < self._expires_at:
                return self._snapshot

            generation_before = self._generation
            snapshot, ttl = await self._load_snapshot(loader)

            # Не перезаписываем кэш устаревшим чтением, если во время запроса прошла инвалидация
            if self._generation == generation_before:
                self._snapshot = snapshot
                self._expires_at = self._clock() + ttl
            return snapshot

    async def _load_snapshot(
        self,
        loader: Callable[[], Awaitable[Sequence[RuleRecord]]],
    ) -> tuple[RuleSnapshot, float]:
        try:
            db_rules = await loader()
        except Exception as exc:
            logger.warning(
                "Failed to load masking rules from database; using built-in fallback",
                extra={"error_type": type(exc).__name__, "source": "fallback"},
            )
            return DEFAULT_RULE_SNAPSHOT, self.fallback_ttl_seconds

        if not db_rules:
            logger.info(
                "No active masking rules in database; using built-in fallback",
                extra={"source": "fallback", "rules_count": len(DEFAULT_RULES)},
            )
            return DEFAULT_RULE_SNAPSHOT, self.ttl_seconds

        compiled: list[MaskingRuleConfig] = []
        for record in db_rules:
            try:
                pattern = compile_safe_regex(record.pattern)
            except UnsafeRegexError as exc:
                logger.warning(
                    "Skipping invalid or unsafe masking rule from database",
                    extra={
                        "rule_id": str(record.id),
                        "rule_name": record.name,
                        "reason": str(exc),
                    },
                )
                continue

            compiled.append(
                MaskingRuleConfig(
                    name=record.name,
                    entity_type=record.entity_type,
                    pattern=pattern,
                    priority=record.priority,
                    validator=record.validator_type,
                    strategy=record.strategy,
                    mask_char=record.mask_char,
                )
            )

        if not compiled:
            logger.warning(
                "All active database rules failed validation; using built-in fallback",
                extra={"source": "fallback"},
            )
            return DEFAULT_RULE_SNAPSHOT, self.fallback_ttl_seconds

        rules_tuple = tuple(compiled)
        snapshot = RuleSnapshot(
            rules=rules_tuple,
            source="database",
            version=compute_rules_version(rules_tuple),
        )
        return snapshot, self.ttl_seconds

    def invalidate(self) -> None:
        self._generation += 1
        self._snapshot = None
        self._expires_at = 0.0

    def status(self) -> dict[str, object]:
        if self._snapshot is None:
            return {"loaded": False, "source": None, "rules_count": 0, "version": None}
        expired = self._clock() >= self._expires_at
        return {
            "loaded": not expired,
            "source": self._snapshot.source,
            "rules_count": len(self._snapshot.rules),
            "version": self._snapshot.version,
        }


rule_cache = RuleCache(
    ttl_seconds=settings.rules_cache_ttl_seconds,
    fallback_ttl_seconds=settings.rules_fallback_ttl_seconds,
)
