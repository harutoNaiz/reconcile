"""Pick the models for the LLM evals from OpenRouter's live model list, instead of ids remembered from somewhere.

  small     open-weight, tool calling, 7-9B total parameters, paid (free tiers are rate-limited), cheapest
  frontier  from anthropic/, openai/ or google/, tool calling, $1-10 per 1M prompt tokens (rules out mini tiers and
            ultra-priced variants), not a preview, newest release

Writes evals/model_selection.json (ids, prices, the rule, runner-ups) and prints `MODELS=... PRICES=...` for
scripts/llm_evals.sh. The list endpoint is public; no key is sent.
"""
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = "https://openrouter.ai/api/v1/models"
OUT = Path(__file__).resolve().parent.parent / "evals" / "model_selection.json"
FRONTIER_PROVIDERS = ("anthropic/", "openai/", "google/")


def params_b(m: dict):
    """Total parameters in billions from the id/name ('llama-3.1-8b' -> 8). '30b-a3b' -> 30: a3b is the active count."""
    text = f"{m['id']} {m.get('name', '')} {m.get('hugging_face_id') or ''}".lower()
    for g in re.finditer(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)b\b", text):
        return float(g.group(1))
    return None


def per_million(m: dict, k: str) -> float:
    return float(m["pricing"].get(k) or 0) * 1e6


def usable(m: dict) -> bool:
    return ("tools" in (m.get("supported_parameters") or []) and not m.get("expiration_date")
            and ":" not in m["id"] and not m["id"].startswith("stealth/")  # no :free/:batch/... variants
            and not re.search(r"preview|exp\b|-exp-|beta", m["id"]))


def pick(models: list) -> dict:
    small = sorted((m for m in models if usable(m) and m.get("is_open_weight") and (p := params_b(m)) and 7 <= p <= 9
                    and per_million(m, "prompt") > 0),
                   key=lambda m: per_million(m, "prompt") + per_million(m, "completion"))
    frontier = sorted((m for m in models if usable(m) and m["id"].startswith(FRONTIER_PROVIDERS)
                       and 1 <= per_million(m, "prompt") <= 10),
                      key=lambda m: -m.get("created", 0))
    if not small or not frontier:
        sys.exit("no model fits the rule; set MODELS by hand")

    def card(m):
        return {"id": m["id"], "usd_per_m_in": round(per_million(m, "prompt"), 4),
                "usd_per_m_out": round(per_million(m, "completion"), 4),
                "released": datetime.fromtimestamp(m.get("created", 0), timezone.utc).date().isoformat()}
    return {"fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": URL,
            "rule": __doc__.split("\n\n")[1].strip(),
            "small": card(small[0]), "frontier": card(frontier[0]),
            "runner_ups": {"small": [card(m) for m in small[1:4]], "frontier": [card(m) for m in frontier[1:4]]}}


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else None  # a saved copy of the list, for tests and offline use
    data = json.loads(Path(src).read_text(encoding="utf-8") if src else urllib.request.urlopen(URL, timeout=30).read())
    sel = pick(data["data"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(sel, indent=2) + "\n", encoding="utf-8")
    s, f = sel["small"], sel["frontier"]
    print(f"# small: {s['id']} (${s['usd_per_m_in']}/${s['usd_per_m_out']} per 1M); "
          f"frontier: {f['id']} (${f['usd_per_m_in']}/${f['usd_per_m_out']} per 1M)", file=sys.stderr)
    print(f'MODELS="{s["id"]} {f["id"]}" PRICES="{s["usd_per_m_in"]} {s["usd_per_m_out"]} '
          f'{f["usd_per_m_in"]} {f["usd_per_m_out"]}"')


if __name__ == "__main__":
    main()
