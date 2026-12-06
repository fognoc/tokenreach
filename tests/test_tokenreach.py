import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tokenreach import main  # noqa: E402
from tokenreach.data import load_prices, load_tools, rtk_rules  # noqa: E402
from tokenreach.logs import command_words, find_logs, normalize_model, rtk_covered, scan, shell_family  # noqa: E402
from tokenreach.report import summarize  # noqa: E402

USAGE = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20}
TOOLS = load_tools()


def assistant(mid, blocks, model="claude-opus-4-6", usage=None):
    return {"type": "assistant", "timestamp": "2026-12-01T00:00:00Z",
            "message": {"id": mid, "model": model, "usage": usage or USAGE, "content": blocks}}


def tool_use(tid, name, command=None):
    return {"type": "tool_use", "id": tid, "name": name, "input": {"command": command} if command else {}}


def result(tid, content):
    return {"type": "user", "timestamp": "2026-12-02T00:00:00Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": content}]}}


def write_log(path, records, extra_lines=()):
    lines = [json.dumps(r) for r in records] + list(extra_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def report(files, tools=TOOLS):
    return summarize(scan(files, load_prices(), rtk_rules(tools)), len(files), 0, 30, tools)


def sample(tmp_path):
    records = [
        assistant("m1", [{"type": "thinking", "thinking": "x"}]),
        assistant("m1", [tool_use("t1", "Bash", "cd /x && git status")]),  # same message, next block
        result("t1", "a" * 30),
        assistant("m2", [tool_use("t2", "Read")]),
        result("t2", [{"type": "text", "text": "b" * 50}, {"type": "image", "source": {}}]),
        assistant("m3", [tool_use("t3", "mcp__x__y"), tool_use("t4", "Bash", "pytest -q")]),
        result("t3", "c" * 15),
        result("t4", "d" * 5),
        result("t4", "d" * 5),  # duplicate result line
    ]
    return write_log(tmp_path / "a.jsonl", records, ['{"broken', "\xff not json"])


def test_duplicates_removed(tmp_path):
    tally = scan([sample(tmp_path)], load_prices(), [])
    assert tally.messages == 3
    assert tally.usage["output_tokens"] == 15
    assert tally.tool_results == 4


def test_unreadable_lines_counted(tmp_path):
    s = report([sample(tmp_path)])
    assert s["unreadable_lines"] == 2
    assert s["unreadable_by_reason"] == {"invalid JSON": 2}


def test_tool_chars_add_up(tmp_path):
    tr = report([sample(tmp_path)])["tool_results"]
    assert tr["total_chars"] == 100
    assert sum(v["chars"] for v in tr["by_tool"].values()) == tr["total_chars"]
    assert tr["by_tool"]["Bash"]["chars"] == 35
    assert tr["by_tool"]["Other"]["chars"] == 15
    assert tr["shell_by_family"]["git"]["chars"] == 30
    assert tr["shell_by_family"]["test/build/lint"]["chars"] == 5
    assert abs(sum(v["percent"] for v in tr["by_tool"].values()) - 100) < 0.05


def test_days_filter(tmp_path):
    new = write_log(tmp_path / "new.jsonl", [])
    (tmp_path / "sub").mkdir()
    old = write_log(tmp_path / "sub" / "old.jsonl", [])
    now = time.time()
    os.utime(old, (now - 40 * 86400, now - 40 * 86400))
    assert find_logs(tmp_path, 30, now) == ([new], 0)
    assert len(find_logs(tmp_path, 60, now)[0]) == 2


def test_shell_family():
    assert shell_family(command_words("FOO=1 /usr/bin/git log")) == "git"
    assert shell_family(command_words("python -m pytest")) == "test/build/lint"
    assert shell_family(command_words('& "C:/Python/python.exe" x.py')) == "python"
    assert shell_family(command_words("ls -la | head")) == "ls/find/cat/head/tail/wc/diff"
    assert shell_family(command_words("sed -n 1,5p f")) == "sed/awk/tr/sort"
    assert shell_family(command_words("Set-Location x; Get-ChildItem")) == "powershell cmdlets and variables"
    assert shell_family(command_words("$p = 1")) == "powershell cmdlets and variables"
    assert shell_family(command_words("ffmpeg -i x")) == "other"


def test_cli_json_has_no_content(tmp_path, capsys):
    assert main(["report", "--path", str(sample(tmp_path)), "--json"]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["files"] == 1
    assert "git status" not in out and "aaaa" not in out and str(tmp_path) not in out


def test_relative_cost(tmp_path):
    # Hand calculation. Opus 4.6: price 5, ratios 1 / 1.25 / 2 / 0.1 / 5.
    #   input 10*1*5=50, write5m 12*1.25*5=75, write1h 8*2*5=80, read 100*0.1*5=50, output 5*5*5=125 -> 380
    # Opus 5.5: price 4, cache read 0.05.
    #   input 40, write5m 60, write1h 64, read 100*0.05*4=20, output 100 -> 284. All: 664.
    usage = dict(USAGE, cache_creation={"ephemeral_5m_input_tokens": 12, "ephemeral_1h_input_tokens": 8})
    log = write_log(tmp_path / "c.jsonl", [
        assistant("m1", [], model="claude-opus-4-6", usage=usage),
        assistant("m2", [], model="claude-opus-5-5-20261101", usage=usage),
        assistant("m3", [], model="some-unknown-model", usage=usage),
    ])
    s = report([log])
    cost = s["relative_cost"]
    assert cost["parts_percent"]["output"] == round(100 * 225 / 664, 2)
    assert cost["parts_percent"]["cache_read"] == round(100 * 70 / 664, 2)
    assert cost["by_model"]["claude-opus-4-6"]["percent_of_cost"] == round(100 * 380 / 664, 2)
    assert cost["by_model"]["claude-opus-5-5"]["parts_percent"]["output"] == round(100 * 100 / 284, 2)
    assert any("differ by model" in n for n in cost["notes"])
    assert any("no price entry" in n for n in cost["notes"])
    assert s["kinds"][0]["cost_percent"] == round(100 * 225 / 664, 2)


def test_model_ids_normalized():
    assert normalize_model("claude-opus-5-5-20261101") == "claude-opus-5-5"
    assert normalize_model("claude-opus-4-6[1m]") == "claude-opus-4-6"
    assert normalize_model("claude-opus-4-20250514") == "claude-opus-4"
    assert normalize_model("my-team-model") == "other"
    assert normalize_model("<synthetic>") == "other"


def three_rounds(tmp_path, compact=False):
    records = [
        assistant("m1", [tool_use("t1", "Read")]),
        result("t1", "r" * 10),
        assistant("m2", [tool_use("t2", "Grep")]),
        result("t2", "g" * 20),
    ]
    if compact:
        records.append({"type": "system", "subtype": "compact_boundary"})
    records += [assistant("m3", [tool_use("t3", "Glob")]), result("t3", "o" * 30), assistant("m4", [])]
    return write_log(tmp_path / "r.jsonl", records)


def test_reread_counts(tmp_path):
    rows = report([three_rounds(tmp_path)])["context"]["rows"]
    assert rows["Read"]["reread_chars"] == 10 * 3  # read by calls 2, 3, 4
    assert rows["Grep"]["reread_chars"] == 20 * 2  # read by calls 3, 4
    assert rows["Glob"]["reread_chars"] == 30 * 1  # read by call 4


def test_compaction_stops_rereads(tmp_path):
    rows = report([three_rounds(tmp_path, compact=True)])["context"]["rows"]
    assert rows["Read"]["reread_chars"] == 10 * 1
    assert rows["Grep"]["reread_chars"] == 0
    assert rows["Glob"]["reread_chars"] == 30


def test_context_rows_add_up_to_input_side(tmp_path):
    usage = {"input_tokens": 100, "output_tokens": 5,
             "cache_read_input_tokens": 2000, "cache_creation_input_tokens": 300}
    log = write_log(tmp_path / "u.jsonl", [
        {"type": "user", "message": {"content": "hello"}},
        assistant("m1", [{"type": "text", "text": "hi"}, tool_use("t1", "Bash", "ls")], usage=usage),
        result("t1", "x" * 400 + "\u3042" * 100),
        assistant("m2", [], usage=usage),
    ])
    c = report([log])["context"]
    assert c["input_side_tokens"] == 2 * 2400
    total = sum(r["approx_tokens"] for r in c["rows"].values())
    assert total == pytest.approx(c["input_side_tokens"], abs=len(c["rows"]))
    # Default rates (too few records to calibrate): 400 ASCII / 2.0 + 100 non-ASCII * 1.1 = 310, re-read once.
    assert c["conversion"]["ascii_how"].startswith("default")
    assert c["rows"]["Shell: ls/find/cat/head/tail/wc/diff"]["approx_tokens"] == 310
    assert any("too few records" in n for n in c["notes"])


def test_negative_remainder_is_clamped(tmp_path):
    tiny = {"input_tokens": 1}
    log = write_log(tmp_path / "n.jsonl", [
        assistant("m1", [tool_use("t1", "Read")], usage=tiny),
        result("t1", "z" * 5000),
        assistant("m2", [], usage=tiny),
    ])
    c = report([log])["context"]
    uncounted = [r for name, r in c["rows"].items() if name.startswith("Uncounted")][0]
    assert uncounted["approx_tokens"] == 0
    assert any("shown as 0" in n for n in c["notes"])


def test_rates_calibrated_from_logs(tmp_path):
    # Tool call text is "Bash" + '{"command": "x"}' = 20 ASCII chars.
    # ASCII pairs: 620 chars -> 248 tokens (2.5 chars per token).
    # Mixed pairs: 220 ASCII + 400 non-ASCII -> 220 / 2.5 + 400 * 1.5 = 688 tokens (1.5 tokens per char).
    prompt, records = 1000, []
    for i in range(70):
        records.append(assistant(f"m{i}", [tool_use(f"t{i}", "Bash", "x")], usage={"cache_read_input_tokens": prompt}))
        text, growth = ("a" * 600, 248) if i < 35 else ("a" * 200 + "\u3042" * 400, 688)
        records.append(result(f"t{i}", text))
        prompt += growth
    records.append(assistant("end", [], usage={"cache_read_input_tokens": prompt}))
    conv = report([write_log(tmp_path / "k.jsonl", records)])["context"]["conversion"]
    assert conv["ascii_chars_per_token"] == 2.5
    assert conv["tokens_per_non_ascii_char"] == 1.5
    assert conv["ascii_how"] == "measured from 35 call pairs in your logs"


def test_powershell_counts_as_shell(tmp_path):
    log = write_log(tmp_path / "p.jsonl", [
        assistant("m1", [tool_use("t1", "PowerShell", "Get-ChildItem x"), tool_use("t2", "Bash", "git status")]),
        result("t1", "p" * 100),
        result("t2", "s" * 100),
        assistant("m2", []),
    ])
    s = report([log])
    assert s["tool_results"]["by_tool"]["PowerShell"]["chars"] == 100
    assert s["tool_results"]["shell_by_family"]["powershell cmdlets and variables"]["chars"] == 100
    shell, rtk = s["kinds"][1:3]
    assert rtk["prompt_percent"] == pytest.approx(shell["prompt_percent"] / 2, abs=0.01)  # RTK only hooks Bash


def test_rtk_filter():
    rules = rtk_rules(TOOLS)
    assert rtk_covered(command_words("cd x && git status -s"), rules)
    assert rtk_covered(command_words("git commit -m x"), rules)
    assert rtk_covered(command_words("kubectl logs pod"), rules)
    assert not rtk_covered(command_words("kubectl apply -f x"), rules)
    assert not rtk_covered(command_words("git rebase main"), rules)
    assert not rtk_covered(command_words("python a.py"), rules)


EXTRA = """
[[tool]]
name = "RTK"
url = "https://github.com/rtk-ai/rtk"
kind = "shell-output compressors"
part = "rtk_commands"
claimed = "from the extra file"
covers = ["git status"]

[[tool]]
name = "NewTool"
url = "https://example.com/new"
kind = "output shorteners"
part = "ai_output"

[[tool.measurement]]
value = "-5%"
source = "https://example.com/m"
status = "{status}"
"""


def test_data_file_adds_and_overrides(tmp_path, capsys):
    extra = tmp_path / "extra.toml"
    extra.write_text(EXTRA.format(status="secondary"), encoding="utf-8")
    log = write_log(tmp_path / "a.jsonl", [])
    assert main(["report", "--path", str(log), "--json", "--data", str(extra)]) == 0
    tools = {t["name"]: t for t in json.loads(capsys.readouterr().out)["known_tools"]}
    assert tools["RTK"]["claimed"] == "from the extra file"
    assert tools["NewTool"]["measurement"][0]["status"] == "secondary"
    assert "Caveman" in tools


def test_bad_data_file_names_line_and_field(tmp_path, capsys):
    extra = tmp_path / "extra.toml"
    extra.write_text(EXTRA.format(status="maybe"), encoding="utf-8")
    log = write_log(tmp_path / "a.jsonl", [])
    assert main(["report", "--path", str(log), "--data", str(extra)]) == 2
    err = capsys.readouterr().err
    assert "line 19" in err and "measurement.status" in err and str(tmp_path) not in err


def test_bundled_tools_file_is_valid():
    assert [t["name"] for t in TOOLS] == ["RTK", "Caveman", "claude-token-efficient"]
    assert all(t["known_issues"] and t["last_release"] for t in TOOLS)


SHEET = """
[[tool]]
name = "NewTool"
url = "https://example.com/new"
kind = "output shorteners"
part = "ai_output"
repo = "https://example.com/repo"
stars = "1 on 2026-12-07"
known_issues = [{{ text = "A bug.", url = "https://example.com/issues/1", checked = "2026-12-07" }}]
conflicts = [{entry}]
"""


def test_data_file_with_quick_reference_fields_is_read_but_not_shown(tmp_path, capsys):
    extra = tmp_path / "extra.toml"
    extra.write_text(SHEET.format(entry=""), encoding="utf-8")
    log = write_log(tmp_path / "a.jsonl", [])
    assert main(["report", "--path", str(log), "--json", "--data", str(extra)]) == 0
    tools = {t["name"]: t for t in json.loads(capsys.readouterr().out)["known_tools"]}
    assert "NewTool" in tools and not {"repo", "stars", "known_issues", "conflicts"} & set(tools["NewTool"])
    assert main(["report", "--path", str(log), "--full", "--data", str(extra)]) == 0
    assert "A bug." not in capsys.readouterr().out


def test_bad_quick_reference_entry_names_line_and_field(tmp_path, capsys):
    extra = tmp_path / "extra.toml"
    extra.write_text(SHEET.format(entry='{ text = "No link." }'), encoding="utf-8")
    log = write_log(tmp_path / "a.jsonl", [])
    assert main(["report", "--path", str(log), "--data", str(extra)]) == 2
    err = capsys.readouterr().err
    assert "line 10" in err and "'conflicts' has an item whose 'url' is missing" in err


ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "examples" / "sample.jsonl"


def run_cli(capsys, *args):
    try:
        main(list(args))
    except SystemExit:  # --help exits after printing
        pass
    return capsys.readouterr().out


def test_readme_example_matches_real_output(capsys):
    readme = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(readme) if line.startswith("<!-- sample-output")) + 2
    end = readme.index("```", start)
    assert run_cli(capsys, "report", "--path", str(SAMPLE)).splitlines() == readme[start:end]


# The old project name is split so that this file does not contain it either (no public file should).
BANNED = ("at most", "cannot save more", "no more than", "maximum", "upper bound", "guarantee", "never", "always",
          "ceil" + "ing")
PUBLIC_FILES = ["README.md", "LICENSE", "pyproject.toml", "skills/tokenreach/SKILL.md",
                *(str(p.relative_to(ROOT)) for p in sorted((ROOT / "tokenreach").glob("*.*")))]


def test_no_overclaiming_words(capsys):
    texts = [(ROOT / name).read_text(encoding="utf-8") for name in PUBLIC_FILES]
    texts += [
             run_cli(capsys, "report", "--path", str(SAMPLE)),
             run_cli(capsys, "report", "--path", str(SAMPLE), "--full"),
             run_cli(capsys, "--help"),
             run_cli(capsys, "report", "--help")]
    pack = ROOT / "pack" / "tools-full.toml"  # not published, checked when present
    if pack.exists():
        texts += [pack.read_text(encoding="utf-8"),
                  run_cli(capsys, "report", "--path", str(SAMPLE), "--full", "--data", str(pack))]
    found = [(word, text[:40]) for text in texts for word in BANNED if word in text.lower()]
    assert found == []
