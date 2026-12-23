"""Runs the real Actor entry point with the Apify SDK in local-storage mode (no platform, no network)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("apify")
ROOT = Path(__file__).resolve().parent.parent


def run_actor(tmp_path, actor_input):
    storage = tmp_path / "storage"
    (storage / "key_value_stores" / "default").mkdir(parents=True)
    if actor_input is not None:
        (storage / "key_value_stores" / "default" / "INPUT.json").write_text(json.dumps(actor_input))
    env = {k: v for k, v in os.environ.items() if not k.startswith("APIFY_") and not k.startswith("ACTOR_")}
    env["APIFY_LOCAL_STORAGE_DIR"] = str(storage)
    p = subprocess.run([sys.executable, "-m", "src"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    items = []
    for f in sorted((storage / "datasets" / "default").glob("[0-9]*.json")):
        items.append(json.loads(f.read_text()))
    summary_file = storage / "key_value_stores" / "default" / "SUMMARY"
    summary = json.loads(summary_file.read_text()) if summary_file.exists() else None
    return p, items, summary


def test_empty_input_exit_zero_and_demo_dataset(tmp_path):
    p, items, summary = run_actor(tmp_path, {})
    assert p.returncode == 0, p.stderr[-800:]
    assert len(items) == 3 and all(i["isDemo"] for i in items)
    assert summary["rows"] == 3 and summary["seconds"] < 30


def test_no_input_file_at_all_still_succeeds(tmp_path):
    p, items, _ = run_actor(tmp_path, None)
    assert p.returncode == 0 and len(items) == 3


def test_audit_without_authorization_exit_zero_with_error_row(tmp_path):
    p, items, _ = run_actor(tmp_path, {"mode": "audit", "urls": ["https://booking.eu.guestline.app/X/"]})
    assert p.returncode == 0
    assert len(items) == 1 and items[0]["errorCode"] == "AUTHORIZATION_REQUIRED"


def test_audit_unsupported_and_invalid_urls_no_network(tmp_path):
    p, items, summary = run_actor(tmp_path, {"mode": "audit", "authorizedSelfAudit": True,
                                             "urls": ["https://be.synxis.com/?Hotel=1", "nonsense url", "http://127.0.0.1/"]})
    assert p.returncode == 0
    assert sorted(i["errorCode"] for i in items) == ["INVALID_URL", "UNSUPPORTED_ENGINE", "URL_NOT_ALLOWED"]
    assert summary["rows"] == 3
