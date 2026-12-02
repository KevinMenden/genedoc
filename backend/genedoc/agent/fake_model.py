"""Scripted offline model for developing the UI without an API key (GENEDOC_MODEL=test).

Step 2 and 3 prompts get a scripted analysis (annotate, filter, save the top row) and report. Otherwise it
walks through a fixed phenotyping turn: read the case, search HPO, propose two terms and one excluded term, ask the doctor to
confirm them (human in the loop, if the frontend offers confirm_hpo_terms), answer.
"""

from __future__ import annotations

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel


def _last_prompt(messages: list[ModelMessage]) -> str:
    for m in reversed(messages):
        for p in getattr(m, "parts", []):
            if isinstance(p, UserPromptPart) and isinstance(p.content, str):
                return p.content
    return ""


def _turn_returns(messages: list[ModelMessage]) -> dict[str, object]:
    """Tool results since the last user prompt, by tool name."""
    out: dict[str, object] = {}
    for m in reversed(messages):
        parts = getattr(m, "parts", [])
        if any(isinstance(p, UserPromptPart) for p in parts):
            break
        for p in parts:
            if isinstance(p, ToolReturnPart) and p.tool_name not in out:
                out[p.tool_name] = p.content
    return out


def _analyse(done: dict[str, object]) -> ModelResponse:
    if "annotate_variants" not in done:
        return ModelResponse(parts=[ToolCallPart("annotate_variants", {})])
    if "filter_variants" not in done:
        return ModelResponse(parts=[ToolCallPart("filter_variants", {"max_af": 0.001, "min_impact": "HIGH"})])
    if "save_candidates" not in done:
        rows = (done["filter_variants"] or {}).get("variants", [])  # type: ignore[union-attr]
        if not rows:
            return ModelResponse(parts=[TextPart("**Testmodus:** keine Variante passiert die Filter.")])
        top = rows[0]
        return ModelResponse(parts=[ToolCallPart("save_candidates", {"candidates": [{
            "variant_id": top["variant_id"], "gene": top["gene"], "hgvsc": top.get("hgvsc"), "hgvsp": top.get("hgvsp"),
            "zygosity": top.get("zygosity"), "summary": "Testmodus: bester Treffer nach Phänotyp-Score.",
            "acmg_evidence": [
                {"code": "PVS1", "rationale": "Testmodus: Nonsense-Variante"},
                {"code": "PM2_Supporting", "rationale": "Testmodus: nicht in gnomAD"},
                {"code": "PP4", "rationale": "Testmodus: Phänotyp passt"},
            ]}]})])
    return ModelResponse(parts=[TextPart("**Testmodus:** Kandidat gespeichert.")])


def _report(done: dict[str, object]) -> ModelResponse:
    if "write_report" not in done:
        return ModelResponse(parts=[ToolCallPart("write_report", {"sections": [
            {"key": "befund", "content": "Testmodus: heterozygote Variante im bestplatzierten Kandidatengen."},
            {"key": "beurteilung", "content": "Testmodus: Befund passt zum klinischen Bild."},
        ]})])
    return ModelResponse(parts=[TextPart("**Testmodus:** Befund-Entwurf geschrieben.")])


def _script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    prompt = _last_prompt(messages)
    if prompt.startswith("Analysiere"):
        return _analyse(_turn_returns(messages))
    if prompt.startswith("Erstelle den Entwurf"):
        return _report(_turn_returns(messages))
    done = {p.tool_name for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)}
    if "get_case" not in done:
        return ModelResponse(parts=[ToolCallPart("get_case", {})])
    if "hpo_search" not in done:
        return ModelResponse(parts=[ToolCallPart("hpo_search", {"query": "Steatorrhoe", "limit": 3})])
    if "propose_hpo_terms" not in done:
        return ModelResponse(parts=[ToolCallPart("propose_hpo_terms", {"terms": [
            {"hpo_id": "HP:0002570", "evidence": "fettglänzend (Steatorrhoe)"},
            {"hpo_id": "HP:0001508", "evidence": "Gedeihstörung (Gewicht < 3. Perzentile)"},
            {"hpo_id": "HP:0001250", "evidence": "keine Krampfanfälle", "excluded": True},
        ]})])
    tools = {t.name for t in info.function_tools}
    if "confirm_hpo_terms" in tools and "confirm_hpo_terms" not in done:
        return ModelResponse(parts=[ToolCallPart("confirm_hpo_terms", {"terms": [
            {"hpo_id": "HP:0002570", "label": "Steatorrhea", "evidence": "fettglänzend (Steatorrhoe)"},
            {"hpo_id": "HP:0001508", "label": "Failure to thrive", "evidence": "Gedeihstörung"},
            {"hpo_id": "HP:0001250", "label": "Seizure", "evidence": "keine Krampfanfälle", "excluded": True},
        ]})])
    return ModelResponse(parts=[TextPart(
        "**Testmodus** (kein echtes Modell): Ich habe zwei HPO-Terme und einen verneinten Befund vorgeschlagen. "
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
