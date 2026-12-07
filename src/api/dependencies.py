from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_db
from src.services.mask_service import MaskService
from src.services.rule_service import RuleService


def get_rule_service(db: AsyncSession = Depends(get_db)) -> RuleService:
    return RuleService(db)


def get_mask_service(rule_service: RuleService = Depends(get_rule_service)) -> MaskService:
    return MaskService(rule_service)
