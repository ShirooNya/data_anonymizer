import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models.rule import MaskingRule
from src.engine.patterns import DEFAULT_RULES, MaskingRuleConfig
from src.schemas.rule import RuleCreate, RuleUpdate


class RuleService:
    def __init__(self, session: AsyncSession):
        self.session = session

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
        return rule

    async def update(self, rule: MaskingRule, payload: RuleUpdate) -> MaskingRule:
        for field, value in payload.model_dump(exclude_unset=True).items():
            setattr(rule, field, value)
        await self.session.commit()
        await self.session.refresh(rule)
        return rule

    async def delete(self, rule: MaskingRule) -> None:
        await self.session.delete(rule)
        await self.session.commit()

    async def get_active_engine_rules(self) -> tuple[MaskingRuleConfig, ...]:
        # Graceful degradation: при сбое БД или пустой таблице работаем на встроенных правилах
        try:
            db_rules = await self.list_rules(active_only=True)
        except Exception:
            return DEFAULT_RULES

        if not db_rules:
            return DEFAULT_RULES

        compiled: list[MaskingRuleConfig] = []
        for r in db_rules:
            try:
                compiled.append(
                    MaskingRuleConfig(
                        entity_type=r.entity_type,
                        pattern=re.compile(r.pattern),
                        priority=r.priority,
                        validator=r.validator_type,
                        strategy=r.strategy,
                        mask_char=r.mask_char,
                    )
                )
            except re.error:
                continue

        return tuple(compiled) if compiled else DEFAULT_RULES