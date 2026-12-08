/**
 * End to end: spawn the MCP server over stdio, as a host would, against a running reconcile service
 * (RECONCILE_URL, RECONCILE_AGENT_TOKEN), and walk the review queue. CI runs it after `reconcile demo`.
 */
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const url = process.env.RECONCILE_URL ?? "http://localhost:8000";
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [new URL("../src/server.ts", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1")],
  env: { RECONCILE_URL: url, RECONCILE_AGENT_TOKEN: process.env.RECONCILE_AGENT_TOKEN ?? "" },
});
const client = new Client({ name: "e2e", version: "0" });
await client.connect(transport);
const json = (r: unknown) => JSON.parse((r as { content: { text: string }[] }).content[0]!.text);

const queue = json(await client.callTool({ name: "list_review_queue", arguments: {} })) as { utr: string; amount: string }[];
assert.ok(queue.length > 0, "demo data should leave credits in review");
console.log(`review queue: ${queue.length} credits`);

const bad = await client.callTool({ name: "propose_allocation", arguments: { utr: queue[0]!.utr,
  allocations: [{ invoice_id: "INV-1001", amount: "1.00" }], confidence: 0.9, rationale: "deliberately wrong amount" } });
assert.equal(bad.isError, true);
console.log("wrong proposal rejected:", JSON.stringify(json(bad).detail).slice(0, 120));

const flagged = json(await client.callTool({ name: "flag_for_human", arguments: { utr: queue[0]!.utr,
  reason: "e2e test: leaving this for a person" } }));
assert.equal(flagged.status, "left for a person");

const approve = await fetch(`${url}/proposals/${queue[0]!.utr}/approve`, { method: "POST",
  headers: { "Content-Type": "application/json", Authorization: `Bearer ${process.env.RECONCILE_AGENT_TOKEN}` },
  body: JSON.stringify({ by: "agent" }) });
assert.equal(approve.status, 401, "the agent token must not be able to approve");
console.log("agent token cannot approve: 401");
await client.close();
console.log("e2e ok");
