"""SIGNAL API (FastAPI). Config is validated at startup: invalid config fails fast (M0)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from signal_api.routers import auth, ops, settings
from signal_core.config import get_config
from signal_core.db.session import dispose
from signal_core.logging import configure_logging, get_logger
from signal_core.settings import get_settings

log = get_logger("api")


async def _warm_embedder() -> None:
    """Load the local embedding model in the background so the first user request never pays for it."""
    from signal_core.embeddings import get_embedder

    try:
        await get_embedder().embed(["warm-up"])
    except Exception as e:  # a missing/slow model must never block or crash startup
        get_logger("api").warning("embedder_warmup_failed", error=str(e))


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    get_config()  # raises ConfigError with a readable message if anything is wrong
    warm = None
    if get_settings().embedding_provider == "fastembed":
        warm = asyncio.create_task(_warm_embedder())
    yield
    if warm is not None and not warm.done():
        warm.cancel()
    await dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="SIGNAL API", version="0.1.0", lifespan=lifespan)
    for r in (ops.router, auth.router, settings.router):
        app.include_router(r)
    from signal_api.routers import register_all

    register_all(app)
    _llm_errors(app)
    return app


def _llm_errors(app: FastAPI) -> None:
    """A Claude call that fails (after its one automatic retry) is a clear 503 the page can show, never a bare 500
    (ADR-041). The request's changes are rolled back as before; endpoints that must keep input commit it first."""
    from fastapi import Request
    from fastapi.responses import JSONResponse

    from signal_core.llm.provider import BudgetExceeded, LLMError, LLMUnavailable

    def reply(msg: str) -> JSONResponse:
        return JSONResponse({"detail": msg}, status_code=503)

    @app.exception_handler(BudgetExceeded)
    async def budget(_: Request, e: BudgetExceeded) -> JSONResponse:
        return reply(
            f"SIGNAL's daily Claude limit is reached, so this wasn't written ({e}). It resets tomorrow."
        )

    @app.exception_handler(LLMUnavailable)
    async def unavailable(_: Request, e: LLMUnavailable) -> JSONResponse:
        log.warning("llm_unavailable", error=str(e)[:300])
        return reply(
            "Claude isn't reachable right now (sign-in or usage limit). Nothing was lost; try again later."
        )

    @app.exception_handler(LLMError)
    async def failed(_: Request, e: LLMError) -> JSONResponse:
        log.warning("llm_failed", error=str(e)[:300])
        return reply(
            "Claude didn't answer in time, even after a retry. Nothing you typed was lost: press it again."
        )


app = create_app()
