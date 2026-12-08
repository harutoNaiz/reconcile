/** The slice of the reconcile HTTP API the MCP server uses. An interface, so tests can swap in a fake. */

export interface Proposal {
  allocations: { invoice_id: string; amount: string }[];
  tds?: string | undefined;
  confidence: number;
  rationale: string;
  source: string;
}

export interface SearchArgs {
  customer?: string | undefined;
  amount?: string | undefined;
  ref?: string | undefined;
  include_paid?: boolean | undefined;
}

export interface Api {
  reviewQueue(): Promise<unknown>;
  searchInvoices(args: SearchArgs): Promise<unknown>;
  customers(): Promise<unknown>;
  customerHistory(customer: string): Promise<unknown>;
  propose(utr: string, p: Proposal): Promise<unknown>;
  flag(utr: string, reason: string): Promise<unknown>;
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(status === 422 ? "rejected by reconcile's checks; fix the proposal or flag the credit" : `reconcile API ${status}`);
    this.status = status;
    this.detail = detail;
  }
}

export class HttpApi implements Api {
  baseUrl: string;
  private token: string;

  constructor(baseUrl: string, agentToken: string) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.token = agentToken;
  }

  private async call(method: string, path: string, body?: unknown): Promise<unknown> {
    const res = await fetch(this.baseUrl + path, {
      method,
      headers: { "Content-Type": "application/json", ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    const data: unknown = await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(res.status, (data as { detail?: unknown } | null)?.detail ?? data);
    return data;
  }

  reviewQueue() {
    return this.call("GET", "/review-queue");
  }

  searchInvoices(args: SearchArgs) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(args)) if (v !== undefined) q.set(k, String(v));
    return this.call("GET", `/invoices?${q}`);
  }

  customers() {
    return this.call("GET", "/customers");
  }

  customerHistory(customer: string) {
    return this.call("GET", `/customers/${encodeURIComponent(customer)}/history`);
  }

  propose(utr: string, p: Proposal) {
    return this.call("POST", `/review-queue/${encodeURIComponent(utr)}/proposal`, p);
  }

  flag(utr: string, reason: string) {
    return this.call("POST", `/review-queue/${encodeURIComponent(utr)}/flag`, { reason, source: "mcp" });
  }
}
