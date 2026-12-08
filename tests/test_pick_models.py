import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("pick_models", Path(__file__).parent.parent / "scripts" / "pick_models.py")
pm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pm)


def m(id_, inp, out, created=0, tools=True, open_weight=True, **kw):
    return {"id": id_, "name": id_, "created": created, "is_open_weight": open_weight,
            "pricing": {"prompt": str(inp / 1e6), "completion": str(out / 1e6)},
            "supported_parameters": ["tools"] if tools else [], **kw}


def test_params_parsing():
    assert pm.params_b({"id": "meta-llama/llama-3.1-8b-instruct"}) == 8
    assert pm.params_b({"id": "qwen/qwen3-30b-a3b"}) == 30
    assert pm.params_b({"id": "openai/gpt-x"}) is None


def test_pick_rules():
    models = [
        m("a/cheap-8b", 0.05, 0.08), m("a/cheap-8b:free", 0, 0), m("b/notools-8b", 0.01, 0.01, tools=False),
        m("c/big-70b", 0.02, 0.02), m("d/x-7b", 0.06, 0.1), m("e/closed-8b", 0.01, 0.01, open_weight=False),
        m("anthropic/old", 3, 15, created=1), m("openai/new", 2, 8, created=9), m("openai/new-mini", 0.2, 0.8, created=10),
        m("google/next-preview", 2, 8, created=11), m("openai/new:batch", 1, 4, created=12),
        m("google/expiring", 2, 8, created=13, expiration_date="2027-01-01"),
    ]
    sel = pm.pick(models)
    assert sel["small"]["id"] == "a/cheap-8b"
    assert sel["frontier"]["id"] == "openai/new"
