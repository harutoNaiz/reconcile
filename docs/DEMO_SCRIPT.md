# 90-second demo: recording script

For a screen recording (Loom or OBS). Record at 1080p, terminal font 16+, browser zoom 125 %. Rehearse once.

**Setup before recording:** `python -m reconcile demo` (fresh data), the service running with an admin and an agent
token, Claude Desktop configured with the MCP server (see `mcp/README.md`), and a browser tab on `localhost:8000`.

| Time | Screen | Say (roughly) |
|---|---|---|
| 0:00-0:10 | README results table | "This is reconcile. It matches bank credits to invoices. The rule I built it on: a wrong match is worse than no match." |
| 0:10-0:25 | Terminal: `python -m reconcile demo` output | "Rules place about 85 % of credits, with zero wrong across seven seeds. The rest go to a review queue, each with a reason." |
| 0:25-0:55 | Claude Desktop: "Work the review queue. Start with the oldest credit." | "Claude gets six tools through MCP. It can search and propose, nothing more. Here it finds the retainer month named in the narration and proposes that invoice." Show it flag an unknown payer. |
| 0:55-1:05 | Claude Desktop: "Approve it." | "There is no approve tool, and the agent's token is refused by the API anyway. A person approves." |
| 1:05-1:20 | Browser: `/` page, then terminal `reconcile approve <utr> --by tushar` | "I approve, it re-checks against the current books and posts. The audit chain records who." |
| 1:20-1:30 | README chaos table | "Webhooks from the gateway are delivered at least once. Duplicates, crashes, replays: the books come out the same every time. Code and evals are on GitHub." |

Do not show real names, emails or keys on screen. All data in the demo is synthetic.
