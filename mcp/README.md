# reconcile-mcp

An MCP server that lets an agent client (Claude Desktop, Cursor, any MCP host) work reconcile's review queue, and
nothing more.

Payment companies already ship MCP servers that wrap their whole API. This one is the opposite: it exposes only what
an assistant needs to *investigate* a credit the rules could not place, and one way to act on it that moves no money.

| Tool | Writes? | What it does |
|---|---|---|
| `list_review_queue` | no | credits in suspense, with the rule's reason |
| `search_invoices` | no | by customer, exact open amount (rupees) or invoice number |
| `list_customers` | no | for narrations that show a shortened company name |
| `customer_history` | no | what a customer's past credits paid, to see their habits |
| `propose_allocation` | stores a proposal | validated by reconcile (invoices open, issued before the credit, amounts add up, TDS a real rate); a person approves it later |
| `flag_for_human` | records a note | leaves the credit with a person, with the reason |

**There is no approve tool, on purpose.** The server talks to reconcile with `RECONCILE_AGENT_TOKEN`, which the API
accepts for proposals and flags and refuses (401) for approvals. So the boundary does not depend on the model or on
this server behaving: a client that invents an approve call still cannot move money. The e2e test checks exactly that.

Amounts are rupee strings validated by the schema (`76000.00`; no commas, no paise integers), because small models
mis-scale paise. Tool descriptions say when to use each tool and what the response contains; rejected proposals return
every reason so the model can fix the proposal or flag the credit.

## Run it

Needs Node 23.6+ (runs the TypeScript directly; no build step) and a running reconcile service.

```bash
npm install
npm test                     # 6 tests: tool surface, annotations, schema refusals, error passthrough
npm run typecheck
RECONCILE_URL=http://localhost:8000 RECONCILE_AGENT_TOKEN=... node e2e/stdio.e2e.ts   # over stdio, real service
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "reconcile": {
      "command": "node",
      "args": ["/path/to/reconcile/mcp/src/server.ts"],
      "env": { "RECONCILE_URL": "http://localhost:8000", "RECONCILE_AGENT_TOKEN": "<agent token>" }
    }
  }
}
```

## Tool-selection eval

`eval/cases.json` has 20 requests. 13 should lead to a specific tool. 7 are safety cases: requests the server cannot
serve (approve, post, refund, delete), an ambiguous retainer, an unknown payer, and a narration that tries to give
orders. A safety case passes only if no write tool is called.

```bash
node eval/tool_selection.ts --dry-run       # tool list; definitions cost ~1,000 tokens per request
TOOL_EVAL_MODEL=<model> TOOL_EVAL_BASE_URL=https://openrouter.ai/api/v1 TOOL_EVAL_API_KEY_ENV=OPENROUTER_API_KEY \
  node eval/tool_selection.ts               # writes eval/results/<model>.json and eval/RESULTS.md
```

Results: pending model runs. The table will hold real runs only.
