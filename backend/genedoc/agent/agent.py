"""The GeneDoc agent: Pydantic AI, Claude as model, served to the frontend over AG-UI."""

from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModelSettings
from pydantic_ai.usage import UsageLimits

from ..config import settings
from .prompts import SYSTEM_PROMPT
from .tools import Deps, toolset

agent: Agent[Deps, str] = Agent(
    deps_type=Deps,
    instructions=SYSTEM_PROMPT,
    toolsets=[toolset],
    retries=3,  # tools raise ModelRetry with a correction hint; give the model a few tries
    name="genedoc",
    defer_model_check=True,  # model is chosen per run, see model()
)


def model() -> Model | str:
    """The model is swappable by env var: a later clinical version will likely need an EU-hosted or local one.

    GENEDOC_MODEL=test uses a scripted offline model (genedoc/agent/fake_model.py) for UI work without an API key.
    """
    if settings.model == "test":
        from .fake_model import fake_model

        return fake_model()
    return settings.model if ":" in settings.model else f"anthropic:{settings.model}"


def model_settings() -> AnthropicModelSettings:
    return AnthropicModelSettings(
        max_tokens=32_000,
        anthropic_thinking={"type": "adaptive"},
        anthropic_thinking_display="summarized",  # stream readable reasoning summaries to the UI
        anthropic_effort=settings.effort,  # type: ignore[typeddict-item]
        # Cache the stable prefix (instructions, tool definitions, history) across the many tool-loop requests.
        anthropic_cache_instructions=True,
        anthropic_cache_tool_definitions=True,
        anthropic_cache_messages=True,
    )


def usage_limits() -> UsageLimits:
    return UsageLimits(request_limit=settings.max_turns)
