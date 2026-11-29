"""Scripted offline model for developing the UI without an API key (GENEDOC_MODEL=test).

It walks through a fixed phenotyping turn: read the case, search HPO, propose two terms, ask the doctor to
confirm them (human in the loop, if the frontend offers confirm_hpo_terms), answer.
"""

from __future__ import annotations

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel


def _script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    done = {p.tool_name for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)}
    if "get_case" not in done:
        return ModelResponse(parts=[ToolCallPart("get_case", {})])
    if "hpo_search" not in done:
        return ModelResponse(parts=[ToolCallPart("hpo_search", {"query": "Steatorrhoe", "limit": 3})])
    if "propose_hpo_terms" not in done:
        return ModelResponse(parts=[ToolCallPart("propose_hpo_terms", {"terms": [
            {"hpo_id": "HP:0002570", "evidence": "fettglänzend (Steatorrhoe)"},
            {"hpo_id": "HP:0001508", "evidence": "Gedeihstörung (Gewicht < 3. Perzentile)"},
        ]})])
    tools = {t.name for t in info.function_tools}
    if "confirm_hpo_terms" in tools and "confirm_hpo_terms" not in done:
        return ModelResponse(parts=[ToolCallPart("confirm_hpo_terms", {"terms": [
            {"hpo_id": "HP:0002570", "label": "Steatorrhea", "evidence": "fettglänzend (Steatorrhoe)"},
            {"hpo_id": "HP:0001508", "label": "Failure to thrive", "evidence": "Gedeihstörung"},
        ]})])
    return ModelResponse(parts=[TextPart(
        "**Testmodus** (kein echtes Modell): Ich habe zwei HPO-Terme vorgeschlagen. "
        "Danke für die Bestätigung; die Terme stehen links im Phänotyp-Panel."
    )])


def fake_model() -> FunctionModel:
    return FunctionModel(_script, stream_function=_stream, model_name="genedoc-fake")


async def _stream(messages: list[ModelMessage], info: AgentInfo):
    import json

    from pydantic_ai.models.function import DeltaToolCall

    resp = _script(messages, info)
    for part in resp.parts:
        if isinstance(part, TextPart):
            for word in part.content.split(" "):
                yield word + " "
        elif isinstance(part, ToolCallPart):
            yield {0: DeltaToolCall(name=part.tool_name, json_args=json.dumps(part.args))}
