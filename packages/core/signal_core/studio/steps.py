"""Studio routine steps: propose_post (the twice-weekly publishing pipeline, GOALS step 3)."""

from __future__ import annotations

from typing import Any

from signal_core.routines.engine import StepContext, step
from signal_core.studio.pipeline import propose_post


@step("propose_post")
async def step_propose_post(ctx: StepContext) -> dict[str, Any]:
    return await propose_post(ctx.session, ctx.now, force=bool(ctx.params.get("force")))
