"""Headless runs without the UI, for development and evaluation.

  python -m genedoc.cli list
  python -m genedoc.cli run CASE_ID [--steps phenotype analyse report]
  python -m genedoc.cli score CASE_ID
  python -m genedoc.cli import-public demo/cases/NAME.case.json

The bundled demo and public cases are seeded on first use, as the server does at startup.

In headless runs the doctor is simulated: after the phenotype step, every term the agent proposed is confirmed.
Set GENEDOC_MODEL=test for a dry run of the plumbing without an API key.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from pydantic_ai import FunctionToolCallEvent, FunctionToolResultEvent, PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta
from pydantic_ai.messages import ModelMessage, ModelResponse

from . import cases, db
from .agent.agent import agent, model, model_settings, usage_limits
from .agent.prompts import STEP_PROMPTS
from .agent.tools import Deps
from .config import settings
from .scoring import score_case


def _confirm_proposed(case_id: str) -> int:
    n = 0
    for t in cases.list_hpo(case_id):
        if t["status"] == "proposed":
            cases.upsert_hpo(case_id, t["hpo_id"], t["label"], "confirmed", t["source"], t["evidence"], t["label_de"], bool(t["excluded"]))
            n += 1
    return n


async def run_case(case_id: str, steps: list[str], verbose: bool = True) -> dict:
    history: list[ModelMessage] = []
    deps = Deps(case_id=case_id)  # shared across steps so fetched PMIDs stay citable
    totals = {"model": settings.model, "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "requests": 0,
              "cost_usd": None, "seconds": 0.0}
    for step in steps:
        t0 = time.monotonic()
        run_id = cases.create_run(case_id, f"cli:{step}", STEP_PROMPTS[step], settings.model)
        if verbose:
            print(f"\n=== {step} ===", flush=True)
        result = None
        async with agent.run_stream_events(
            STEP_PROMPTS[step], deps=deps, message_history=history, model=model(),
            model_settings=model_settings(), usage_limits=usage_limits(),
        ) as stream:
            async for ev in stream:
                if not verbose:
                    pass
                elif isinstance(ev, FunctionToolCallEvent):
                    print(f"  → {ev.part.tool_name}({ev.part.args_as_json_str()[:160]})", flush=True)
                elif isinstance(ev, FunctionToolResultEvent):
                    content = getattr(ev.part, "content", "")
                    print(f"    ← {str(content)[:200]}", flush=True)
                elif isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                    print(ev.part.content, end="", flush=True)  # a text part's first chunk arrives here
                elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                    print(ev.delta.content_delta, end="", flush=True)
                if hasattr(ev, "result"):
                    result = ev.result
        if result is None:
            raise RuntimeError(f"step {step} produced no result")
        history = list(result.all_messages())
        u = result.usage
        for k in ("input_tokens", "output_tokens", "cache_read_tokens", "requests"):
            totals[k] += getattr(u, k) or 0
        totals["seconds"] += time.monotonic() - t0
        # OpenRouter reports the billed cost on each response; direct Anthropic runs do not.
        costs = [m.provider_details["cost"] for m in result.new_messages()
                 if isinstance(m, ModelResponse) and (m.provider_details or {}).get("cost") is not None]
        if costs:
            totals["cost_usd"] = round((totals["cost_usd"] or 0) + sum(costs), 4)
        cases.finish_run(run_id, json.loads(result.new_messages_json()), "done", None,
                         {k: getattr(u, k) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "requests")})
        if step == "phenotype":
            n = _confirm_proposed(case_id)
            if verbose:
                print(f"\n  [simulated doctor] confirmed {n} proposed HPO terms")
    return totals


def main() -> None:
    ap = argparse.ArgumentParser(prog="genedoc")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("case_id")
    r.add_argument("--steps", nargs="+", default=["phenotype", "analyse", "report"], choices=list(STEP_PROMPTS))
    r.add_argument("--quiet", action="store_true")
    s = sub.add_parser("score")
    s.add_argument("case_id")
    i = sub.add_parser("import-public")
    i.add_argument("case_json", type=Path, help="a backend/demo/cases/*.case.json file")
    args = ap.parse_args()

    db.init_db()
    from .main import seed_demo
    seed_demo()
    if args.cmd == "list":
        for c in cases.list_cases():
            truth = (cases.get_case(c["id"]) or {}).get("ground_truth") or {}
            flags = " ".join(f for f in (truth.get("difficulty"), "held-out" if truth.get("held_out") else None) if f)
            print(f"{c['id']}  {c['n_variants']:>4} var  {c['n_hpo']:>3} hpo  {c['source']:<52} {flags:<14} {c['title'][:50]}")
    elif args.cmd == "run":
        totals = asyncio.run(run_case(args.case_id, args.steps, verbose=not args.quiet))
        print("\n=== usage ===\n" + json.dumps(totals, indent=2))
        print("=== score ===\n" + json.dumps(score_case(args.case_id), indent=2, ensure_ascii=False))
    elif args.cmd == "score":
        print(json.dumps(score_case(args.case_id), indent=2, ensure_ascii=False))
    elif args.cmd == "import-public":
        from .main import seed_public_case
        c = seed_public_case(args.case_json)
        print(c["id"] if c else "already imported")


if __name__ == "__main__":
    main()
