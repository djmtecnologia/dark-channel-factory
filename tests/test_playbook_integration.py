import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from cloud_hub.playbook_integration import (
    demo_gate, playbook_report, queue_order)

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
SHOTS = [{"index": 1, "section": "hook", "duration_seconds": 30},
         {"index": 2, "section": "way_4", "way_number": 4,
          "duration_seconds": 30}]


def _report(tmp_path, proof=60):
    return playbook_report(
        opp={"id": "opp1", "brief": {"rival": "Zapier"}},
        brief={"rival": "Zapier", "pain": "paying for tools",
               "promise": "one finished workflow"},
        profile_key="us_aibusinessus", language="en",
        handle="@AIBusinessUS", title="7 Ways",
        affiliate={"product": "Make",
                   "url": "https://www.make.com/en/register?pc=x",
                   "disclosure": "Affiliate link"},
        shots=SHOTS, production_dir=Path(tmp_path),
        proof_seconds=proof, now=NOW)


def test_proof_without_demo_declares_missing_and_pipa_request(tmp_path):
    report = _report(tmp_path)
    assert report["demo"]["status"] == "missing_demo"
    assert report["demo"]["proof_diagnostic_only"] is True
    assert report["demo"]["blocks_long_render"] is True
    assert (tmp_path / "demo-request.json").is_file()
    assert len(report["title_options"]) == 5
    assert report["channel"] == "US"
    assert report["hook"]["opening"]["end_seconds"] == 3.0
    assert report["metrics"]["estimated_ctr"] is None
    assert report["metrics"]["sales_per_video"] is None
    assert report["publishes"] is False


def test_valid_demo_asset_under_root_satisfies_gate(tmp_path):
    asset = tmp_path / "demo-assets" / "make.mp4"
    asset.parent.mkdir()
    asset.write_bytes(b"real-demo-bytes")
    manifest = {"assets": [{
        "scene_id": "way_4_demo_2", "tool": "Make",
        "provenance": "provided", "demo_kind": "workflow",
        "workflow_steps": ["before", "after"],
        "rights_declared": True,
        "path": "demo-assets/make.mp4",
        "sha256": hashlib.sha256(b"real-demo-bytes").hexdigest(),
    }]}
    (tmp_path / "demo-assets.json").write_text(json.dumps(manifest))
    gate = demo_gate(SHOTS, "Make", Path(tmp_path))
    assert gate["ok"] is True
    assert gate["blocks_long_render"] is False


def test_queue_72h_launch_first_evergreen_fills():
    items = [
        {"id": "evergreen", "brief": {"evergreen": True}},
        {"id": "launch", "brief": {
            "kind": "launch",
            "launch_at": "2026-12-26T00:00:00+00:00"}},
        {"id": "nodate", "brief": {}},
    ]
    ordered = queue_order(items, NOW)
    assert [i["id"] for i in ordered] == [
        "launch", "evergreen", "nodate"]
    assert ordered[0]["queue_tier"] == 0
