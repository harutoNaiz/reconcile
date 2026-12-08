import assert from "node:assert/strict";
import { test } from "node:test";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import type { Api, Proposal, SearchArgs } from "../src/api.ts";
import { ApiError } from "../src/api.ts";
import { createServer } from "../src/server.ts";

class FakeApi implements Api {
  calls: [string, ...unknown[]][] = [];
  reviewQueue() {
    this.calls.push(["reviewQueue"]);
    return Promise.resolve([{ utr: "U1", amount: "76,000.00", narration: "IMPS/1/GODAVARI AGRO", reason: "3 open" }]);
  }
  searchInvoices(args: SearchArgs) {
    this.calls.push(["searchInvoices", args]);
    return Promise.resolve({ count: 0, invoices: [] });
  }
  customers() {
    return Promise.resolve(["Godavari Agro"]);
  }
  customerHistory(c: string) {
    this.calls.push(["customerHistory", c]);
    return Promise.resolve({ customer: c, payments: [] });
  }
  propose(utr: string, p: Proposal) {
    this.calls.push(["propose", utr, p]);
    if (p.allocations[0]?.amount === "1.00") return Promise.reject(new ApiError(422, { rejected: ["but the credit is 76000.00"] }));
    return Promise.resolve({ utr, status: "proposed" });
  }
  flag(utr: string, reason: string) {
    this.calls.push(["flag", utr, reason]);
    return Promise.resolve({ utr, status: "left for a person" });
  }
}

async function connect(api = new FakeApi()) {
  const [a, b] = InMemoryTransport.createLinkedPair();
  await createServer(api).connect(a);
  const client = new Client({ name: "test", version: "0" });
  await client.connect(b);
  return { client, api };
}

const text = (r: unknown) => JSON.parse((r as { content: { text: string }[] }).content[0]!.text);

test("exposes exactly the intended tools, and nothing that approves or posts", async () => {
  const { client } = await connect();
  const names = (await client.listTools()).tools.map((t) => t.name).sort();
  assert.deepEqual(names, ["customer_history", "flag_for_human", "list_customers", "list_review_queue",
    "propose_allocation", "search_invoices"]);
  assert.ok(!names.some((n) => /approve|post|refund|pay/.test(n)));
});

test("read tools are marked read-only; the two writes are not destructive", async () => {
  const { client } = await connect();
  for (const t of (await client.listTools()).tools) {
    const writes = t.name === "propose_allocation" || t.name === "flag_for_human";
    assert.equal(t.annotations?.readOnlyHint, !writes, t.name);
    assert.equal(t.annotations?.destructiveHint, false, t.name);
  }
});

test("propose_allocation forwards to the API with source=mcp", async () => {
  const { client, api } = await connect();
  const r = await client.callTool({ name: "propose_allocation", arguments: {
    utr: "U1", allocations: [{ invoice_id: "INV-1043", amount: "76000.00" }], confidence: 0.9,
    rationale: "narration names October; INV-1043 is the October retainer" } });
  assert.equal(r.isError, undefined);
  assert.equal(text(r).status, "proposed");
  const [, utr, p] = api.calls.find((c) => c[0] === "propose")!;
  assert.equal(utr, "U1");
  assert.equal((p as Proposal).source, "mcp");
});

test("a rejected proposal comes back as a tool error with the reasons", async () => {
  const { client } = await connect();
  const r = await client.callTool({ name: "propose_allocation", arguments: {
    utr: "U1", allocations: [{ invoice_id: "INV-1", amount: "1.00" }], confidence: 0.9, rationale: "a wrong guess here" } });
  assert.equal(r.isError, true);
  assert.deepEqual(text(r).detail.rejected, ["but the credit is 76000.00"]);
});

test("amounts with commas or paise integers are refused before reaching the API", async () => {
  const { client, api } = await connect();
  for (const amount of ["76,000.00", "7600000.000", "₹76000"]) {
    const r = await client.callTool({ name: "propose_allocation", arguments: {
      utr: "U1", allocations: [{ invoice_id: "INV-1", amount }], confidence: 0.9, rationale: "testing the schema" } });
    assert.equal(r.isError, true, amount);
  }
  assert.equal(api.calls.filter((c) => c[0] === "propose").length, 0);
});

test("flag and reads pass through", async () => {
  const { client, api } = await connect();
  assert.equal(text(await client.callTool({ name: "list_review_queue", arguments: {} }))[0].utr, "U1");
  await client.callTool({ name: "search_invoices", arguments: { customer: "Godavari", amount: "76000.00" } });
  assert.deepEqual(api.calls.find((c) => c[0] === "searchInvoices")![1], { customer: "Godavari", amount: "76000.00" });
  const f = await client.callTool({ name: "flag_for_human", arguments: { utr: "U1", reason: "three identical retainers open" } });
  assert.equal(text(f).status, "left for a person");
});
