# tokenreach

A Claude Code token usage analyzer. It reads your local Claude Code logs and shows where your tokens go, split by the
kind of token-saving tool that works on each part: output shorteners such as caveman, shell-output compressors such as
RTK, file-read reducers, tool-result reducers and fixed-prompt reducers. Use it to measure first, before you install
one. Reach means the part of your usage that a kind of tool works on directly; it is not the amount the tool saves.
With `--full` the report also lists known tools, what they claim and what third parties measured.

## Run it

```
uvx tokenreach report
```

Or `pip install tokenreach`. From a clone, with no install:

```
git clone https://github.com/fognoc/tokenreach
cd tokenreach
python -m tokenreach report
```

Needs Python 3.11 or later. No dependencies. Options for `report`:

- `--days N`: in a log directory, only files modified in the last N days (1 to 3650, default 30)
- `--path DIR_OR_FILE`: another log directory (default `~/.claude/projects`), or one `.jsonl` file, read whatever its date
- `--full`: every breakdown, plus the known tools with their claims and third-party measurements
- `--json`: all numbers as JSON, at full precision
- `--data FILE`: an extra tools data file, distributed separately (see below)
- `--debug`: full error details if something unexpected fails

To let Claude Code run the report for you and explain it, add the skill:

```
npx skills add fognoc/tokenreach --skill tokenreach
```

Or install it as a Claude Code plugin (Claude Code 2.1.275 or later):

```
/plugin install tokenreach --marketplace fognoc/tokenreach
```

Project page: https://tokenreach.fognoc.com/

## How it differs from ccusage

[ccusage](https://github.com/ccusage/ccusage) reports token totals and cost by day, month, session and billing block.
tokenreach does not replace it. It reports a different thing: the share of your usage by the kind of tool that works
on each part.

## What it tells you

Each share is the size of the part a kind of tool reaches directly, not the amount it saves. Side effects can
move a tool's real result up or down. `tokenreach` estimates those parts from your own logs.

The repository includes a small made-up session, `examples/sample.jsonl`. This is the output of
`tokenreach report --path examples/sample.jsonl`:

<!-- sample-output: kept equal to the real output by tests/test_tokenreach.py -->
```
tokenreach: the part of your Claude Code usage each kind of token-saving tool reaches

Read: 1 log file; records 2026-11-20 to 2026-11-20; 41 API calls.
Skipped: 0 unreadable lines, 0 unreadable files.

Where the cost goes (token counts weighted by official price ratios; no dollar amounts)
  Claude Code keeps the conversation so far in a cache; writing it there and reading it back are both billed.
  Model output                       about 16%
  Writing context into the cache     about 33%
  Reading cached context again       about 51%
  New input not from the cache       about 0.0%

What each kind of tool reaches (estimates)
  A tool result stays in the conversation and is sent again on every later call. Shares count those repeats.
  Share of cost: the column to compare tools by.
  Share of prompt: share of everything sent to the model on each call (new input plus cache).
  Kind of tool                 Part it reaches                          Share of cost   Share of prompt
  output shorteners            model output                             about 16%       -
  shell-output compressors     shell output                             about 11%       about 13%
  file-read reducers           Read tool results                        about 12%       about 14%
  tool-result reducers         all tool results                         about 24%       about 29%
  fixed-prompt reducers        system prompt, tool definitions, other   about 58%       about 69%
                               (remainder, not measured directly)

Notes
  - Shares estimate the part each kind of tool reaches directly, not savings; side effects move results.
  - Too few suitable records to measure characters per token; a default rate was used for ASCII text.
  - Few records or a poor fit between characters and tokens: treat the prompt shares as rough.

Known tools (claims and third-party measurements) and all details: add --full
```

With `--full` the report adds token totals, cost by billing part and by model, tool-result volume per tool and per
shell command family, what the model re-reads on each call, and the known tools.

## Reading the numbers

- Exact (straight from the logs): token totals, files, unreadable lines, tool-result characters.
- Relative cost: exact token counts multiplied by the official price ratios. No dollar amounts are shown.
- Estimated: everything about the prompt. Every tool result, model output and user message is counted once for each
  later API call that had it in context, until the conversation ends or is compacted. Characters are converted to
  tokens with a rate measured from your own logs (prompt growth between API calls); with too few usable records, a
  default of 2.0 ASCII characters per token and 1.1 tokens per non-ASCII character is used, and the report says so.
  Those defaults were fitted on one heavy user's logs, where most text is code, paths and JSON; they are not a general
  rule for English prose.
- "Share of cost" is the column to compare tools by. For parts of the prompt it assumes that part is cached like the
  rest of the prompt. "Share of prompt" is the share of everything sent to the model.
- Each share is the part a kind of tool reaches directly (an estimate). The actual result depends on how much of that
  part the tool changes, and on side effects such as added instructions or more or fewer calls.
- "fixed-prompt reducers" is a remainder, not measured directly: the prompt total minus everything that could be
  counted (the system prompt, tool definitions, attachments and images are not in the logs as text). The full report
  also shows "whole-prompt compressors", the whole prompt as a share of cost, for comparison.
- Third-party measurements are listed next to your share and are not multiplied with it: they come from other
  workloads. `[verified]` means the measurement's own page was opened; `[secondary]` means another site reported it.

## Price ratios

Different models and billing parts cost different amounts, so tokens are weighted with the ratios from the public price
list: input 1, 5-minute cache write 1.25, 1-hour cache write 2, output 5, cache read 0.025 to 0.1 depending on the
model, and each model's base input price to weigh models against each other. The table is in
`tokenreach/weights.toml` with its source URL and the date it was checked. Prices change; if the table is out of
date, install a newer version of tokenreach.

## Extra tools data (`--data`)

The bundled list of known tools is short. A longer list can be distributed as a separate file and passed with
`--data FILE`. Tools in that file are added to the list; a tool with the same `name` replaces the bundled one. A file
that does not follow the format is rejected with the line and field that is wrong (exit code 2).

Fields of each `[[tool]]`:

- `name`, `url`, `kind` (text, required)
- `part` (required): the part of your logs the tool works on. One of `ai_output`, `shell_output`, `rtk_commands`,
  `file_reads`, `tool_results`, `fixed_and_other`, `input_side`, `none`
- `claimed`, `touches`, `note`, `independent_note` (text, optional)
- `covers`, `covers_source` (lists of text): command prefixes and their source, only for `part = "rtk_commands"`
- `[[tool.measurement]]`: `value`, `source`, `status` (`"verified"` or `"secondary"`) required; `how`, `date` optional
- Quick reference (optional, not shown in the report): `repo`, `changes`, `install`, `claude_code`, `platforms`,
  `license`, `last_release`, `stars` (text); `known_issues`, `conflicts` (lists of `{ text, url, checked }`)

```toml
[[tool]]
name = "Example compressor"
url = "https://example.com/compressor"
kind = "shell-output compressors"
part = "shell_output"
claimed = "50% less output (project README)"

[[tool.measurement]]
value = "-3% cost on 40 tasks"
how = "paired runs, one model"
source = "https://example.com/measurement"
status = "verified"
```

## Paid data pack

A longer tools list is sold separately as one file, `tools-full.toml`, to pass with `--data`. It lists 20 tools with
what each author claims. 10 of them also have third-party measurements, 17 in all, each with its own source URL; the
other 10 have only the author's claim. 7 of the 17 measurements come from the same computingforgeeks page (one task,
one result per tool).

Each of the 20 tools also has a quick reference, checked on 2026-12-07: what it changes, how to install it, how it
plugs into Claude Code (hook, plugin, MCP server, rules file; given for 19), the operating systems its README names
(12 of the 20 READMEs name them), license (19), latest release, and GitHub stars on that date. It lists 55 known
issues from the projects' issue trackers (15 of them since closed), each as one sentence in our words with a link to
the issue; every one of the 20 tools has at least one. It also lists 18 overlaps or clashes with other tools or Claude
Code features, for 11 of the tools (8 from issues, 8 from READMEs, 2 from Claude Code docs; 5 of them link to an issue
that is also in the known issues). Both lists are a selection, not a complete list, and they do not rate the tools.
The quick reference is not shown in the report; read it in the file. The bundled `tokenreach/tools.toml` has the
quick reference for its three tools (RTK, Caveman, claude-token-efficient) as a sample.

- Price: 2 USD, or 5 USD with the updates of the file published in the 12 months after purchase. One-time payment.
- Full refund on request within 14 days.
- Sold through Creem (the seller of record). Buy page: https://tokenreach.fognoc.com/
- The free tool works without it.

## What stays on your machine

- No network access. Nothing is sent anywhere, and no agent is run.
- The output contains only counts, percentages, normalized model ids (unknown ones become `other`), command family
  names and the URLs in the tools data. It does not show message text, command arguments or file paths.
- Errors print only the error type, without paths or a traceback, unless you pass `--debug`.

## Known limits

- Some context trimming (cleared old tool results or thinking) is not recorded in the logs, so re-reads can be counted
  too high.
- The system prompt, tool definitions, attachments and images are not in the logs as text. Their share
  ("fixed-prompt reducers") is a remainder, not measured directly, so any error in the other estimates ends up there.
- RTK coverage is matched on the first words of a Bash command; flags are not checked, so that share is slightly high.
- Models without a price entry are left out of relative cost and counted separately.
- The log format is not documented. Lines with unexpected field types are skipped and counted by reason.

## Files

| File | Role |
|---|---|
| tokenreach/\_\_init\_\_.py | Command line entry point |
| tokenreach/\_\_main\_\_.py | Lets `python -m tokenreach` start the command line |
| tokenreach/logs.py | Reads logs line by line: usage, tool results, re-reads, rate calibration |
| tokenreach/report.py | Builds the report (JSON, short summary, full text) |
| tokenreach/data.py | Loads price ratios and tools data, checks `--data` files |
| tokenreach/tools.toml | Bundled known tools |
| tokenreach/weights.toml | Official price ratios per model, with source URL and check date |
| examples/sample.jsonl | A small made-up session to try the report on |
| skills/tokenreach/SKILL.md | Lets Claude Code run the report and explain it |
| tests/test_tokenreach.py | Tests on small synthetic logs, and the README example |
| tests/test_robustness.py | Tests for malformed records, unreadable files and unexpected errors |
| pyproject.toml | Package, lint (ruff) and test (pytest) settings |
| .github/workflows/release.yml | Publishes to PyPI when a version tag is pushed (no API token stored) |
| LICENSE | MIT license |
| docs/index.html | Project page (static, no external requests) |
| docs/privacy.html | Privacy Policy (static, no external requests) |
| docs/terms.html | Terms of Service for the paid data pack |
| docs/llms.txt | Short plain-text summary for AI agents |
| docs/CNAME | Custom domain for GitHub Pages |
| docs/robots.txt | Tells search engines where the sitemap is |
| docs/sitemap.xml | List of the site pages for search engines |
| docs/dc96e7cdee554066069f150cc3e539f2.txt | IndexNow key file (lets the site notify search engines of changes) |
| docs/ja/index.html | Japanese version of the project page |
| docs/measure-before-token-saver.html | Article: how to measure where your tokens go before installing a token-saving tool |
| docs/ja/measure-before-token-saver.html | Japanese version of the article |
| .claude-plugin/plugin.json | Claude Code plugin manifest (the skill as a plugin) |
| .claude-plugin/marketplace.json | Lets `/plugin install` find the plugin in this repository |
| .gitignore | Files kept out of the repository |
