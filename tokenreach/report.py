"""Turn a Tally into the report: numbers as a dict (for --json), a short text summary, and full text (--full)."""

from .data import SHEET_FIELDS
from .logs import CONTEXT_ROWS, COST_PARTS, FAMILY_ORDER, RTK_KEY, TOOL_ROWS

DEFAULT_ASCII_CHARS_PER_TOKEN = 2.0
DEFAULT_TOKENS_PER_NON_ASCII_CHAR = 1.1
MIN_CALIBRATION_PAIRS = 30
FEW_CALLS = 200
UNCOUNTED = "Uncounted: system prompt, tool definitions, attachments, images, other"
PART_LABELS = {
    "ai_output": "model output",
    "shell_output": "shell output",
    "rtk_commands": "shell commands RTK lists",
    "file_reads": "Read tool results",
    "tool_results": "all tool results",
    "fixed_and_other": "system prompt, tool definitions, other",
    "input_side": "everything sent to the model",
}
# (label in the table, part, shown only with --full)
KINDS = (
    ("output shorteners", "ai_output", False),
    ("shell-output compressors", "shell_output", False),
    ("  RTK-covered commands only", "rtk_commands", True),
    ("file-read reducers", "file_reads", False),
    ("tool-result reducers", "tool_results", False),
    ("fixed-prompt reducers", "fixed_and_other", False),
    ("whole-prompt compressors", "input_side", True),
)
ROW_NOTES = {"fixed_and_other": "(remainder, not measured directly)",
             "input_side": "(the whole prompt, for comparison)"}
COST_LABELS = (
    ("Model output", ("output",)),
    ("Writing context into the cache", ("cache_write_5m", "cache_write_1h")),
    ("Reading cached context again", ("cache_read",)),
    ("New input not from the cache", ("input",)),
)


def pct(part, whole):
    return round(100 * part / whole, 2) if whole else 0.0


def about(value):
    """Rounded text for an estimated percentage."""
    if value is None:
        return "-"
    return f"about {value:.0f}%" if value >= 10 else f"about {value:.1f}%"


def _rate(value, pairs, low, high):
    """(value, how it was chosen) for one calibrated rate, or (None, reason) to fall back to the default."""
    if pairs < MIN_CALIBRATION_PAIRS:
        return None, f"default; only {pairs} usable call pairs in your logs, {MIN_CALIBRATION_PAIRS} needed"
    if not low <= value <= high:
        return None, "default; the value measured from your logs was outside the plausible range"
    return round(value, 2), f"measured from {pairs} call pairs in your logs"


def conversion_rates(calibration):
    growth, chars, pairs = calibration.ascii
    ascii_rate, ascii_how = _rate(chars / growth if growth else 0, pairs, 1.0, 8.0)
    ascii_rate = ascii_rate or DEFAULT_ASCII_CHARS_PER_TOKEN
    growth, ascii_chars, other_chars, pairs = calibration.mixed
    other = (growth - ascii_chars / ascii_rate) / other_chars if other_chars else 0
    other_rate, other_how = _rate(other, pairs, 0.2, 4.0)
    return {
        "ascii_chars_per_token": ascii_rate,
        "ascii_how": ascii_how,
        "tokens_per_non_ascii_char": other_rate or DEFAULT_TOKENS_PER_NON_ASCII_CHAR,
        "non_ascii_how": other_how,
    }


def tokens(counts, rates):
    return counts[0] / rates["ascii_chars_per_token"] + counts[1] * rates["tokens_per_non_ascii_char"]


def cost_summary(tally):
    totals = {k: sum(m["cost"][k] for m in tally.models.values()) for k in COST_PARTS}
    grand = sum(totals.values())
    by_model = {}
    for name, m in sorted(tally.models.items(), key=lambda kv: -sum(kv[1]["cost"].values())):
        own = sum(m["cost"].values())
        by_model[name] = {
            "api_calls": m["messages"],
            "percent_of_cost": pct(own, grand),
            "parts_percent": {k: pct(v, own) for k, v in m["cost"].items()},
            "ratios": tally.prices.ratios(name)[1],
        }
    notes = []
    if len({tuple(v["ratios"].values()) for v in by_model.values()}) > 1:
        notes.append("Price ratios differ by model (the cache-read multiplier varies), so each model is shown too.")
    if tally.assumed_5m_tokens:
        notes.append(f"{tally.assumed_5m_tokens:,} cache-write tokens had no 5m/1h split; counted at the 5m rate.")
    else:
        notes.append("Cache writes use the 5-minute / 1-hour split recorded in the logs.")
    if tally.unpriced_messages:
        notes.append(f"{tally.unpriced_messages:,} API calls from models with no price entry are left out of cost.")
    summary = {
        "weights_source": tally.prices.source,
        "weights_checked": tally.prices.checked,
        "parts_percent": {k: pct(v, grand) for k, v in totals.items()},
        "by_model": by_model,
        "notes": notes,
    }
    return summary, totals, grand


def context_summary(tally, rates):
    input_side = tally.input_side
    row_tokens = {k: tokens(tally.reads[k], rates) for k in CONTEXT_ROWS}
    rows = {k: {"reread_chars": sum(tally.reads[k]), "approx_tokens": round(t), "percent": pct(t, input_side)}
            for k, t in row_tokens.items()}
    residual = input_side - sum(row_tokens.values())
    notes = [
        "Each item is counted once per later API call that had it in context, until the conversation ended or was "
        "compacted (compaction boundaries in the logs reset the context).",
        "Other trimming (cleared old tool results or thinking) is not visible in the logs, so re-reads may be high.",
    ]
    clamped = residual < 0
    if clamped:
        notes.append(f"Counted items came to {pct(-residual, input_side)}% more than the prompt, so the "
                     "uncounted part is shown as 0. The character-to-token rate likely fits these logs poorly.")
        residual = 0
    if tally.messages < FEW_CALLS:
        notes.append(f"Only {tally.messages} API calls: too few records, so these estimates are unstable.")
    rows[UNCOUNTED] = {"reread_chars": None, "approx_tokens": round(residual), "percent": pct(residual, input_side)}
    row_tokens[RTK_KEY] = tokens(tally.reads[RTK_KEY], rates)  # a subset of the shell rows, not a row of its own
    non_ascii = sum(tally.reads[k][1] for k in CONTEXT_ROWS)
    context = {"input_side_tokens": input_side, "conversion": rates, "compactions_found": tally.compactions,
               "rows": rows, "notes": notes, "clamped": clamped, "few_records": tally.messages < FEW_CALLS,
               "non_ascii_share": pct(non_ascii, sum(sum(tally.reads[k]) for k in CONTEXT_ROWS))}
    return context, row_tokens, residual


def part_shares(tally, cost_totals, grand, row_tokens, residual):
    """For each part (keys match data.PARTS): share of relative cost, and share of the prompt where it applies.
    A prompt part's cost share assumes it is cached like the rest of the prompt."""
    input_side = tally.input_side
    prompt_cost = pct(grand - cost_totals["output"], grand)

    def from_prompt(part_tokens):
        share = pct(part_tokens, input_side)
        return {"cost_percent": round(share * prompt_cost / 100, 2), "prompt_percent": share}

    return {
        "ai_output": {"cost_percent": pct(cost_totals["output"], grand), "prompt_percent": None},
        "shell_output": from_prompt(sum(row_tokens[f"Shell: {f}"] for f in FAMILY_ORDER)),
        "rtk_commands": from_prompt(row_tokens[RTK_KEY]),
        "file_reads": from_prompt(row_tokens["Read"]),
        "tool_results": from_prompt(sum(row_tokens[r] for r in TOOL_ROWS)),
        "fixed_and_other": from_prompt(residual),
        "input_side": {"cost_percent": prompt_cost, "prompt_percent": 100.0 if input_side else 0.0},
        "none": None,
    }


def _rate_note(context):
    """Which character-to-token rate fell back to the default, or None when both were measured (or not needed)."""
    conv = context["conversion"]
    ascii_default = conv["ascii_how"].startswith("default")
    other_default = conv["non_ascii_how"].startswith("default") and context["non_ascii_share"] > 5
    if ascii_default and other_default:
        return "Too few suitable records to measure characters per token; default rates were used for all text."
    if ascii_default:
        return "Too few suitable records to measure characters per token; a default rate was used for ASCII text."
    if other_default:
        return "Characters per token: measured for ASCII text; default rate for non-ASCII text (too few records)."
    return None


def summary_notes(context):
    """Up to three notes for the short summary."""
    notes = ["Shares estimate the part each kind of tool reaches directly, not savings; side effects move results."]
    rate_note = _rate_note(context)
    if rate_note:
        notes.append(rate_note)
    if context["clamped"] or context["few_records"]:
        notes.append("Few records or a poor fit between characters and tokens: treat the prompt shares as rough.")
    else:
        notes.append("Cost shares of prompt parts assume they are cached like the rest of the prompt.")
    return notes[:3]


def summarize(tally, n_files, unlisted_files, days, tools):
    """days is None when a single log file was given."""
    cost, cost_totals, grand = cost_summary(tally)
    context, row_tokens, residual = context_summary(tally, conversion_rates(tally.calibration))
    shares = part_shares(tally, cost_totals, grand, row_tokens, residual)
    all_chars = sum(tally.tool_chars.values())
    shell = sum(tally.shell_chars.values())
    return {
        "window_days": days,
        "files": n_files,
        "unreadable_files": tally.unreadable_files + unlisted_files,
        "records_span": {"first": (tally.first or "")[:10], "last": (tally.last or "")[:10]},
        "unreadable_lines": sum(tally.unreadable.values()),
        "unreadable_by_reason": dict(tally.unreadable),
        "api_calls": tally.messages,
        "usage": dict(tally.usage),
        "relative_cost": cost,
        "tool_results": {
            "count": tally.tool_results,
            "total_chars": all_chars,
            "by_tool": {g: {"chars": c, "percent": pct(c, all_chars)} for g, c in tally.tool_chars.items()},
            "shell_by_family": {f: {"chars": c, "percent_of_shell": pct(c, shell)}
                                for f, c in tally.shell_chars.items()},
        },
        "context": context,
        "kinds": [{"kind": kind.strip(), "part": part, "label": PART_LABELS[part], "full_only": full_only,
                   "note": ROW_NOTES.get(part, ""), **shares[part]}
                  for kind, part, full_only in KINDS],
        "summary_notes": summary_notes(context),
        "known_tools": [
            {**{k: v for k, v in t.items() if k not in ("covers", "covers_source", *SHEET_FIELDS)},
             "your_share": shares[t["part"]], "part_label": PART_LABELS.get(t["part"], "no countable part")}
            for t in tools
        ],
    }


def render_read(s):
    span = s["records_span"]
    source = ("1 log file" if s["window_days"] is None
              else f"{s['files']:,} log files modified in the last {s['window_days']} days")
    return [f"Read: {source}; records {span['first'] or '-'} to {span['last'] or '-'}; {s['api_calls']:,} API calls.",
            f"Skipped: {s['unreadable_lines']:,} unreadable lines, {s['unreadable_files']:,} unreadable files."]


def render_kinds(s, full=False):
    lines = ["What each kind of tool reaches (estimates)",
             "  A tool result stays in the conversation and is sent again on every later call. Shares count those "
             "repeats.",
             "  Share of cost: the column to compare tools by.",
             "  Share of prompt: share of everything sent to the model on each call (new input plus cache)."]
    if full:
        lines.append("  RTK (a shell-output compressor): its row counts only the shell commands RTK lists as covered.")
    lines.append(f"  {'Kind of tool':<28} {'Part it reaches':<40} {'Share of cost':<15} Share of prompt")
    for (label, *_), k in zip(KINDS, s["kinds"], strict=True):
        if k["full_only"] and not full:
            continue
        lines.append(f"  {label:<28} {k['label']:<40} {about(k['cost_percent']):<15} {about(k['prompt_percent'])}")
        if k["note"]:
            lines.append(f"  {'':<28} {k['note']}")
    return lines


def render_summary(s):
    parts = s["relative_cost"]["parts_percent"]
    lines = ["tokenreach: the part of your Claude Code usage each kind of token-saving tool reaches", ""]
    lines += render_read(s)
    lines += ["", "Where the cost goes (token counts weighted by official price ratios; no dollar amounts)",
              "  Claude Code keeps the conversation so far in a cache; writing it there and reading it back are "
              "both billed."]
    lines += [f"  {label:<34} {about(sum(parts[k] for k in keys))}" for label, keys in COST_LABELS]
    lines += [""] + render_kinds(s) + ["", "Notes"] + [f"  - {n}" for n in s["summary_notes"]]
    return lines + ["", "Known tools (claims and third-party measurements) and all details: add --full"]


def render_totals(s):
    lines = ["== Totals (exact, from the logs) =="] + [f"  {line}" for line in render_read(s)]
    lines += [f"    {reason:<24} {n:,}" for reason, n in s["unreadable_by_reason"].items()]
    return lines + [f"  {k:<29} {v:>16,}" for k, v in s["usage"].items()]


def render_cost(s):
    c = s["relative_cost"]
    lines = ["", "== Relative cost by billing part (official price ratios, input = 1; no dollar amounts) =="]
    lines += [f"  {k:<16} {v:6.2f}%" for k, v in c["parts_percent"].items()]
    lines.append("  By model (share of all cost | split of that model's cost):")
    for name, m in c["by_model"].items():
        split = "  ".join(f"{k} {v:.1f}%" for k, v in m["parts_percent"].items())
        read = m["ratios"]["cache_read"]
        lines.append(f"    {name:<20} {m['percent_of_cost']:6.2f}% | {split}  (cache read x{read})")
    lines += [f"  Note: {n}" for n in c["notes"]]
    return lines + [f"  Ratios from {c['weights_source']} (checked {c['weights_checked']})."]


def render_volume(s):
    tr = s["tool_results"]
    lines = ["", "== Tool-result volume, each result counted once (exact characters) ==", f"  results  {tr['count']:,}"]
    lines += [f"  {g:<10} {v['chars']:>16,}  {v['percent']:6.2f}%" for g, v in tr["by_tool"].items()]
    lines.append("  Shell (Bash and PowerShell) by command family (share of shell):")
    lines += [f"    {f:<34} {v['chars']:>14,}  {v['percent_of_shell']:6.2f}%"
              for f, v in tr["shell_by_family"].items()]
    return lines


def render_context(s):
    c = s["context"]
    conv = c["conversion"]
    lines = ["", "== What the model re-reads: share of the prompt (estimates) ==",
             "  prompt = everything sent to the model on each call: new input + cache writes + cache reads",
             f"  prompt tokens, all calls (exact)  {c['input_side_tokens']:,}",
             f"  compaction boundaries found  {c['compactions_found']:,}"]
    for name, r in c["rows"].items():
        if r["approx_tokens"] or r["reread_chars"] is None:
            lines.append(f"  {r['percent']:5.1f}%  {name}")
    lines += [f"  Conversion: {conv['ascii_chars_per_token']} ASCII chars per token ({conv['ascii_how']});",
              f"              {conv['tokens_per_non_ascii_char']} tokens per non-ASCII char ({conv['non_ascii_how']})."]
    return lines + [f"  Note: {n}" for n in c["notes"]]


def render_tool(t):
    share = t["your_share"]
    mine = "-" if share is None else f"{about(share['cost_percent'])} of cost"
    if share and share["prompt_percent"] is not None:
        mine += f" ({about(share['prompt_percent'])} of prompt)"
    lines = [f"  {t['name']}  [{t['kind']}]  {t['url']}",
             f"    in your logs: {mine}  ({t['part_label']})",
             f"    author's claim: {t.get('claimed') or '-'}"]
    for m in t.get("measurement", []):
        how = f"; {m['how']}" if m.get("how") else ""
        lines.append(f"    third party [{m['status']}]: {m['value']}{how}  {m['source']}")
    if t.get("independent_note"):
        lines.append(f"    third party: {t['independent_note']}")
    if t.get("note"):
        lines.append(f"    note: {t['note']}")
    return lines


def render_known(s):
    lines = ["", "== Known tools: your share next to claims and third-party measurements (not multiplied) =="]
    for t in s["known_tools"]:
        lines += render_tool(t)
    return lines


HOW_TO_READ = [
    "",
    "== How to read this ==",
    "  Exact: totals and tool-result characters (straight from the logs).",
    "  Derived: relative cost = exact token counts x official price ratios. No dollar amounts.",
    "  Estimated: prompt shares and re-reads (characters converted to tokens), and cost shares built from them.",
    "  Each share is the part a kind of tool works on directly, not the amount it saves. Side effects",
    "  (added instructions, more or fewer calls, shorter output re-read less) move a tool's result up or down.",
    "  [verified]: the measurement's own page was opened. [secondary]: reported by another site.",
]


def render_full(s):
    sections = (render_totals, render_cost, render_volume, render_context)
    lines = [line for section in sections for line in section(s)]
    return lines + [""] + render_kinds(s, full=True) + render_known(s) + HOW_TO_READ


def render_text(s, full=False):
    return "\n".join(render_full(s) if full else render_summary(s))
