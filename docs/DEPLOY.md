# Deploying the reconcile service to a free cloud tier

> **Not deployed yet.** Everything here is prepared configuration. No cloud account has been created, nothing has been
> run against a provider, and no public URL exists. Free-tier terms below were read from the providers' pages on
> 2026-12-20 and change; re-check before relying on them. This is separate from [DEPLOYMENT.md](DEPLOYMENT.md), a
> hypothetical design for a merchant.

## What gets deployed

The container from the [Dockerfile](../Dockerfile), unchanged except that it now listens on `$PORT` (default 8000, so
`docker compose` and CI are unaffected). Configuration is by environment variable:

| Variable | Purpose |
|---|---|
| `RECONCILE_DB` | `postgresql://` URL (a SQLite path if unset; do not use that on a platform with an ephemeral disk) |
| `RECONCILE_ADMIN_TOKEN` | bearer token for writes; writes are refused if unset |
| `RAZORPAY_WEBHOOK_SECRET`, `STRIPE_WEBHOOK_SECRET` | each webhook is off until its secret is set (test mode only) |
| `RECONCILE_AGENT_TOKEN` | optional, proposals only |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | optional; tracing is off without it |

Health check: `GET /health` returns `{"ok": true}`.

## Options compared

| | A. Cloud Run + Neon (preferred) | B. Render blueprint (fallback) |
|---|---|---|
| Files | [deploy-cloudrun.yml](../.github/workflows/deploy-cloudrun.yml), [SETUP.md](../deploy/cloudrun/SETUP.md) | [render.yaml](../render.yaml) |
| Cost expected | $0 inside free tier | $0 |
| Card | Likely a GCP billing account (see caveat) ; Neon: not stated on its plans page | Not stated as required for free instances |
| Cold start | scale to zero, container start on first request; Neon compute also wakes | about 1 minute after 15 min idle |
| Postgres | Neon Free: 1 GB per project, suspends after 5 min idle | Render Free: 1 GB, **expires 30 days after creation** |
| Relevance | GCP, IAM, Workload Identity Federation, Secret Manager, Artifact Registry | less cloud surface |

Quoted terms (fetched 2026-12-20):

- Cloud Run pricing, request-based billing free tier: "first 180,000 vCPU-seconds free", "first 360,000 GiB-seconds free",
  "2 million requests free"; "free tier usage is aggregated across projects by billing account and resets every month; you
  are billed only for usage past the free tier." <https://cloud.google.com/run/pricing>
- Cloud Run container contract: "injects the `PORT` environment variable"; the container should bind `0.0.0.0`; "your
  instances must listen for requests within 4 minutes after being started." <https://docs.cloud.google.com/run/docs/container-contract>
- **Billing caveat.** The pricing and quickstart pages I read do not say whether a billing account is required. My
  understanding (not confirmed from those pages) is that Cloud Run needs a billing-enabled project, so assume a card is
  needed even though usage should stay at $0. Free-tier usage is billed past the allowance, so set a budget alert (SETUP.md does not do this; do it in the console).
- Neon Free plan: "1 GB/project", "100 CU-hours per project each month", computes suspend after "5 min inactivity; cannot
  disable". The page does not say a card is required for Free. <https://neon.com/docs/introduction/plans>
- Render Free: "Render spins down a Free web service that goes 15 minutes without receiving any inbound traffic"; "750 Free
  instance hours" per workspace per month; "Free Render Postgres databases expire 30 days after creation" (14-day grace
  before deletion); "fixed storage capacity of 1 GB". Without a payment method, bandwidth overage suspends Free services
  for the month. <https://render.com/docs/free>

Consequence for webhooks: a gateway that delivers to a sleeping service sees a slow first response. Delivery is
at-least-once and the handler is idempotent ([chaos table](../README.md)), so a retry is safe, but this is a demo
deployment, not production.

## Steps, option A (Cloud Run + Neon)

1. Create a free Neon project, copy its connection string (needs `sslmode=require`).
2. Run [deploy/cloudrun/SETUP.md](../deploy/cloudrun/SETUP.md) once (project, billing link, APIs, Artifact Registry,
   deploy service account, Workload Identity Federation bound to `harutoNaiz/reconcile`, four Secret Manager secrets,
   four repository variables).
3. `gh workflow run deploy-cloudrun.yml`. It is `workflow_dispatch` only and fails in its first step, naming the missing
   variables, if setup was skipped. It builds, pushes, deploys with `--min-instances 0` and curls `/health`.

## Steps, option B (Render)

1. In the Render dashboard: New, Blueprint, pick this repo. It reads [render.yaml](../render.yaml) (Docker web service
   plus free Postgres wired to `RECONCILE_DB`).
2. Enter `RECONCILE_ADMIN_TOKEN` and the two test-mode webhook secrets when prompted (`sync: false`, so they are never in git).

## Verify

```bash
URL=https://<service-url>
curl -fsS $URL/health                                   # {"ok":true}; the first call may take seconds (cold start)
curl -fsS -X POST -H "Authorization: Bearer $RECONCILE_ADMIN_TOKEN" $URL/runs
curl -fsS $URL/runs
RECONCILE_URL=$URL RAZORPAY_WEBHOOK_SECRET=<same secret> python scripts/post_test_webhook.py
```

The last command (run from a checkout with `pip install .`) sends a signed test-mode event, a duplicate, and a
badly-signed copy. Expect 200 for the first, 200 with a duplicate outcome, then 401.

## Tear down

- Cloud Run: `gcloud run services delete reconcile --region $REGION`; `gcloud projects delete $PROJECT_ID` removes
  everything including secrets and the registry (the quickest way to stop all billing).
- Neon: delete the project in its console. Render: delete the blueprint's service and database.

## Not done

No deployment, no uptime or latency numbers, no cost figures from a real bill. Once it is deployed, this section should be
replaced by the URL and what was observed.
