"""Central registry of the Claude model IDs the app depends on.

Model IDs get retired on a schedule. A pinned dated ID like
``claude-sonnet-4-20250514`` retired 2026-06-15 and began 404ing in production
*with no code change* — breaking scene breakdown for ~3 weeks before anyone
noticed. Keeping every model ID here means one place to update and one place to
validate (see ``app.services.ai.model_check``).
"""

from __future__ import annotations

# ── Models the pipeline actually calls ───────────────────────────────
SCENE_BREAKDOWN_MODEL = "claude-sonnet-4-6"
SERIES_PLANNER_MODEL = "claude-sonnet-4-6"

# Everything the startup / scheduled check must confirm is still available.
REQUIRED_CLAUDE_MODELS: frozenset[str] = frozenset(
    {SCENE_BREAKDOWN_MODEL, SERIES_PLANNER_MODEL}
)

# Snapshot of the Claude catalog as of 2026-07-06. The scheduled check diffs the
# live model list against this to surface *new* releases worth evaluating before
# we promote them to prod. Update this set when you adopt (or acknowledge) a new
# model so it stops showing up as "new".
KNOWN_CLAUDE_MODELS: frozenset[str] = frozenset(
    {
        "claude-fable-5",
        "claude-opus-4-8",
        "claude-opus-4-7",
        "claude-opus-4-6",
        "claude-opus-4-5",
        "claude-opus-4-1",
        "claude-sonnet-4-6",
        "claude-sonnet-4-5",
        "claude-haiku-4-5",
    }
)
