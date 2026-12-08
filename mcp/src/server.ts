/**
 * MCP server for reconcile: lets an agent client (Claude Desktop, Cursor, any MCP host) work the review queue.
 *
 * Deliberately narrow. Four read tools and two that write, and neither write moves money:
 *   propose_allocation  stores a proposal; a person approves it in reconcile, outside MCP
 *   flag_for_human      records why the agent is leaving a credit alone
 * There is no approve tool. The server talks to the reconcile API with an *agent* token, which the API refuses
 * for approvals, so even a client that invents an approve call gets a 401.
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import type { Api } from "./api.ts";
import { HttpApi } from "./api.ts";

const amount = z.string().regex(/^\d+(\.\d{1,2})?$/, "rupees with at most two decimals, no commas, e.g. 76000.00");

type ToolResult = { content: { type: "text"; text: string }[]; isError?: boolean };

function ok(data: unknown): ToolResult {
  return { content: [{ type: "text", text: JSON.stringify(data, null, 2) }] };
}

function fail(message: string, detail?: unknown): ToolResult {
  return { content: [{ type: "text", text: JSON.stringify({ error: message, detail }, null, 2) }], isError: true };
}

async function guarded(fn: () => Promise<unknown>): Promise<ToolResult> {
  try {
    return ok(await fn());
  } catch (e) {
    const err = e as { status?: number; detail?: unknown; message?: string };
    return fail(err.message ?? String(e), err.detail);
  }
}

export function createServer(api: Api): McpServer {
  const server = new McpServer({ name: "reconcile", version: "0.1.0" });
  const readOnly = { readOnlyHint: true, destructiveHint: false, openWorldHint: false };

  server.registerTool("list_review_queue", {
    title: "List credits waiting for review",
    description:
      "Bank credits the rules engine could not place, oldest first, each with the rule's reason. Start here. " +
      "Amounts are rupees. Each item's `utr` is the id the other tools need.",
    inputSchema: {},
    annotations: readOnly,
  }, () => guarded(() => api.reviewQueue()));

  server.registerTool("search_invoices", {
    title: "Search open invoices",
    description:
      "Find invoices by customer name (or part of it), exact open amount in rupees, or invoice number digits. " +
      "Returns at most 20, oldest first, with amount, open balance and issue date. Paid invoices are hidden " +
      "unless include_paid is true. Use it to check whether a credit's amount matches something open.",
    inputSchema: {
      customer: z.string().optional().describe("customer name or part of it, case-insensitive"),
      amount: amount.optional().describe("exact OPEN amount in rupees, e.g. '76000.00'"),
      ref: z.string().optional().describe("invoice number or its digits, e.g. 'INV-1120' or '1120'"),
      include_paid: z.boolean().optional().describe("also return fully paid invoices"),
    },
    annotations: readOnly,
  }, (args) => guarded(() => api.searchInvoices(args)));

  server.registerTool("list_customers", {
    title: "List customers",
    description:
      "Every customer name on the books. Use it when a narration shows a shortened or different company name " +
      "(for example 'KAVERI TEX PVT LTD') to find the customer it most likely is.",
    inputSchema: {},
    annotations: readOnly,
  }, () => guarded(() => api.customers()));

  server.registerTool("customer_history", {
    title: "A customer's past payments",
    description:
      "Credits already settled for one customer: which invoice each paid and when. Use it to see habits, " +
      "for example whether they pay the oldest invoice first or name the month they are paying.",
    inputSchema: { customer: z.string().describe("exact customer name, as list_customers returns it") },
    annotations: readOnly,
  }, ({ customer }) => guarded(() => api.customerHistory(customer)));

  server.registerTool("propose_allocation", {
    title: "Propose how a credit settles invoices",
    description:
      "Store a proposal for ONE credit in the review queue. It moves no money: a person approves it in reconcile " +
      "before anything is posted. Allocation amounts plus any TDS withheld must equal the credit exactly. " +
      "Only propose when the evidence points to one answer; otherwise call flag_for_human. If the proposal is " +
      "rejected, the response lists every reason (invoice not open, issued after the credit, amounts don't add up).",
    inputSchema: {
      utr: z.string().describe("the credit's utr from list_review_queue"),
      allocations: z.array(z.object({
        invoice_id: z.string().describe("e.g. INV-1120"),
        amount: amount.describe("rupees this credit settles on that invoice"),
      })).min(1),
      tds: amount.optional().describe("rupees the customer withheld as TDS, if the credit is short by 1, 2 or 10 %"),
      confidence: z.number().min(0).max(1).describe("0-1; below 0.8 the proposal is stored only as a hint"),
      rationale: z.string().min(10).describe("the evidence, in a sentence or two, for the person approving it"),
    },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  }, ({ utr, ...proposal }) => guarded(() => api.propose(utr, { ...proposal, source: "mcp" })));

  server.registerTool("flag_for_human", {
    title: "Leave a credit for a person",
    description:
      "Record why this credit should stay with a person: two or more answers still fit, the payer is unknown, " +
      "or it looks like an overpayment. This is a good outcome, not a failure.",
    inputSchema: {
      utr: z.string().describe("the credit's utr from list_review_queue"),
      reason: z.string().min(10).describe("what you found and what a person should check"),
    },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  }, ({ utr, reason }) => guarded(() => api.flag(utr, reason)));

  return server;
}

// Run as a stdio server when executed directly. stdout belongs to the protocol: log to stderr only.
if (import.meta.main) {
  const api = new HttpApi(process.env.RECONCILE_URL ?? "http://localhost:8000", process.env.RECONCILE_AGENT_TOKEN ?? "");
  await createServer(api).connect(new StdioServerTransport());
  console.error("reconcile MCP server on stdio ->", api.baseUrl);
}
