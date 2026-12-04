"""Reproduction tests: malformed records, unreadable files and unexpected errors must not crash or leak paths."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tokenreach  # noqa: E402

BAD_RECORDS = [
    {"type": "assistant", "message": {"id": "a", "usage": {"input_tokens": "x"}}},  # usage value is a string
    {"type": "assistant", "message": {"id": "b", "usage": {"output_tokens": [1]}}},  # usage value is a list
    {"type": "assistant", "message": {"id": "c", "usage": {"cache_read_input_tokens": float("inf")}}},  # inf
    {"type": "assistant", "message": {"id": ["d"], "usage": {}}},  # id is a list
    {"type": "assistant", "message": {"id": "e", "model": 7, "usage": {"input_tokens": 1}}},  # model is a number
    {"type": "assistant", "message": {"id": "f", "usage": [1, 2]}},  # usage is an array
    {"type": "assistant", "message": {"id": "g", "content": [
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": 5}}]}},  # command is a number
    {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": ["t1"], "content": "x"}]}},
    {"type": "assistant", "message": {"id": "h", "content": [{"type": "text", "text": 5}]}},  # text is a number
    {"type": "assistant", "message": {"id": "i", "model": "claude-opus-4-6",
                                      "usage": {"output_tokens": 10 ** 400}}},  # too large for a float
]


def write_lines(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("record", BAD_RECORDS)
def test_bad_record_is_counted_not_fatal(tmp_path, capsys, record):
    good = {"type": "assistant", "message": {"id": "ok", "model": "claude-opus-4-6",
                                             "usage": {"input_tokens": 3, "output_tokens": 1}, "content": []}}
    log = write_lines(tmp_path / "x.jsonl", [json.dumps(record), json.dumps(good)])
    code = tokenreach.main(["report", "--path", str(log), "--json"])
    out = capsys.readouterr().out
    assert code in (0, None)
    data = json.loads(out)
    assert data["unreadable_lines"] == 1
    assert data["unreadable_by_reason"] == {"unexpected field type": 1}
    assert data["usage"]["input_tokens"] == 3  # the good line still counts, the bad one adds nothing


def test_unopenable_file_is_counted(tmp_path, capsys):
    good = write_lines(tmp_path / "a.jsonl", ['{"type": "user", "message": {"content": "hi"}}'])
    (tmp_path / "dir.jsonl").mkdir()  # matches *.jsonl but cannot be opened as a file
    code = tokenreach.main(["report", "--path", str(tmp_path), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code in (0, None)
    assert data["unreadable_files"] == 1
    assert good.exists()


def test_stat_failure_is_counted(tmp_path, monkeypatch):
    write_lines(tmp_path / "a.jsonl", [])
    write_lines(tmp_path / "b.jsonl", [])
    real_stat = Path.stat

    def flaky_stat(self, *args, **kwargs):
        if self.name == "b.jsonl":
            raise OSError("broken link")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)
    files, failed = tokenreach.logs.find_logs(tmp_path, 30)
    assert [f.name for f in files] == ["a.jsonl"]
    assert failed == 1


def test_unexpected_error_shows_no_path_or_traceback(tmp_path, capsys, monkeypatch):
    log = write_lines(tmp_path / "a.jsonl", [])

    def boom(*args, **kwargs):
        raise RuntimeError(f"failed at {tmp_path}")

    monkeypatch.setattr(tokenreach, "summarize", boom)
    code = tokenreach.main(["report", "--path", str(log)])
    captured = capsys.readouterr()
    assert code == 1
    text = captured.out + captured.err
    assert "RuntimeError" in text
    assert str(tmp_path) not in text and "Traceback" not in text


@pytest.mark.parametrize("days", ["0", "3651", str(10**30), "-5"])
def test_days_out_of_range_is_a_usage_error(tmp_path, capsys, days):
    with pytest.raises(SystemExit) as exit_info:
        tokenreach.main(["report", "--path", str(tmp_path), "--days", days])
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert "1 to 3650" in err and "Traceback" not in err


def test_unreadable_timestamp_is_not_used_as_a_date(tmp_path, capsys):
    records = [
        {"type": "assistant", "timestamp": "2026-11-20T09:00:00Z",
         "message": {"id": "a", "model": "claude-opus-4-6", "usage": {"input_tokens": 1}}},
        {"type": "assistant", "timestamp": "99999999999999999999",
         "message": {"id": "b", "model": "claude-opus-4-6", "usage": {"input_tokens": 1}}},
    ]
    log = write_lines(tmp_path / "t.jsonl", [json.dumps(r) for r in records])
    tokenreach.main(["report", "--path", str(log), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["records_span"] == {"first": "2026-11-20", "last": "2026-11-20"}
    assert data["api_calls"] == 2
