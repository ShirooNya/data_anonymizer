import asyncio

from sqlalchemy.dialects.postgresql import insert

from src.db.models.rule import MaskingRule
from src.db.session import async_session_factory
from src.engine.patterns import DEFAULT_RULES, EntityType

_RULE_NAMES: dict[EntityType, str] = {
    EntityType.EMAIL: "Email (default)",
    EntityType.CREDIT_CARD: "Bank Card PAN (default)",
    EntityType.SNILS: "SNILS (default)",
    EntityType.PHONE: "Phone RU (default)",
    EntityType.PASSPORT: "Passport RF (default)",
    EntityType.NAME: "Full Name RU (default)",
}


async def seed_default_rules() -> None:
    rows = [
        {
            "name": _RULE_NAMES.get(rule.entity_type, f"{rule.entity_type.value} (default)"),
            "entity_type": rule.entity_type,
            "pattern": rule.pattern.pattern,
            "validator_type": rule.validator,
            "strategy": rule.strategy,
            "mask_char": rule.mask_char,
            "priority": rule.priority,
            "is_active": True,
        }
        for rule in DEFAULT_RULES
    ]

    async with async_session_factory() as session:
        stmt = insert(MaskingRule).values(rows).on_conflict_do_nothing(index_elements=["name"])
        await session.execute(stmt)
        await session.commit()


if __name__ == "__main__":
    asyncio.run(seed_default_rules())
    print("Default masking rules seeded.")