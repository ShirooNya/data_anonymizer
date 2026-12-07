import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models.rule import MaskingRule
from src.engine.loader import RuleCache, RuleSnapshot, rule_cache
from src.engine.patterns import MaskingRuleConfig
from src.schemas.rule import RuleCreate, RuleUpdate


class RuleService:
    def __init__(self, session: AsyncSession, cache: RuleCache = rule_cache):
        self.session = session
        self.cache = cache

    async def list_rules(self, active_only: bool = False) -> list[MaskingRule]:
        stmt = select(MaskingRule).order_by(MaskingRule.priority.desc(), MaskingRule.name)
        if active_only:
            stmt = stmt.where(MaskingRule.is_active.is_(True))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id(self, rule_id: uuid.UUID) -> MaskingRule | None:
        return await self.session.get(MaskingRule, rule_id)

    async def create(self, payload: RuleCreate) -> MaskingRule:
        rule = MaskingRule(**payload.model_dump())
        self.session.add(rule)
        await self.session.commit()
        await self.session.refresh(rule)
        self.cache.invalidate()
        return rule

    async def update(self, rule: MaskingRule, payload: RuleUpdate) -> MaskingRule:
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return rule
        for field, value in updates.items():
            setattr(rule, field, value)
        await self.session.commit()
        await self.session.refresh(rule)
        self.cache.invalidate()
        return rule

    async def delete(self, rule: MaskingRule) -> None:
        await self.session.delete(rule)
        await self.session.commit()
        self.cache.invalidate()

    async def get_active_rule_snapshot(self) -> RuleSnapshot:
        return await self.cache.get_rules(lambda: self.list_rules(active_only=True))

    async def get_active_engine_rules(self) -> tuple[MaskingRuleConfig, ...]:
        snapshot = await self.get_active_rule_snapshot()
        return snapshot.rules
