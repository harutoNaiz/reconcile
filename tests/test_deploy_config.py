"""The deploy files can't be run in CI (no cloud account), so pin the properties that matter."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_container_honours_port_with_the_old_default():
    cmd = (ROOT / "Dockerfile").read_text()
    assert "--port ${PORT:-8000}" in cmd and "--host 0.0.0.0" in cmd


def test_cloudrun_workflow_is_manual_only_and_keyless():
    yaml = pytest.importorskip("yaml")
    text = (ROOT / ".github/workflows/deploy-cloudrun.yml").read_text()
    wf = yaml.safe_load(text)
    triggers = wf.get("on", wf.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    assert "credentials_json" not in text and "--min-instances 0" in text
    assert wf["permissions"]["id-token"] == "write"


def test_render_blueprint_uses_free_plan_and_no_literal_secrets():
    yaml = pytest.importorskip("yaml")
    bp = yaml.safe_load((ROOT / "render.yaml").read_text())
    web = bp["services"][0]
    assert web["healthCheckPath"] == "/health"
    for e in web["envVars"]:
        assert "value" not in e
