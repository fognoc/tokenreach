---
name: tokenreach
description: Estimate, from the user's local Claude Code logs, how large the part each kind of token-saving tool reaches is (shell output, model output, file reads, tool results). Use when the user is considering a token-saving tool, or asks about their token usage, costs or usage limits.
---

# tokenreach

## When to use

- The user is about to install or compare a token-saving tool (output compressors, shell-output filters, rule packs,
  MCP code-search servers) and wants to know whether it is worth it for their own usage.
- The user asks where their tokens or costs go, or why they reach usage limits.

## Run

```
uvx --from git+https://github.com/fognoc/tokenreach tokenreach report           # summary of the last 30 days
uvx --from git+https://github.com/fognoc/tokenreach tokenreach report --full    # every breakdown, known tools
uvx --from git+https://github.com/fognoc/tokenreach tokenreach report --json    # numbers for further work
```

## How to report the results

- Say that the shares are estimates of the part each kind of tool reaches directly, not forecasts of savings.
- Say that the "fixed-prompt reducers" share is a remainder, not measured directly.
- Use the "Share of cost" column to compare kinds of tools.
- Do not multiply a share by a vendor claim or a third-party measurement to predict savings; the report does not
  support that, and the measurements come from other workloads.
- Mention the notes the report prints (for example, few records or a default conversion rate).
- Present the numbers neutrally. Do not recommend or promote a particular tool; leave the decision to the user.

## Privacy

The tool reads local log files only and makes no network connections. Its output contains counts, percentages,
model ids and command family names, but not message text, command arguments or file paths.
