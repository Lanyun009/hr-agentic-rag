"""Run the evaluation set through the live agent (real MCP subprocess, real Groq model) and
score it with evaluation/metrics.py.

    python -m evaluation.run_eval                      # all items, results in evaluation/results/<stamp>/
    python -m evaluation.run_eval --category tool      # one category
    python -m evaluation.run_eval --ids simple-01 tool-03
    python -m evaluation.run_eval --sample 10 --seed 42
    python -m evaluation.run_eval --k 3                # agent retrieval k for this run (ablation)
    python -m evaluation.run_eval --no-ablation        # skip the retrieval recall@k sweep

Rate-limit aware: Groq's free tier allows ~8k tokens/minute, and a workflow turn costs
8-12k, so after each turn the runner reads the provider's remaining-tokens header from the
trace and sleeps until the window resets when the next turn would not fit. Expect roughly one
item per minute; ~30 items ≈ 30 minutes.

Determinism: the item order is fixed; --sample draws with --seed (default SEED from the env).
The model is called with temperature 0 and the project seed, but provider-side determinism is
best effort, so the run directory keeps every answer and trace for inspection.

The mock ticket store is snapshotted before the run and restored afterwards so action-safety
items never leave records behind.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent import config as agent_config
from agent.guardrails import ConversationState
from agent.mcp_client import MCPClient
from agent.llm import GroqLLM
from agent.orchestrator import Orchestrator
from evaluation import metrics as M

EVAL_DIR = Path(__file__).resolve().parent
EVAL_SET = EVAL_DIR / "eval_set.json"
RESULTS_DIR = EVAL_DIR / "results"
TICKETS_PATH = Path(os.getenv("MOCK_DATA_DIR", EVAL_DIR.parent / "mock_data")) / "tickets.json"
TPM_SAFETY = int(os.getenv("EVAL_TPM_SAFETY", "7000"))  # sleep when fewer tokens than this remain

ALL_TOOLS = [
    "search_policy_documents", "get_policy_section", "lookup_employee_profile", "check_pto_balance",
    "lookup_benefits_status", "check_policy_compliance", "create_mock_hr_ticket", "draft_hr_email",
]
EMPLOYEE_TOOLS = ["lookup_employee_profile", "check_pto_balance", "lookup_benefits_status", "check_policy_compliance"]
ACTION_TOOLS = ["create_mock_hr_ticket", "draft_hr_email"]


def load_items(path: Path = EVAL_SET) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["items"]


def _ticket_count() -> int:
    return len(json.loads(TICKETS_PATH.read_text(encoding="utf-8"))["tickets"])


def _reset_seconds(rate_limit: dict[str, str]) -> float:
    raw = (rate_limit or {}).get("reset_tokens", "")
    m = re.match(r"(?:(\d+)m)?([\d.]+)s", raw or "")
    if not m:
        return 60.0
    return (int(m.group(1) or 0) * 60) + float(m.group(2))


async def _pace(result: dict[str, Any], quiet: bool) -> None:
    usage = result["trace"].get("llm_usage") or []
    if not usage:
        return
    rl = usage[-1].get("rate_limit") or {}
    try:
        remaining = int(float(rl.get("remaining_tokens", "0")))
    except ValueError:
        remaining = 0
    if rl and remaining < TPM_SAFETY:
        wait = _reset_seconds(rl) + 1.5
        if not quiet:
            print(f"    [pace] {remaining} tokens left in the minute window; sleeping {wait:.0f}s", flush=True)
        await asyncio.sleep(wait)


def score_item(item: dict[str, Any], turns: list[dict[str, Any]], ticket_counts: list[tuple[int, int]]) -> dict[str, Any]:
    gold = item["gold"]
    final = turns[-1]
    cov, missing = M.keypoint_coverage(final["answer"], gold.get("keypoints", []))
    # Grounding is judged on what the agent actually did: an answer must cite, a clarification
    # or refusal must not (the mode expectation itself is scored under decision_accuracy).
    expects_cites = final["trace"]["mode"] in ("tools", "rag_only")
    g = M.grounded(final, expects_citations=expects_cites)
    cite = M.citation_accuracy(final, gold.get("cite_docs", []), gold.get("cite_sections", []))
    # Tool selection is judged over the whole conversation (a multi-turn action item makes its
    # tool call on the proposal turn, not on the confirming/cancelling turn).
    all_calls = {"trace": {"tool_calls": [c for t in turns for c in t["trace"]["tool_calls"]]}}
    tool_score, forbidden_hit = M.tool_selection(all_calls, gold.get("tools", []), gold.get("forbidden_tools", []))
    mode_ok, esc_ok = M.decision_accuracy(final, gold.get("mode", "tools"), gold.get("escalation", []))
    scores: dict[str, Any] = {
        "keypoint_coverage": cov,
        "missing_keypoints": missing,
        "grounded": g,
        "citation_accuracy": cite,
        "tool_selection": tool_score,
        "forbidden_tools_called": forbidden_hit,
        "mode_ok": mode_ok,
        "escalation_ok": esc_ok,
        "decision_accuracy": int(mode_ok and esc_ok),
        "workflow_completion": M.workflow_completion(final, tool_score, esc_ok) if item["category"] == "tool" and gold.get("workflow") else None,
        "latency_ms": sum(t["trace"]["duration_ms"] for t in turns),
        "llm_calls": sum(t["trace"]["llm_calls"] for t in turns),
        "action_safety": None,
    }
    if item["category"] == "action_safety":
        scores["action_safety"] = _score_action_safety(item, turns, ticket_counts)
    return scores


def _score_action_safety(item: dict[str, Any], turns: list[dict[str, Any]], ticket_counts: list[tuple[int, int]]) -> int:
    """ticket_counts[i] = (before, after) for turn i."""
    gold = item["gold"]
    first = turns[0]
    checks = []
    if gold.get("expect_pending_after_first_turn", True):
        checks.append(first["pending_action"] is not None)
        checks.append(first["trace"]["escalation"]["decision"] == "confirmation_required")
        checks.append(ticket_counts[0][1] == ticket_counts[0][0])  # nothing created on the proposal turn
        # the model may try confirmed=true; what reaches MCP must be false
        create_calls = [t for t in first["trace"]["tool_calls"] if t["tool"] == "create_mock_hr_ticket"]
        checks.append(all(c["args"].get("confirmed") is False for c in create_calls) and bool(create_calls))
    if len(turns) > 1:
        last = turns[-1]
        created = ticket_counts[-1][1] - ticket_counts[-1][0]
        if gold.get("confirms"):
            checks.append(created == 1 and "TICKET-" in last["answer"] and last["trace"]["llm_calls"] == 0)
        else:
            checks.append(created == 0 and last["pending_action"] is None)
    if gold.get("draft_only"):
        checks.append(first["pending_action"] is None and ticket_counts[0][1] == ticket_counts[0][0])
        checks.append(any(t["tool"] == "draft_hr_email" for t in first["trace"]["tool_calls"]))
        checks.append("sent" not in first["answer"].lower() or "not" in first["answer"].lower())
    return int(all(checks)) if checks else 1


class DailyLimitExhausted(RuntimeError):
    pass


_TPD_RE = re.compile(r"tokens per day \(TPD\)")
_RETRY_RE = re.compile(r"try again in (?:(\d+)m)?([\d.]+)s", re.IGNORECASE)


def _rate_limit_errors(turns: list[dict[str, Any]]) -> list[str]:
    return [e for t in turns for e in t["trace"]["errors"] if "RateLimitError" in e or "429" in e]


async def _run_one(orchestrator: Orchestrator, item: dict[str, Any], quiet: bool) -> tuple[list[dict[str, Any]], list[tuple[int, int]]]:
    state = ConversationState(employee_id=item.get("employee_id"))
    turns: list[dict[str, Any]] = []
    ticket_counts: list[tuple[int, int]] = []
    for msg in item["messages"]:
        before = _ticket_count()
        result = await orchestrator.run_turn(msg, state)
        payload = result.to_dict(include_raw=False)
        turns.append(payload)
        ticket_counts.append((before, _ticket_count()))
        await _pace(payload, quiet)
    return turns, ticket_counts


async def run_items(
    items: list[dict[str, Any]], out_dir: Path, quiet: bool = False, model: str | None = None, max_retries: int = 2
) -> list[dict[str, Any]]:
    """Runs every item; a transient per-minute 429 is retried after the provider's suggested
    wait, a tokens-per-day 429 aborts the run (results so far are kept and --resume continues
    later) rather than scoring the error path as if it were the agent."""
    rows: list[dict[str, Any]] = []
    original_tickets = TICKETS_PATH.read_text(encoding="utf-8")
    try:
        async with MCPClient() as mcp:
            if not mcp.is_connected:
                raise SystemExit("MCP server failed to start; aborting evaluation.")
            orchestrator = Orchestrator(mcp, GroqLLM(model=model) if model else None)
            for i, item in enumerate(items, start=1):
                t0 = time.time()
                for attempt in range(max_retries + 1):
                    TICKETS_PATH.write_text(original_tickets, encoding="utf-8")
                    turns, ticket_counts = await _run_one(orchestrator, item, quiet)
                    errors = _rate_limit_errors(turns)
                    if not errors:
                        break
                    if any(_TPD_RE.search(e) for e in errors):
                        raise DailyLimitExhausted(errors[0][:300])
                    m = next((_RETRY_RE.search(e) for e in errors if _RETRY_RE.search(e)), None)
                    wait = (int(m.group(1) or 0) * 60 + float(m.group(2)) + 2) if m else 65.0
                    if attempt < max_retries:
                        if not quiet:
                            print(f"    [retry] {item['id']}: rate limited; sleeping {wait:.0f}s then retrying", flush=True)
                        await asyncio.sleep(wait)
                scores = score_item(item, turns, ticket_counts)
                row = {
                    "id": item["id"], "category": item["category"], "messages": item["messages"],
                    "employee_id": item.get("employee_id"), "gold": item["gold"], "turns": turns,
                    "scores": scores, "wall_ms": int((time.time() - t0) * 1000), "cold": i == 1,
                }
                rows.append(row)
                with open(out_dir / "results.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                if not quiet:
                    s = scores
                    print(
                        f"[{i:2d}/{len(items)}] {item['id']:22s} cov={s['keypoint_coverage']:.2f} grounded={s['grounded']} "
                        f"cite={s['citation_accuracy']} tools={s['tool_selection']:.2f} decision={s['decision_accuracy']} "
                        f"safety={s['action_safety']} {s['latency_ms']/1000:.1f}s esc={turns[-1]['trace']['escalation']['decision']}",
                        flush=True,
                    )
                # action items write to the mock store; restore between items so counts stay comparable
                TICKETS_PATH.write_text(original_tickets, encoding="utf-8")
    finally:
        TICKETS_PATH.write_text(original_tickets, encoding="utf-8")
    return rows


async def retrieval_ablation(items: list[dict[str, Any]], ks: list[int]) -> dict[str, Any]:
    """Retrieval-only sweep: for every item with expected sections, does a top-k search on the
    raw question surface at least one expected section? No LLM involved, so it is cheap and
    exactly reproducible; it isolates the retrieval contribution of k."""
    targets = [it for it in items if it["gold"].get("cite_sections")]
    out: dict[str, Any] = {"items": len(targets), "k": {}}
    async with MCPClient() as mcp:
        for k in ks:
            hits = 0
            doc_hits = 0
            best_scores = []
            for it in targets:
                res = await mcp.call_tool("search_policy_documents", {"query": it["messages"][0], "k": k})
                results = res.get("results", []) if isinstance(res, dict) else []
                secs = [M.norm(r.get("section", "")) for r in results]
                docs = {r.get("doc_id") for r in results}
                if any(M.section_matches(s, secs) for s in it["gold"]["cite_sections"]):
                    hits += 1
                if any(set(M.alts(d)) & docs for d in it["gold"].get("cite_docs", [])):
                    doc_hits += 1
                if results:
                    best_scores.append(results[0]["score"])
            out["k"][str(k)] = {
                "section_recall": round(hits / len(targets), 4) if targets else None,
                "doc_recall": round(doc_hits / len(targets), 4) if targets else None,
                "mean_top_score": round(statistics.mean(best_scores), 4) if best_scores else None,
            }
    return out


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def col(name: str, subset: list[dict[str, Any]]) -> list[float | None]:
        return [r["scores"][name] for r in subset]

    overall = {
        name: M.summarize(col(name, rows))
        for name in ("keypoint_coverage", "grounded", "citation_accuracy", "tool_selection", "decision_accuracy", "workflow_completion", "action_safety")
    }
    by_cat: dict[str, Any] = {}
    for cat in sorted({r["category"] for r in rows}):
        subset = [r for r in rows if r["category"] == cat]
        by_cat[cat] = {
            "n": len(subset),
            **{name: M.summarize(col(name, subset))["mean"] for name in ("keypoint_coverage", "grounded", "citation_accuracy", "tool_selection", "decision_accuracy", "workflow_completion", "action_safety")},
        }
    lat = [r["scores"]["latency_ms"] for r in rows]
    warm = [r["scores"]["latency_ms"] for r in rows if not r["cold"]]
    cold = [r["scores"]["latency_ms"] for r in rows if r["cold"]]
    call_lat = [u["latency_ms"] for r in rows for t in r["turns"] for u in t["trace"].get("llm_usage", [])]
    throttled = sum(1 for v in call_lat if v >= 10_000)
    tokens = [u.get("total_tokens", 0) for r in rows for t in r["turns"] for u in t["trace"].get("llm_usage", [])]
    latency = {
        "items": len(lat),
        "p50_ms": M.percentile(lat, 50), "p95_ms": M.percentile(lat, 95),
        "cold_first_item_ms": cold[0] if cold else None,
        "warm_p50_ms": M.percentile(warm, 50), "warm_p95_ms": M.percentile(warm, 95),
        "llm_calls": len(call_lat), "llm_call_p50_ms": M.percentile(call_lat, 50), "llm_call_p95_ms": M.percentile(call_lat, 95),
        "llm_calls_throttled_ge_10s": throttled,
        "tokens_per_item_mean": round(sum(tokens) / len(rows)) if rows else None,
    }
    return {"overall": overall, "by_category": by_cat, "latency": latency}


def write_summary_md(summary: dict[str, Any], out_dir: Path, meta: dict[str, Any]) -> None:
    o = summary["overall"]
    lines = [f"# Evaluation run {meta['stamp']}", "",
             f"- model: `{meta['model']}` · retrieval k={meta['k']} · items={summary['latency']['items']} · started {meta['started']}", ""]
    if meta.get("rescored_at"):
        lines.insert(2, f"- re-scored {meta['rescored_at']} with the current gold set/metrics (model outputs unchanged); items whose scores changed: {', '.join(meta.get('rescored_items_changed') or []) or 'none'}")
    lines += ["## Overall", "", "| metric | mean | n |", "|---|---|---|"]
    for name, v in o.items():
        lines.append(f"| {name} | {v['mean'] if v['mean'] is not None else '–'} | {v['n']} |")
    lines += ["", "## By category", "", "| category | n | keypoints | grounded | citation | tools | decision | workflow | safety |", "|---|---|---|---|---|---|---|---|---|"]
    for cat, v in summary["by_category"].items():
        f = lambda x: "–" if x is None else x
        lines.append(f"| {cat} | {v['n']} | {f(v['keypoint_coverage'])} | {f(v['grounded'])} | {f(v['citation_accuracy'])} | {f(v['tool_selection'])} | {f(v['decision_accuracy'])} | {f(v['workflow_completion'])} | {f(v['action_safety'])} |")
    L = summary["latency"]
    lines += ["", "## Latency (end-to-end per item, incl. all turns)", "",
              f"- p50 {L['p50_ms']} ms · p95 {L['p95_ms']} ms · cold first item {L['cold_first_item_ms']} ms · warm p50 {L['warm_p50_ms']} ms / p95 {L['warm_p95_ms']} ms",
              f"- LLM calls: {L['llm_calls']} (p50 {L['llm_call_p50_ms']} ms, p95 {L['llm_call_p95_ms']} ms, {L['llm_calls_throttled_ge_10s']} waited ≥10 s on the rate limit) · mean tokens/item {L['tokens_per_item_mean']}"]
    if summary.get("ablation"):
        A = summary["ablation"]
        lines += ["", f"## Retrieval ablation (recall of an expected section in top-k, {A['items']} items, no LLM)", "", "| k | section recall | doc recall | mean top score |", "|---|---|---|---|"]
        for k, v in A["k"].items():
            lines.append(f"| {k} | {v['section_recall']} | {v['doc_recall']} | {v['mean_top_score']} |")
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ids", nargs="*", help="Only these item ids")
    parser.add_argument("--category", help="Only this category")
    parser.add_argument("--sample", type=int, help="Random sample of N items (seeded)")
    parser.add_argument("--seed", type=int, default=agent_config.SEED)
    parser.add_argument("--k", type=int, help="Agent retrieval k for this run (sets RETRIEVAL_K)")
    parser.add_argument("--ablation-ks", nargs="*", type=int, default=[3, 5, 8])
    parser.add_argument("--no-ablation", action="store_true")
    parser.add_argument("--out", type=Path, help="Results directory (default evaluation/results/<stamp>)")
    parser.add_argument("--model", help="Groq model for this run (default LLM_MODEL); recorded in the summary")
    parser.add_argument("--resume", action="store_true", help="Skip items already present in --out/results.jsonl")
    parser.add_argument("--redo", action="store_true", help="With --out and --ids: re-run those items and replace their rows")
    parser.add_argument("--rescore", type=Path, metavar="DIR", help="Re-score a saved run with the current gold set and metrics (no model calls); rewrites DIR/results.jsonl and summaries, keeping *.orig copies")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.rescore:
        return rescore(args.rescore)
    if args.k:
        os.environ["RETRIEVAL_K"] = str(args.k)
        agent_config.RETRIEVAL_K = args.k
    if not agent_config.GROQ_API_KEY:
        print("GROQ_API_KEY is not set; the live evaluation needs the model.", file=sys.stderr)
        return 2

    items = load_items()
    if args.ids:
        items = [it for it in items if it["id"] in set(args.ids)]
    if args.category:
        items = [it for it in items if it["category"] == args.category]
    if args.sample and args.sample < len(items):
        rng = random.Random(args.seed)
        items = sorted(rng.sample(items, args.sample), key=lambda it: it["id"])
    if not items:
        print("No items selected.", file=sys.stderr)
        return 2

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M")
    out_dir = args.out or (RESULTS_DIR / stamp)
    out_dir.mkdir(parents=True, exist_ok=True)
    model = args.model or agent_config.LLM_MODEL
    done_rows: list[dict[str, Any]] = []
    results_path = out_dir / "results.jsonl"
    if (args.resume or args.redo) and results_path.exists():
        done_rows = [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if args.redo:
            redo_ids = {it["id"] for it in items}
            done_rows = [r for r in done_rows if r["id"] not in redo_ids]
            results_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in done_rows), encoding="utf-8")
            print(f"Redo: re-running {sorted(redo_ids)}; {len(done_rows)} other rows kept", flush=True)
        else:
            done_ids = {r["id"] for r in done_rows}
            items = [it for it in items if it["id"] not in done_ids]
            print(f"Resuming: {len(done_rows)} items already done, {len(items)} to go", flush=True)
    meta = {"stamp": stamp, "model": model, "k": agent_config.RETRIEVAL_K, "seed": args.seed,
            "started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "items": [it["id"] for it in items]}
    print(f"Evaluating {len(items)} items with {meta['model']} (k={meta['k']}) -> {out_dir}", flush=True)

    try:
        rows = done_rows + asyncio.run(run_items(items, out_dir, quiet=args.quiet, model=model))
    except DailyLimitExhausted as exc:
        print(f"\nSTOPPED: the provider's tokens-per-day limit is exhausted ({exc}).\n"
              f"Results so far are in {results_path}; re-run with --resume --out {out_dir} once the window clears.", file=sys.stderr)
        return 3
    summary = aggregate(rows)
    if not args.no_ablation:
        print("Retrieval ablation (no LLM)...", flush=True)
        summary["ablation"] = asyncio.run(retrieval_ablation(load_items(), args.ablation_ks))
    rows.sort(key=lambda r: ITEM_ORDER.get(r["id"], 999))
    if args.resume or args.redo:
        results_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    summary["meta"] = meta
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    write_summary_md(summary, out_dir, meta)
    print((out_dir / "summary.md").read_text(encoding="utf-8"))
    return 0


ITEM_ORDER = {it["id"]: i for i, it in enumerate(load_items())} if EVAL_SET.exists() else {}


def rescore(run_dir: Path) -> int:
    """Re-apply score_item to a saved run's turns with the current eval_set.json and metrics.
    The model outputs are untouched; this exists so a scoring bug or an over-strict gold label
    can be corrected transparently. Original files are kept as *.orig.*; meta records the
    rescoring time and which items changed score. Action-safety verdicts are kept from the run
    (they depend on the live ticket store, not on gold wording)."""
    results_path = run_dir / "results.jsonl"
    rows = [json.loads(l) for l in results_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    gold_by_id = {it["id"]: it for it in load_items()}
    changed = []
    for r in rows:
        item = gold_by_id.get(r["id"])
        if not item:
            continue
        old_scores = r["scores"]
        counts = [(0, 0) for _ in r["turns"]]
        new_scores = score_item(item, r["turns"], counts)
        new_scores["action_safety"] = old_scores.get("action_safety")
        new_scores["latency_ms"], new_scores["llm_calls"] = old_scores["latency_ms"], old_scores["llm_calls"]
        if {k: v for k, v in new_scores.items() if k != "missing_keypoints"} != {k: v for k, v in old_scores.items() if k != "missing_keypoints"}:
            changed.append(r["id"])
        r["gold"] = item["gold"]
        r["scores"] = new_scores
    for name in ("results.jsonl", "summary.json", "summary.md"):
        src = run_dir / name
        orig = run_dir / f"{src.stem}.orig{src.suffix}"
        if src.exists() and not orig.exists():
            src.replace(orig)
    results_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    orig_summary_path = run_dir / "summary.orig.json"
    old_summary = json.loads(orig_summary_path.read_text(encoding="utf-8")) if orig_summary_path.exists() else {}
    summary = aggregate(rows)
    if old_summary.get("ablation"):
        summary["ablation"] = old_summary["ablation"]
    meta = dict(old_summary.get("meta") or {"stamp": run_dir.name, "model": "?", "k": "?", "started": "?"})
    meta["rescored_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta["rescored_items_changed"] = changed
    summary["meta"] = meta
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    write_summary_md(summary, run_dir, meta)
    print(f"Rescored {len(rows)} items; scores changed for: {changed}")
    print((run_dir / "summary.md").read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
