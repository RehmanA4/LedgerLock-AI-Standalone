"""Render Free startup configuration without weakening the production boundary."""

import os
from pathlib import Path

import pytest

from ledgerlock import serve
from ledgerlock.production import PublicControls

ROOT = Path(__file__).resolve().parents[1]


def test_render_free_uses_only_exact_render_hostname_and_ephemeral_sqlite(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.delenv("LEDGERLOCK_CONTAINER_BOOTSTRAP", raising=False)
    monkeypatch.setenv("LEDGERLOCK_ALLOWED_HOSTS", "")
    monkeypatch.setenv("LEDGERLOCK_ENABLE_LIVE", "0")
    monkeypatch.setenv("LEDGERLOCK_DB", "/var/data/ledgerlock/other.sqlite")
    monkeypatch.setenv("HF_SPACE_HOST", "wrong.hf.space")
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "ledgerlock-ai-free.onrender.com")
    serve._prepare_ephemeral("RENDER_EXTERNAL_HOSTNAME")
    assert os.environ["LEDGERLOCK_DB"] == str(serve.EPHEMERAL_DB)
    assert PublicControls().hosts == ["ledgerlock-ai-free.onrender.com"]
    monkeypatch.setenv("LEDGERLOCK_ALLOWED_HOSTS", "")
    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME")
    serve._prepare_ephemeral("RENDER_EXTERNAL_HOSTNAME")
    with pytest.raises(ValueError, match="exact hostnames"):
        PublicControls()


def test_default_render_blueprint_only_selects_free_compute():
    public = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "plan: free" in public and "runtime: docker" in public
    assert "value: render-free" in public
    assert "- key: LEDGERLOCK_ENABLE_LIVE\n        sync: false" in public
    assert '- key: LEDGERLOCK_ENABLE_PUBLIC_DEMO\n        value: "0"' in public
    assert "healthCheckPath: /readyz" in public
    assert "    disk:" not in public and "databases:" not in public
    persistent = (ROOT / "deploy/render-persistent.yaml").read_text(encoding="utf-8")
    assert "mountPath: /var/data" in persistent and "value: production" in persistent
