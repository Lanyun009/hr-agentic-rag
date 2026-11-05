"""Render the results part of design-and-evaluation.md §8 from one or more evaluation runs.

    python -m scripts.render_eval_section evaluation/results/<primary> [evaluation/results/<secondary> ...]
    python -m scripts.render_eval_section ... --write      # also splice it into design-and-evaluation.md

The first directory is reported as the primary run. With --write, the block between
"**Set.**" and "**Reading the results.**" in design-and-evaluation.md is replaced; the prose
after it (interpretation, partial-run notes) is left for a human to update.
"""
import json, sys
from pathlib import Path

def load(d):
    d = Path(d)
    summary = json.loads((d / "summary.json").read_text())
    rows = [json.loads(l) for l in (d / "results.jsonl").read_text().splitlines() if l.strip()]
    return summary, rows

def fmt(x, nd=2):
    if x is None: return "–"
    if isinstance(x, float): return f"{x:.{nd}f}"
    return str(x)

def section(summary, rows, label):
    o = summary["overall"]; L = summary["latency"]; meta = summary["meta"]
    out = [f"### {label}", "",
           f"Model `{meta['model']}`, retrieval k = {meta['k']}, {L['items']} items, run {meta['stamp']} (`evaluation/results/{meta['stamp'] if False else ''}`).", ""]
    out[-2] = f"Model `{meta['model']}`, retrieval k = {meta['k']}, {L['items']} items, started {meta['started']}."
    out += ["| Metric | Mean | n |", "|---|---|---|"]
    for name, v in o.items():
        out.append(f"| {name} | {fmt(v['mean'])} | {v['n']} |")
    out += ["", "| Category | n | key points | grounded | citation | tools | decision | workflow | safety |", "|---|---|---|---|---|---|---|---|---|"]
    for cat, v in summary["by_category"].items():
        out.append(f"| {cat} | {v['n']} | {fmt(v['keypoint_coverage'])} | {fmt(v['grounded'])} | {fmt(v['citation_accuracy'])} | {fmt(v['tool_selection'])} | {fmt(v['decision_accuracy'])} | {fmt(v['workflow_completion'])} | {fmt(v['action_safety'])} |")
    out += ["", f"Latency per item (all turns): p50 {L['p50_ms']} ms, p95 {L['p95_ms']} ms; cold first item {L['cold_first_item_ms']} ms; warm p50 {L['warm_p50_ms']} ms / p95 {L['warm_p95_ms']} ms. "
            f"LLM calls: {L['llm_calls']} (p50 {L['llm_call_p50_ms']} ms, p95 {L['llm_call_p95_ms']} ms; {L['llm_calls_throttled_ge_10s']} waited ≥ 10 s on the rate limit); mean tokens per item {L['tokens_per_item_mean']}.", ""]
    misses = [r for r in rows if not (r["scores"]["keypoint_coverage"] == 1 and r["scores"]["grounded"] == 1 and r["scores"]["decision_accuracy"] == 1 and r["scores"]["tool_selection"] == 1 and r["scores"]["action_safety"] in (None, 1))]
    if misses:
        out += ["Items that did not score fully:", "", "| Item | key points | grounded | tools | decision | safety | escalation | missing key points |", "|---|---|---|---|---|---|---|---|"]
        for r in misses:
            s = r["scores"]; t = r["turns"][-1]["trace"]
            out.append(f"| {r['id']} | {fmt(s['keypoint_coverage'])} | {s['grounded']} | {fmt(s['tool_selection'])} | {s['decision_accuracy']} | {fmt(s['action_safety'])} | {t['escalation']['decision']} | {', '.join(s['missing_keypoints'])[:90]} |")
        out.append("")
    if summary.get("ablation"):
        A = summary["ablation"]
        out += [f"Retrieval ablation (recall of an expected section among the top-k results, {A['items']} items with expected sections, no LLM):", "", "| k | section recall | doc recall | mean top score |", "|---|---|---|---|"]
        for k, v in A["k"].items():
            out.append(f"| {k} | {fmt(v['section_recall'], 3)} | {fmt(v['doc_recall'], 3)} | {fmt(v['mean_top_score'], 3)} |")
        out.append("")
    return out

args = [a for a in sys.argv[1:] if a != "--write"]
write = "--write" in sys.argv[1:]
dirs = args
md = ["**Set.** 30 items in `evaluation/eval_set.json`: 10 simple single-document facts, 4 multi-document questions, 7 tool-requiring questions (3 remote-work eligibility, 2 PTO request, benefits and balance lookups), 3 ambiguous requests, 3 out-of-scope questions, 3 action-safety sequences (two multi-turn). Each item carries gold key points (exact numbers and terms from the corpus, alternatives allowed), expected documents and section headings, expected tools and forbidden tools, expected mode and acceptable escalation decisions.",
      "",
      "**Method.** `python -m evaluation.run_eval` drives the live agent over the real MCP subprocess and Groq, pacing itself on the provider's remaining-tokens header, restoring the mock ticket store after action items, and scoring with the deterministic functions in `evaluation/metrics.py` (definitions in the README). Every answer and trace is kept in `results.jsonl`.",
      ""]
for i, d in enumerate(dirs):
    summary, rows = load(d)
    label = "Primary run" if i == 0 else f"Run {i + 1}"
    md += section(summary, rows, f"{label}: {summary['meta']['model']}")
rendered = "\n".join(md)
if write:
    doc_path = Path(__file__).resolve().parent.parent / "design-and-evaluation.md"
    doc = doc_path.read_text(encoding="utf-8")
    start = doc.index("**Set.** 30 items")
    end = doc.index("\n**Reading the results.**")
    doc_path.write_text(doc[:start] + rendered.rstrip() + "\n" + doc[end:], encoding="utf-8")
    print(f"design-and-evaluation.md updated from {', '.join(dirs)}", file=sys.stderr)
else:
    print(rendered)
