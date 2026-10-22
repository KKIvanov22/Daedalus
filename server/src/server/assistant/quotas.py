"""Transactional daily token reservations, shared across API and worker replicas."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from server.models import AssistantDailyUsage


def reserve(db, message, user_id, project_id):
    from server.core.config import settings
    instant = datetime.now(timezone.utc)
    day = instant.date()
    # The last allowed request can exceed the cumulative cap by its input and
    # output. Token count is bounded conservatively by UTF-8 input bytes.
    amount = settings.assistant_max_total_tokens + settings.assistant_max_context_bytes + settings.assistant_max_output_tokens
    for scope, scope_id, limit in (("project", project_id, settings.assistant_project_daily_tokens), ("user", user_id, settings.assistant_user_daily_tokens)):
        db.execute(insert(AssistantDailyUsage).values(scope=scope, scope_id=scope_id, day=day, used_tokens=0, reserved_tokens=0).on_conflict_do_nothing())
        usage = db.scalar(select(AssistantDailyUsage).where(AssistantDailyUsage.scope == scope, AssistantDailyUsage.scope_id == scope_id, AssistantDailyUsage.day == day).with_for_update().execution_options(populate_existing=True))
        if usage.used_tokens + usage.reserved_tokens + amount > limit:
            retry = max(1, int((datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc) - instant).total_seconds()))
            raise HTTPException(429, {"code": "daily_token_budget_exceeded", "scope": scope}, headers={"Retry-After": str(retry)})
        usage.reserved_tokens += amount
    message.quota_day = day
    message.quota_project_id = project_id
    message.reserved_tokens = amount


def settle(db, message, user_id, *, uncertain=False):
    amount = message.reserved_tokens or 0
    if not amount or message.quota_day is None:
        return
    tokens = message.usage.get("total_tokens", 0)
    if uncertain:
        tokens = max(tokens, amount)
        message.usage = {**message.usage, "billing_uncertain": True, "quota_charged_tokens": tokens}
    for scope, scope_id in (("project", message.quota_project_id), ("user", user_id)):
        usage = db.scalar(select(AssistantDailyUsage).where(AssistantDailyUsage.scope == scope, AssistantDailyUsage.scope_id == scope_id, AssistantDailyUsage.day == message.quota_day).with_for_update().execution_options(populate_existing=True))
        if usage is None or usage.reserved_tokens < amount:
            raise RuntimeError("Assistant token reservation is inconsistent")
        usage.reserved_tokens -= amount
        usage.used_tokens += tokens
    message.reserved_tokens = 0
