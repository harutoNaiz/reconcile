# One-time Cloud Run setup (not run yet)

Everything below is run by the account owner, once. Nothing here has been executed. Why and what it costs: [docs/DEPLOY.md](../../docs/DEPLOY.md).

Placeholders: set these in your shell first.

```bash
export PROJECT_ID=reconcile-demo-CHANGEME     # globally unique
export REGION=asia-south1
export GH_REPO=harutoNaiz/reconcile
```

## 1. Project, billing, APIs

```bash
gcloud auth login
gcloud projects create "$PROJECT_ID"
gcloud billing accounts list                        # pick the ID
gcloud billing projects link "$PROJECT_ID" --billing-account=XXXXXX-XXXXXX-XXXXXX
gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com
```

## 2. Artifact Registry and the deploy service account

```bash
gcloud artifacts repositories create reconcile --repository-format=docker --location="$REGION"
gcloud iam service-accounts create reconcile-deployer
SA="reconcile-deployer@$PROJECT_ID.iam.gserviceaccount.com"
for role in roles/run.admin roles/artifactregistry.writer roles/iam.serviceAccountUser; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$SA" --role="$role"
done
```

The Cloud Run service runs as the default compute service account; it must read the secrets (step 4).

## 3. Workload Identity Federation bound to this repo only

```bash
gcloud iam workload-identity-pools create github --location=global
gcloud iam workload-identity-pools providers create-oidc github-oidc --location=global \
  --workload-identity-pool=github \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
  --attribute-condition="assertion.repository=='$GH_REPO'"
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
gcloud iam service-accounts add-iam-policy-binding "$SA" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/$GH_REPO"
```

## 4. Secrets (values never touch the repo)

Create a free Neon project first (no card per Neon's pricing page; see DEPLOY.md) and copy its connection string.

```bash
printf '%s' 'postgresql://USER:PASS@HOST/DB?sslmode=require' | gcloud secrets create reconcile-db-url --data-file=-
openssl rand -hex 24 | tr -d '\n' | gcloud secrets create reconcile-admin-token --data-file=-
printf '%s' 'TEST-MODE-RAZORPAY-WEBHOOK-SECRET' | gcloud secrets create reconcile-razorpay-secret --data-file=-
printf '%s' 'TEST-MODE-STRIPE-WEBHOOK-SECRET'   | gcloud secrets create reconcile-stripe-secret --data-file=-
RUNTIME_SA="$PROJECT_NUMBER-compute@developer.gserviceaccount.com"
for s in reconcile-db-url reconcile-admin-token reconcile-razorpay-secret reconcile-stripe-secret; do
  gcloud secrets add-iam-policy-binding "$s" --member="serviceAccount:$RUNTIME_SA" --role=roles/secretmanager.secretAccessor
done
```

Use test-mode webhook secrets only. Fetch the admin token later with `gcloud secrets versions access latest --secret=reconcile-admin-token`.

## 5. Tell GitHub (repository variables, not secrets: they are identifiers)

```bash
gh variable set GCP_PROJECT_ID --repo "$GH_REPO" --body "$PROJECT_ID"
gh variable set GCP_REGION --repo "$GH_REPO" --body "$REGION"
gh variable set GCP_SERVICE_ACCOUNT --repo "$GH_REPO" --body "$SA"
gh variable set GCP_WIF_PROVIDER --repo "$GH_REPO" \
  --body "projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/providers/github-oidc"
```

## 6. Deploy

```bash
gh workflow run deploy-cloudrun.yml --repo "$GH_REPO"
```

Until step 5 is done the workflow fails in its first step with a message saying which variables are missing.
Note: `--allow-unauthenticated` makes the URL public (webhooks must be reachable); writes still need the admin token and each webhook needs a valid signature.
