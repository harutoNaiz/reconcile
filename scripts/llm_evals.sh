#!/usr/bin/env bash
# Every LLM-dependent eval in one go, against a hosted OpenAI-compatible endpoint.
# The key stays in your environment; this script only passes the variable's NAME.
#
#   export OPENROUTER_API_KEY=...            # in your shell, never in a file
#   bash scripts/llm_evals.sh                 # picks a small and a frontier model from OpenRouter's live list
#
# To choose yourself: MODELS="<id> <id>" PRICES="<in> <out> <in> <out>" (USD per 1M tokens) bash scripts/llm_evals.sh
set -euo pipefail
cd "$(dirname "$0")/.."
BASE_URL="${BASE_URL:-https://openrouter.ai/api/v1}"
KEY_ENV="${KEY_ENV:-OPENROUTER_API_KEY}"
[ -n "${!KEY_ENV:-}" ] || { echo "set $KEY_ENV in your environment first" >&2; exit 1; }
if [ -z "${MODELS:-}" ]; then
  eval "$(python scripts/pick_models.py)"   # sets MODELS and PRICES, writes evals/model_selection.json
fi
read -r -a prices <<< "${PRICES:-}"
i=0
for m in $MODELS; do
  pin="${prices[$((2*i))]:-0}"; pout="${prices[$((2*i+1))]:-0}"; i=$((i+1))
  for set in "" "--heldout"; do
    python -m reconcile eval --model "$m" --base-url "$BASE_URL" --api-key-env "$KEY_ENV" \
      --usd-in "$pin" --usd-out "$pout" --seeds 1 2 3 4 5 $set
  done
  python -m reconcile onboard-eval --model "$m" --base-url "$BASE_URL" --api-key-env "$KEY_ENV" \
    --usd-in "$pin" --usd-out "$pout"
  (cd mcp && TOOL_EVAL_MODEL="$m" TOOL_EVAL_BASE_URL="$BASE_URL" TOOL_EVAL_API_KEY_ENV="$KEY_ENV" node eval/tool_selection.ts)
done
python -m reconcile eval-report > /dev/null
echo "Done: evals/RESULTS.md, evals/ONBOARDING.md and mcp/eval/RESULTS.md. Read the wrong proposals before publishing anything."
