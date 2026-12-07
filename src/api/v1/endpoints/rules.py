import asyncio
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError

from src.api.dependencies import get_rule_service
from src.core.config import settings
from src.engine.masker import DataMasker
from src.engine.patterns import MaskingRuleConfig
from src.engine.regex_safety import compile_safe_regex
from src.schemas.mask import MaskedEntitySchema
from src.schemas.rule import (
    RuleCreate,
    RuleDryRunRequest,
    RuleDryRunResponse,
    RuleResponse,
    RuleUpdate,
)
from src.services.rule_service import RuleService

router = APIRouter(prefix="/rules", tags=["Rules"])


def _is_unique_violation(exc: IntegrityError) -> bool:
    orig = exc.orig
    for candidate in (orig, getattr(orig, "__cause__", None)):
        if candidate is None:
            continue
        code = getattr(candidate, "sqlstate", None) or getattr(candidate, "pgcode", None)
        if code == "23505":
            return True
    return False


@router.get("", response_model=list[RuleResponse])
async def list_rules(
    active_only: bool = False,
    service: RuleService = Depends(get_rule_service),
) -> list[RuleResponse]:
    return await service.list_rules(active_only=active_only)


@router.post("/dry-run", response_model=RuleDryRunResponse)
async def dry_run_rule(payload: RuleDryRunRequest) -> RuleDryRunResponse:
    start_time = time.perf_counter()
    rule = MaskingRuleConfig(
        name="dry-run",
        entity_type=payload.entity_type,
        pattern=compile_safe_regex(payload.pattern),
        priority=100,
        validator=payload.validator_type,
        strategy=payload.strategy,
        mask_char=payload.mask_char,
    )
    masker = DataMasker(rules=(rule,))

    if len(payload.sample_text) >= settings.thread_offload_char_threshold:
        result = await asyncio.to_thread(masker.mask_text, payload.sample_text)
    else:
        result = masker.mask_text(payload.sample_text)

    elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
    return RuleDryRunResponse(
        masked_text=result.masked_text,
        detected_entities_count=len(result.entities),
        entities=[
            MaskedEntitySchema(
                type=e.entity_type,
                start_index=e.start_index,
                end_index=e.end_index,
                replacement=e.replacement,
                strategy=e.strategy,
            )
            for e in result.entities
        ],
        processing_time_ms=elapsed_ms,
    )


@router.get("/{rule_id}", response_model=RuleResponse)
async def get_rule(
    rule_id: uuid.UUID,
    service: RuleService = Depends(get_rule_service),
) -> RuleResponse:
    rule = await service.get_by_id(rule_id)
    if not rule:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")
    return rule


@router.post("", response_model=RuleResponse, status_code=status.HTTP_201_CREATED)
async def create_rule(
    payload: RuleCreate,
    service: RuleService = Depends(get_rule_service),
) -> RuleResponse:
    try:
        return await service.create(payload)
    except IntegrityError as exc:
        await service.session.rollback()
        if _is_unique_violation(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Rule with name '{payload.name}' already exists",
            ) from exc
        raise


@router.patch("/{rule_id}", response_model=RuleResponse)
async def update_rule(
    rule_id: uuid.UUID,
    payload: RuleUpdate,
    service: RuleService = Depends(get_rule_service),
) -> RuleResponse:
    rule = await service.get_by_id(rule_id)
    if not rule:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")

    try:
        return await service.update(rule, payload)
    except IntegrityError as exc:
        await service.session.rollback()
        if _is_unique_violation(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Rule with name '{payload.name}' already exists",
            ) from exc
        raise


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    rule_id: uuid.UUID,
    service: RuleService = Depends(get_rule_service),
) -> None:
    rule = await service.get_by_id(rule_id)
    if not rule:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")
    await service.delete(rule)
