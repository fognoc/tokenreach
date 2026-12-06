"""Bundled data (price ratios, known tools) and the optional --data file of extra tools."""

import tomllib
from pathlib import Path

from .logs import COST_PARTS, PROMPT_PARTS

DATA_DIR = Path(__file__).resolve().parent
# Which part of your logs a tool works on. Shown next to the tool; see report.part_shares.
PARTS = ("shell_output", "rtk_commands", "ai_output", "file_reads", "tool_results", "fixed_and_other", "input_side",
         "none")
STATUSES = ("verified", "secondary")
TOOL_FIELDS = {
    "name": str, "url": str, "kind": str, "part": str, "claimed": str, "touches": str, "note": str,
    "independent_note": str, "covers": list, "covers_source": list, "measurement": list,
}
# Quick-reference fields: read and checked, not shown in the report.
SHEET_FIELDS = {
    "repo": str, "changes": str, "install": str, "claude_code": str, "platforms": str, "license": str,
    "last_release": str, "stars": str, "known_issues": list, "conflicts": list,
}
TOOL_FIELDS |= SHEET_FIELDS
REQUIRED_TOOL_FIELDS = ("name", "url", "kind", "part")
MEASUREMENT_FIELDS = {"value": str, "how": str, "source": str, "date": str, "status": str}
REQUIRED_MEASUREMENT_FIELDS = ("value", "source", "status")
ENTRY_FIELDS = {"text": str, "url": str, "checked": str}  # one item of known_issues or conflicts


class DataError(Exception):
    """A tools file that does not follow the format. The message says where."""


class Prices:
    def __init__(self, data):
        self.source = data["source"]
        self.checked = data["checked"]
        self.multipliers = data["multipliers"]
        self.models = sorted(data["model"], key=lambda m: -len(m["prefix"]))

    def ratios(self, model):
        """(price entry, per-part multipliers) for a model id, or (None, None) when it has no price entry."""
        entry = next((m for m in self.models if model.startswith(m["prefix"])), None)
        if entry is None:
            return None, None
        return entry, {k: entry.get(k, self.multipliers[k]) for k in COST_PARTS}

    def cost(self, model, parts):
        """Relative cost per part in price units (not printed), or None for models without a price entry."""
        entry, ratios = self.ratios(model)
        if entry is None:
            return None
        price = entry["input_price"]
        if "long_prompt_over" in entry and sum(parts[k] for k in PROMPT_PARTS) > entry["long_prompt_over"]:
            price = entry["long_input_price"]
        return {k: parts[k] * ratios[k] * price for k in COST_PARTS}


def load_prices():
    with open(DATA_DIR / "weights.toml", "rb") as fh:
        return Prices(tomllib.load(fh))


def _line_of(lines, start, field):
    """Line number of `field = ...` inside the [[tool]] block that starts at `start` (0-based), else the block."""
    for i in range(start + 1, len(lines)):
        stripped = lines[i].strip()
        if stripped == "[[tool]]":
            break
        if stripped.split("=", 1)[0].strip() == field:
            return i + 1
    return start + 1


def _check_fields(table, fields, required):
    """Name of the first bad field and what is wrong with it, or None."""
    for field in required:
        if field not in table:
            return field, "is missing"
    for field, value in table.items():
        if field not in fields:
            return field, "is not a known field"
        if not isinstance(value, fields[field]):
            return field, f"must be a {fields[field].__name__}"
    return None


def _check_tool(tool):
    problem = _check_fields(tool, TOOL_FIELDS, REQUIRED_TOOL_FIELDS)
    if problem:
        return problem
    if tool["part"] not in PARTS:
        return "part", f"must be one of: {', '.join(PARTS)}"
    if tool["part"] == "rtk_commands" and not tool.get("covers"):
        return "covers", "is required when part is rtk_commands"
    for field in ("covers", "covers_source"):
        if not all(isinstance(x, str) and x.strip() for x in tool.get(field, [])):
            return field, "must be a list of non-empty strings"
    return _check_entries(tool) or _check_measurements(tool.get("measurement", []))


def _check_entries(tool):
    for field in ("known_issues", "conflicts"):
        for entry in tool.get(field, []):
            if not isinstance(entry, dict):
                return field, "must be a list of tables"
            problem = _check_fields(entry, ENTRY_FIELDS, tuple(ENTRY_FIELDS))
            if problem:
                return field, f"has an item whose '{problem[0]}' {problem[1]}"
    return None


def _check_measurements(measurements):
    for m in measurements:
        if not isinstance(m, dict):
            return "measurement", "must be a list of tables"
        problem = _check_fields(m, MEASUREMENT_FIELDS, REQUIRED_MEASUREMENT_FIELDS)
        if problem:
            return f"measurement.{problem[0]}", problem[1]
        if m["status"] not in STATUSES:
            return "measurement.status", f"must be one of: {', '.join(STATUSES)}"
    return None


def parse_tools(text):
    """Validated list of tools from the text of a tools file. Raises DataError naming the line and field."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise DataError(f"not valid TOML: {e}") from None
    tools = data.get("tool")
    if not isinstance(tools, list) or not tools:
        raise DataError("no [[tool]] entries found")
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == "[[tool]]"]
    for n, tool in enumerate(tools):
        problem = _check_tool(tool)
        if problem:
            field = problem[0].split(".")[-1]
            line = _line_of(lines, starts[n], field) if n < len(starts) else 0
            raise DataError(f"line {line}, tool #{n + 1}, field '{problem[0]}' {problem[1]}")
    return tools


def load_tools(extra_path=None):
    """Bundled tools, plus tools from an extra file. A tool with the same name in the extra file wins."""
    tools = parse_tools((DATA_DIR / "tools.toml").read_text(encoding="utf-8"))
    if extra_path is None:
        return tools
    try:
        text = Path(extra_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise DataError(f"could not be read ({type(e).__name__})") from None
    extra = {t["name"]: t for t in parse_tools(text)}
    merged = [extra.pop(t["name"], t) for t in tools]
    return merged + list(extra.values())


def rtk_rules(tools):
    """Command prefixes from the tool whose part is rtk_commands (RTK)."""
    return [rule.split() for t in tools if t["part"] == "rtk_commands" for rule in t.get("covers", [])]
