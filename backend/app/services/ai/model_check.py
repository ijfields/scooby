"""Verify the Claude models the app depends on are still available.

Catches model retirements before they silently 404 at runtime. Kept free of
DB/Celery imports so it can run at API startup, in a Celery beat task, and from
the admin endpoint alike.
"""

from __future__ import annotations

import logging
from typing import TypedDict

from app.core.config import settings
from app.core.models import KNOWN_CLAUDE_MODELS, REQUIRED_CLAUDE_MODELS

logger = logging.getLogger(__name__)


def _is_known(model_id: str) -> bool:
    """True if the id is a catalogued alias or a dated variant of one
    (e.g. ``claude-haiku-4-5-20251001`` matches ``claude-haiku-4-5``), so only
    genuinely new families (``claude-sonnet-5``) surface as new."""
    return any(
        model_id == known or model_id.startswith(known + "-") for known in KNOWN_CLAUDE_MODELS
    )


class ModelCheckResult(TypedDict):
    ok: bool | None  # all required models present; None if check couldn't run
    required: list[str]
    missing: list[str]  # required models NOT available — the danger
    new_models: list[str]  # available but not yet catalogued — test candidates
    available_count: int
    error: str | None


def check_claude_models() -> ModelCheckResult:
    """Query the Anthropic Models API and compare against what we depend on.

    Never raises — a failure to run the check (network, missing key) is reported
    via the ``error`` field with ``ok=None`` so callers decide what to do.
    """
    result: ModelCheckResult = {
        "ok": None,
        "required": sorted(REQUIRED_CLAUDE_MODELS),
        "missing": [],
        "new_models": [],
        "available_count": 0,
        "error": None,
    }

    if not settings.ANTHROPIC_API_KEY:
        result["error"] = "ANTHROPIC_API_KEY not configured"
        return result

    try:
        import anthropic

        client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        available = {m.id for m in client.models.list()}
    except Exception as e:  # noqa: BLE001 — the check must never crash its caller
        result["error"] = f"{type(e).__name__}: {str(e)[:160]}"
        return result

    result["available_count"] = len(available)
    result["missing"] = sorted(REQUIRED_CLAUDE_MODELS - available)
    result["new_models"] = sorted(m for m in available if not _is_known(m))
    result["ok"] = not result["missing"]
    return result


def log_model_check(result: ModelCheckResult, *, context: str) -> None:
    """Emit the result at the right log level for dashboards/alerting."""
    if result["error"]:
        logger.warning("[%s] Claude model check could not run: %s", context, result["error"])
    elif result["missing"]:
        logger.error(
            "[%s] REQUIRED Claude model(s) MISSING — the pipeline will 404: %s. "
            "Update app/core/models.py and redeploy.",
            context,
            result["missing"],
        )
    else:
        logger.info(
            "[%s] Claude model check OK (%d models available).",
            context,
            result["available_count"],
        )
    if result["new_models"]:
        logger.info(
            "[%s] New Claude model(s) available — evaluate before promoting: %s",
            context,
            result["new_models"],
        )
