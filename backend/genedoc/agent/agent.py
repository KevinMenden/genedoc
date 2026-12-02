"""The GeneDoc agent: Pydantic AI, served to the frontend over AG-UI.

The model is one setting (GENEDOC_MODEL): Claude directly from Anthropic, any model through OpenRouter, any
other Pydantic AI model string, or a scripted offline model.
"""

from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModelSettings
from pydantic_ai.settings import ModelSettings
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


def model_name(name: str | None = None) -> str:
    """GENEDOC_MODEL (or `name`, for evaluation runs over several models) as a Pydantic AI model string.
    A bare id (claude-opus-5-5) means Anthropic.

    Examples: claude-opus-5-5, anthropic:claude-sonnet-5-5, openrouter:anthropic/claude-opus-5.5,
    openrouter:google/gemini-3.8-flash, openrouter:openai/gpt-5.5, test.
    """
    m = (name or settings.model).strip()
    return m if ":" in m or m == "test" else f"anthropic:{m}"


def provider(name: str | None = None) -> str:
    """anthropic, openrouter, test, or another Pydantic AI provider prefix."""
    return model_name(name).split(":", 1)[0]


def model(name: str | None = None) -> Model | str:
    """The model is swappable by env var: a later clinical version will likely need an EU-hosted or local one.

    GENEDOC_MODEL=test uses a scripted offline model (genedoc/agent/fake_model.py) for UI work without an API key;
    test:<label> is the same model under another name (offline evaluation tests compare two of them).
    openrouter:... reads OPENROUTER_API_KEY, anthropic:... reads ANTHROPIC_API_KEY (both from the environment).
    """
    if provider(name) == "test":
        from .fake_model import fake_model

        return fake_model()
    return model_name(name)


def model_settings(name: str | None = None) -> ModelSettings:
    """Per-provider settings. Anthropic-only options (adaptive thinking, effort, cache points) are sent only to
    Anthropic; through OpenRouter they map to its unified reasoning and caching options."""
    p = provider(name)
    if p == "anthropic":
        return AnthropicModelSettings(
            max_tokens=settings.max_tokens or 32_000,
            anthropic_thinking={"type": "adaptive"},
            anthropic_thinking_display="summarized",  # stream readable reasoning summaries to the UI
            anthropic_effort=settings.effort,  # type: ignore[typeddict-item]
            # Cache the stable prefix (instructions, tool definitions, history) across the many tool-loop requests.
            anthropic_cache_instructions=True,
            anthropic_cache_tool_definitions=True,
            anthropic_cache_messages=True,
        )
    if p == "openrouter":
        from pydantic_ai.models.openrouter import OpenRouterModelSettings

        routed = model_name(name).split(":", 1)[1]
        # Output limits differ by model; Claude needs room for thinking plus long reports, others keep their default.
        max_tokens = settings.max_tokens or (32_000 if routed.startswith("anthropic/") else None)
        return OpenRouterModelSettings(
            **({"max_tokens": max_tokens} if max_tokens else {}),
            openrouter_reasoning={"effort": settings.effort},  # type: ignore[typeddict-item]
            openrouter_usage={"include": True},  # cost per response, summed by the CLI
            # Only route to endpoints that support every parameter we send (tool calling above all), and keep
            # providers that train on prompts out of it.
            openrouter_provider={"require_parameters": True, "data_collection": settings.openrouter_data_collection},  # type: ignore[typeddict-item]
            # Cache points for Anthropic and Gemini routes; ignored by other providers.
            openrouter_cache_instructions=True,
            openrouter_cache_tool_definitions=True,
            openrouter_cache_messages=True,
        )
    return ModelSettings(**({"max_tokens": settings.max_tokens} if settings.max_tokens else {}))


def usage_limits() -> UsageLimits:
    return UsageLimits(request_limit=settings.max_turns)
