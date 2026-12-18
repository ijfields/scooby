"""Periodic maintenance tasks (run via Celery beat)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.core.celery_app import celery_app

if TYPE_CHECKING:
    from app.services.ai.model_check import ModelCheckResult

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.maintenance.check_models")
def check_models_task() -> ModelCheckResult:
    """Daily guard against silent model retirement.

    A pinned model ID can 404 at any time with no deploy (see app/core/models.py)
    — a startup check only catches it on the next deploy, so this runs on a
    schedule. Logs missing required models at ERROR and newly-available models at
    INFO (so you know what's worth evaluating before promoting to prod)."""
    from app.services.ai.model_check import check_claude_models, log_model_check

    result = check_claude_models()
    log_model_check(result, context="scheduled")
    return result
