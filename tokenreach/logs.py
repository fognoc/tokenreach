"""Read Claude Code logs line by line: usage, tool results, and what each API call re-reads."""

import json
import re
import time
from datetime import datetime

USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
COST_PARTS = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")
PROMPT_PARTS = ("input", "cache_write_5m", "cache_write_1h", "cache_read")
SHELL_TOOLS = ("Bash", "PowerShell")
TOOL_GROUPS = ("Bash", "PowerShell", "Read", "Grep", "Glob", "WebFetch", "Other")
POWERSHELL_FAMILY = "powershell cmdlets and variables"
SHELL_FAMILIES = {
    "git": {"git"},
    "gh": {"gh"},
    "test/build/lint": {"pytest", "vitest", "jest", "cargo", "go", "make", "ruff", "mypy", "tsc", "eslint", "tox"},
    "python": {"python", "python3", "py", "pip", "uv", "uvx"},
    "node/npm/npx": {"node", "npm", "npx", "pnpm", "yarn", "bun", "deno"},
    "ls/find/cat/head/tail/wc/diff": {"ls", "find", "cat", "head", "tail", "wc", "tree", "diff", "du", "stat", "file"},
    "grep/rg": {"grep", "rg"},
    "sed/awk/tr/sort": {"sed", "awk", "tr", "cut", "sort", "uniq", "jq"},
    "shell builtins and utils": {
        "for", "while", "until", "if", "export", "echo", "printf", "date", "mkdir", "cp", "mv", "rm", "sleep",
        "bash", "sh", "timeout", "touch", "source", "test", "true", "cmp", "sha256sum", "chmod", "xargs", "tee",
        "which", "env", "set", "ps", "kill", "unzip", "tar", "schtasks",
    },
    POWERSHELL_FAMILY: {"powershell", "pwsh", "cmd", "foreach", "%"},
    "curl/wget": {"curl", "wget"},
    "docker/kubectl": {"docker", "docker-compose", "kubectl"},
}
FAMILY_ORDER = (*SHELL_FAMILIES, "other")
CMDLET = re.compile(r"[a-z]+-[a-z]+")
SKIP_FIRST = {"cd", "set-location", "pushd", "&"}
AI_ROWS = ("AI text", "AI thinking", "AI tool calls")
TOOL_ROWS = (*(f"Shell: {f}" for f in FAMILY_ORDER), "Read", "Grep", "Glob", "WebFetch", "Other tools")
CONTEXT_ROWS = (*TOOL_ROWS, *AI_ROWS, "User messages")
RTK_KEY = "_rtk"
# Official model ids look like claude-opus-4-6 or claude-opus-5-5-20261101; anything else is reported as "other".
MODEL_ID = re.compile(r"claude-(?:fable|mythos|opus|sonnet|haiku)-\d{1,2}(?:-\d{1,2})?(?=$|-|\[)")
CALIBRATION_MIN_CHARS = 300
MAX_TOKENS = 10**15  # far above any real request; larger values would overflow float math


class BadRecord(Exception):
    """A JSON line whose fields have types the log format does not use."""


def _int(value):
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_TOKENS:
        raise BadRecord
    return value


def _str(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise BadRecord
    return value


def _dict(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise BadRecord
    return value


def _list(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise BadRecord
    return value


def date_of(timestamp):
    """YYYY-MM-DD of an ISO timestamp, or None when it cannot be read as a date (the line still counts)."""
    if not isinstance(timestamp, str):
        return None
    try:
        return datetime.fromisoformat(timestamp).date().isoformat()
    except ValueError:
        return None


def normalize_model(model):
    match = MODEL_ID.match(model)
    return match.group(0) if match else "other"


def command_words(command):
    """Words of the first real command. Skips `cd ...` segments, comments, `&` and VAR=value prefixes."""
    for segment in re.split(r"&&|\|\||;|\n", command):
        words = segment.split()
        while words and ("=" in words[0] and not words[0].startswith("=") or words[0] == "&"):
            words.pop(0)
        if not words or words[0].lower() in SKIP_FIRST or words[0].startswith("#"):
            continue
        words[0] = words[0].strip("\"'").replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        return words
    return []


def shell_family(words):
    head = "pytest" if words[1:3] == ["-m", "pytest"] else (words[0] if words else "")
    for family, names in SHELL_FAMILIES.items():
        if head in names:
            return family
    if head.startswith("$") or CMDLET.fullmatch(head):
        return POWERSHELL_FAMILY
    return "other"


def rtk_covered(words, rules):
    return any(words[: len(rule)] == rule for rule in rules)


def split_chars(text):
    """(ASCII characters, non-ASCII characters)."""
    ascii_count = len(text.encode("ascii", "ignore"))
    return ascii_count, len(text) - ascii_count


def parse_usage(usage):
    """Token counts per billing part, and cache-write tokens that had no 5m/1h split (counted as 5m)."""
    usage = _dict(usage)
    written = _int(usage.get("cache_creation_input_tokens"))
    split = usage.get("cache_creation")
    one_hour = 0 if split is None else min(_int(_dict(split).get("ephemeral_1h_input_tokens")), written)
    parts = {
        "input": _int(usage.get("input_tokens")),
        "cache_write_5m": written - one_hour,
        "cache_write_1h": one_hour,
        "cache_read": _int(usage.get("cache_read_input_tokens")),
        "output": _int(usage.get("output_tokens")),
    }
    return parts, (written if split is None else 0)


def parse_ai_blocks(content):
    if isinstance(content, str):
        return [("text", content)]
    blocks = []
    for block in _list(content):
        block = _dict(block)
        kind = block.get("type")
        if kind == "text":
            blocks.append(("text", _str(block.get("text"))))
        elif kind == "thinking":
            blocks.append(("thinking", _str(block.get("thinking"))))
        elif kind == "tool_use":
            name, tool_input = _str(block.get("name")), _dict(block.get("input"))
            command = _str(tool_input.get("command")) if name in SHELL_TOOLS else ""
            text = name + json.dumps(tool_input, ensure_ascii=False)
            blocks.append(("tool_use", _str(block.get("id")), name, text, command))
    return blocks


def result_text(content):
    """Text of a tool_result, and whether it was plain text. Images and other non-text blocks are not counted."""
    if isinstance(content, str):
        return content, True
    texts = [_str(_dict(b).get("text")) for b in _list(content) if _dict(b).get("type") == "text"]
    return "".join(texts), False


def parse_user_blocks(content):
    if isinstance(content, str):
        return [("text", content)]
    blocks = []
    for block in _list(content):
        block = _dict(block)
        if block.get("type") == "tool_result":
            blocks.append(("result", _str(block.get("tool_use_id")), *result_text(block.get("content"))))
        elif block.get("type") == "text":
            blocks.append(("text", _str(block.get("text"))))
    return blocks


class Calibration:
    """Chars-to-tokens rate from the logs: prompt growth between two API calls when only a tool call
    and its plain-text result were added in between."""

    def __init__(self):
        self.ascii = [0, 0, 0]  # [token growth, ASCII chars, pairs] for pairs with ASCII text only
        self.mixed = [0, 0, 0, 0]  # [token growth, ASCII chars, non-ASCII chars, pairs], mostly non-ASCII text
        self.pending = None  # [prompt tokens of the last call, still clean, ASCII chars, non-ASCII chars]

    def next_call(self, prompt):
        p = self.pending
        if p and p[1] and p[2] + p[3] > CALIBRATION_MIN_CHARS and prompt > p[0]:
            growth = prompt - p[0]
            if p[3] == 0:
                self.ascii = [self.ascii[0] + growth, self.ascii[1] + p[2], self.ascii[2] + 1]
            elif p[3] > 0.3 * (p[2] + p[3]):
                m = self.mixed
                self.mixed = [m[0] + growth, m[1] + p[2], m[2] + p[3], m[3] + 1]
        self.pending = [prompt, True, 0, 0]

    def add(self, ascii_chars, other_chars):
        if self.pending:
            self.pending[2] += ascii_chars
            self.pending[3] += other_chars

    def dirty(self):
        if self.pending:
            self.pending[1] = False

    def reset(self):
        self.pending = None


class Tally:
    def __init__(self, prices, rtk_rules):
        self.prices = prices
        self.rtk_rules = rtk_rules
        self.usage = dict.fromkeys(USAGE_KEYS, 0)
        self.messages = 0
        self.tool_chars = dict.fromkeys(TOOL_GROUPS, 0)
        self.shell_chars = dict.fromkeys(FAMILY_ORDER, 0)
        self.tool_results = 0
        self.unreadable = {}
        self.unreadable_files = 0
        self.compactions = 0
        self.first = None
        self.last = None
        self.models = {}
        self.unpriced_messages = 0
        self.assumed_5m_tokens = 0
        self.reads = {k: [0, 0] for k in (*CONTEXT_ROWS, RTK_KEY)}  # [ASCII chars, non-ASCII chars] re-read
        self.input_side = 0
        self.calibration = Calibration()
        self._seen_messages = set()
        self._seen_results = set()
        self._tool_uses = {}
        self.start_conversation()

    def start_conversation(self):
        """One log file is one conversation: context starts empty."""
        self._context = {k: [0, 0] for k in (*CONTEXT_ROWS, RTK_KEY)}
        self._in_file = set()
        self.calibration.reset()

    def add_line(self, raw):
        if not raw.strip():
            return
        try:
            rec = json.loads(raw)
        except UnicodeDecodeError:
            self._bad("invalid text encoding")
            return
        except RecursionError:
            self._bad("nested too deeply")
            return
        except ValueError:
            self._bad("invalid JSON")
            return
        try:
            self._add_record(rec)
        except BadRecord:
            self._bad("unexpected field type")

    def _bad(self, reason):
        self.unreadable[reason] = self.unreadable.get(reason, 0) + 1

    def _add_record(self, rec):
        """Parses the whole line first, so a bad line changes no counts."""
        rec = _dict(rec)
        kind = rec.get("type")
        if kind == "system" and rec.get("subtype") == "compact_boundary":
            self.compactions += 1
            self._context = {k: [0, 0] for k in self._context}
            self.calibration.reset()
            return
        if kind == "attachment":
            self.calibration.dirty()
        if kind not in ("assistant", "user"):
            return
        msg = rec.get("message")
        if not isinstance(msg, dict):
            raise BadRecord
        timestamp = date_of(rec.get("timestamp"))
        if kind == "assistant":
            mid = _str(msg.get("id")) or _str(rec.get("uuid"))
            model = normalize_model(_str(msg.get("model")))
            parts, assumed = parse_usage(msg.get("usage"))
            blocks = parse_ai_blocks(msg.get("content"))
            self._note_time(timestamp)
            self._apply_assistant(mid, model, parts, assumed, blocks)
        else:
            blocks = parse_user_blocks(msg.get("content"))
            self._note_time(timestamp)
            self._apply_user(blocks)

    def _note_time(self, ts):
        if ts is None:
            return
        if self.first is None or ts < self.first:
            self.first = ts
        if self.last is None or ts > self.last:
            self.last = ts

    def _enter(self, row, text, rtk=False):
        """Text that joins the conversation context and is re-read by every later API call."""
        ascii_chars, other_chars = split_chars(text)
        for key in (row, RTK_KEY) if rtk else (row,):
            self._context[key][0] += ascii_chars
            self._context[key][1] += other_chars
        return ascii_chars, other_chars

    def _apply_assistant(self, mid, model, parts, assumed, blocks):
        # One API call is written as several lines (one per content block) with the same id and usage.
        if mid not in self._in_file:
            self._in_file.add(mid)
            self.calibration.next_call(sum(parts[k] for k in PROMPT_PARTS))
            if mid not in self._seen_messages:
                self._seen_messages.add(mid)
                self._count_call(model, parts, assumed)
        for block in blocks:
            self._apply_ai_block(block)

    def _count_call(self, model, parts, assumed):
        self.messages += 1
        self.usage["input_tokens"] += parts["input"]
        self.usage["output_tokens"] += parts["output"]
        self.usage["cache_read_input_tokens"] += parts["cache_read"]
        self.usage["cache_creation_input_tokens"] += parts["cache_write_5m"] + parts["cache_write_1h"]
        self.assumed_5m_tokens += assumed
        self._add_cost(model, parts)
        self.input_side += sum(parts[k] for k in PROMPT_PARTS)
        for key, (ascii_chars, other_chars) in self._context.items():
            self.reads[key][0] += ascii_chars
            self.reads[key][1] += other_chars

    def _add_cost(self, model, parts):
        if not any(parts.values()):
            return
        cost = self.prices.cost(model, parts)
        if cost is None:
            self.unpriced_messages += 1
            return
        entry = self.models.setdefault(model, {"messages": 0, "cost": dict.fromkeys(COST_PARTS, 0.0)})
        entry["messages"] += 1
        for key in COST_PARTS:
            entry["cost"][key] += cost[key]

    def _apply_ai_block(self, block):
        if block[0] in ("text", "thinking"):
            self._enter("AI text" if block[0] == "text" else "AI thinking", block[1])
            self.calibration.dirty()
            return
        _, tid, name, text, command = block
        if ("use", tid) in self._in_file:
            return
        self._in_file.add(("use", tid))
        self.calibration.add(*self._enter("AI tool calls", text))
        if tid in self._tool_uses:
            return
        group = name if name in TOOL_GROUPS else "Other"
        family, rtk = None, False
        if name in SHELL_TOOLS:
            words = command_words(command)
            family, rtk = shell_family(words), name == "Bash" and rtk_covered(words, self.rtk_rules)
        self._tool_uses[tid] = (group, family, rtk)

    def _apply_user(self, blocks):
        for block in blocks:
            if block[0] == "text":
                self._enter("User messages", block[1])
                self.calibration.dirty()
            else:
                self._apply_result(*block[1:])

    def _apply_result(self, rid, text, plain):
        if ("result", rid) in self._in_file:
            return
        self._in_file.add(("result", rid))
        group, family, rtk = self._tool_uses.get(rid, ("Other", None, False))
        row = f"Shell: {family}" if family else ("Other tools" if group == "Other" else group)
        counts = self._enter(row, text, rtk)
        if plain:
            self.calibration.add(*counts)
        else:
            self.calibration.dirty()
        if rid in self._seen_results:
            return
        self._seen_results.add(rid)
        self.tool_results += 1
        self.tool_chars[group] += len(text)
        if family:
            self.shell_chars[family] += len(text)


def find_logs(path, days, now=None):
    """Log files modified in the last `days` days, and how many entries could not be checked."""
    candidates = [path] if path.is_file() else sorted(path.rglob("*.jsonl"))
    cutoff = (now if now is not None else time.time()) - days * 86400
    files, failed = [], 0
    for f in candidates:
        try:
            modified = f.stat().st_mtime
        except OSError:
            failed += 1
            continue
        if modified >= cutoff:
            files.append(f)
    return files, failed


def scan(files, prices, rtk_rules):
    tally = Tally(prices, rtk_rules)
    for f in files:
        tally.start_conversation()
        try:
            with open(f, "rb") as fh:
                for raw in fh:
                    tally.add_line(raw)
        except OSError:
            tally.unreadable_files += 1
    return tally
