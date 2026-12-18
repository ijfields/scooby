import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import router as v1_router
from app.core.config import settings
from app.services.ai.model_check import ModelCheckResult, check_claude_models, log_model_check

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """On boot, verify the Claude models we depend on still exist.

    Retired model IDs 404 at runtime with no warning (see app/core/models.py).
    In dev/staging we fail fast so it's caught before promoting; in production we
    log loudly and keep serving (a transient Anthropic outage shouldn't block a
    deploy). The result is cached on app.state for /health.
    """
    result = check_claude_models()
    log_model_check(result, context="startup")
    app.state.model_check = result

    if result["missing"] and settings.ENV != "production":
        raise RuntimeError(
            f"Required Claude model(s) unavailable in {settings.ENV}: "
            f"{result['missing']}. Update app/core/models.py."
        )
    yield


app = FastAPI(
    title="Scooby API",
    description="Canva for stories — turn text into vertical drama videos",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(v1_router)


@app.get("/")
async def root() -> dict[str, str]:
    return {"service": "Scooby API", "status": "running", "docs": "/docs"}


@app.get("/health")
async def health() -> dict:
    """Liveness + cached model-check status (from startup — no network call)."""
    model_check = getattr(app.state, "model_check", None)
    status = "ok"
    if model_check and model_check["missing"]:
        status = "degraded"  # required model missing; pipeline will 404
    return {"status": status, "models": model_check}


@app.get("/health/models")
async def health_models() -> ModelCheckResult:
    """Re-run the model check live (used by the scheduled monitor / on demand)."""
    return check_claude_models()
