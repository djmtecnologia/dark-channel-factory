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


def test_no_tool_or_no_way4_never_ok_by_zero_checked(tmp_path):
    assert demo_gate(SHOTS, "", Path(tmp_path))["ok"] is False
    assert demo_gate(SHOTS[:1], "Make", Path(tmp_path))["ok"] is False
    graphic = [{"index": 2, "section": "way_4", "way_number": 4,
                "kind": "graphic", "duration_seconds": 30}]
    assert demo_gate(graphic, "Make", Path(tmp_path))["ok"] is False


def test_dry_run_request_not_written_declared(tmp_path):
    gate = demo_gate(SHOTS, "Make", Path(tmp_path),
                     write_request=False)
    assert gate["pipa_request"]["status"] == "not_written_dry_run"
    assert gate["pipa_request"]["request_json"] is None
    assert not (tmp_path / "demo-request.json").exists()


def test_real_brief_long_angle_does_not_crash(tmp_path):
    report = playbook_report(
        opp={"id": "x"}, brief={
            "rival": "Make", "angle": " ".join(["palavra"] * 30),
            "promise": "resultado financeiro"},
        profile_key="us_aibusinessus", language="en", handle="",
        title="7 Ways", affiliate={"product": "Make"},
        shots=SHOTS, production_dir=Path(tmp_path),
        proof_seconds=15, now=NOW)
    assert report["title_options"] == []  # rival == ferramenta
    assert report["hook_valid"]["ok"] is True  # hook BoFu gerado
    assert report["demo"]["ok"] is False


def test_apply_demo_assets_injects_way4(tmp_path):
    from cloud_hub.playbook_integration import apply_demo_assets
    asset = tmp_path / "demo-assets" / "make.mp4"
    asset.parent.mkdir(); asset.write_bytes(b"real-demo-bytes")
    manifest = {"assets": [{
        "scene_id": "way_4_demo_2", "tool": "Make",
        "provenance": "provided", "demo_kind": "workflow",
        "workflow_steps": ["before", "after"],
        "rights_declared": True, "path": "demo-assets/make.mp4",
        "sha256": hashlib.sha256(b"real-demo-bytes").hexdigest()}]}
    (tmp_path / "demo-assets.json").write_text(json.dumps(manifest))
    gate = demo_gate(SHOTS, "Make", Path(tmp_path))
    shots = [dict(s) for s in SHOTS]
    applied = apply_demo_assets(shots, gate, Path(tmp_path))
    assert applied[2]["source"] == "demo_real"
    assert applied[2]["local_path"].endswith("make.mp4")
    assert shots[1]["demo_asset"]["sha256"] == applied[2]["sha256"]


def test_queue_generic_dates_do_not_promote():
    items = [
        {"id": "a", "brief": {"category": "make_money",
                              "updated_at": "2026-12-26T00:00:00+00:00",
                              "published_at": "2026-12-26T00:00:00+00:00"}},
        {"id": "b", "brief": {}},
    ]
    ordered = queue_order(items, NOW)
    assert [i["id"] for i in ordered] == ["a", "b"]
    assert ordered[0]["queue_tier"] == 3


def test_demo_tool_derived_from_affiliate_product_name_make(tmp_path):
    # Formato real do pipeline (_affiliate): product_name, nao product.
    report = playbook_report(
        opp={"id": "opp1"}, brief={"rival": "Zapier"},
        profile_key="us_aibusinessus", language="en",
        handle="@AIBusinessUS", title="7 Ways",
        affiliate={"status": "product_configured",
                   "product_name": "Make",
                   "url": "https://www.make.com/en/register?pc=x",
                   "disclosure": "Affiliate link"},
        shots=SHOTS, production_dir=Path(tmp_path),
        proof_seconds=60, now=NOW)
    assert report["demo"]["tool"] == "Make"
    request = json.loads(
        (tmp_path / "demo-request.json").read_text())
    assert request["tool"] == "Make"
    assert request["requests"][0]["tool"] == "Make"
    assert request["requests"][0]["scene_id"] == "way_4_demo_2"
    assert "Ferramenta: Make" in (
        tmp_path / "demo-request.md").read_text()
    assert len(report["title_options"]) == 5


def test_demo_tool_from_opportunity_config_and_absent_not_invented(tmp_path):
    from cloud_hub.playbook_integration import derive_demo_tool
    assert derive_demo_tool({}, {"affiliate_product": "Make"}) == "Make"
    assert derive_demo_tool({"product_name": None}, {}, {}) == ""
    assert derive_demo_tool({"product": "SEU_LINK_MAKE"}) == ""
    report = playbook_report(
        opp={"id": "opp1"}, brief={},
        profile_key="us_aibusinessus", language="en", handle="",
        title="7 Ways", affiliate={"status": "affiliate_pending",
                                   "product_name": None},
        shots=SHOTS, production_dir=Path(tmp_path),
        proof_seconds=60, now=NOW)
    assert report["demo"]["tool"] is None
    request = json.loads(
        (tmp_path / "demo-request.json").read_text())
    assert request["tool"] is None


def test_demo_tool_review_no_invention_from_name_placeholder_url():
    from cloud_hub.playbook_integration import derive_demo_tool
    # name generico de oportunidade/brief nao vira ferramenta
    assert derive_demo_tool({}, {"name": "7 Ways to Make Money"}) == ""
    assert derive_demo_tool({}, {}, {"name": "Derik"}) == ""
    # name dentro do afiliado/BoFu shown continua valido
    assert derive_demo_tool({"name": "Make"}) == "Make"
    assert derive_demo_tool(bofu_plan={"products": [
        {"name": "Make", "shown": True}]}) == "Make"
    # shown malformado nao promove produto nao mostrado
    assert derive_demo_tool(bofu_plan={"products": [
        {"name": "Make", "shown": "false"}]}) == ""
    # placeholder/URL nao sao ferramenta
    for bad in ("TODO", "placeholder", "SEU_LINK_MAKE",
                "x SEU_LINK y", "https://www.make.com/register",
                "www.make.com"):
        assert derive_demo_tool({"product_name": bad}) == "", bad


def test_bofu_hook_valid_cost_pending_not_invented(tmp_path):
    report = _report(tmp_path)
    assert report["hook_valid"]["ok"] is True
    checks = report["bofu_checklist"]["checks"]
    assert checks["format_valid"] is True
    assert checks["same_criteria"] is True
    assert checks["worth_and_skip"] is True
    assert checks["localized_disclosure"] is True
    assert checks["cost_source_and_date"] is False
    assert report["bofu_checklist"]["cost_status"] == "pending_evidence"
    assert report["bofu_checklist"]["ok"] is False
    assert report["pattern_interrupts"]


def test_register_demo_assets_hash_and_manifest(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "register_demo_assets",
        Path(__file__).parents[1] / "scripts" / "register_demo_assets.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    demos = tmp_path / "demos"; demos.mkdir()
    (demos / "make.mp4").write_bytes(b"real")
    (tmp_path / "demo-request.json").write_text(json.dumps(
        {"requests": [{"scene_id": "way_4_demo_2"}]}))
    result = mod.register(Path(tmp_path), "Make", rights_declared=True,
                          sanitized=True, steps=["trigger", "review"])
    asset = result["assets"][0]
    assert asset["scene_id"] == "way_4_demo_2"
    assert asset["sha256"] == hashlib.sha256(b"real").hexdigest()
    assert asset["rights_declared"] is True
    assert asset["provenance"] == "provided"
    assert (tmp_path / "demo-assets.json").is_file()


def test_proof_slice_ends_sentence_and_overlay_safe():
    from cloud_hub.manual_dynamic import (
        OVERLAY_BAND, build_manual_script, proof_slice,
        validate_manual_script)
    script = build_manual_script(
        title="Make review", brief={}, affiliate_configured=True,
        affiliate_product="Make")
    assert script["format"] == "bofu_tutorial_v1"
    assert validate_manual_script(
        script, affiliate_configured=True,
        affiliate_product="Make") == []
    hook = script["scenes"][0]["narration"]
    assert "disclosure" not in hook.lower()
    assert len(hook.split()) / 3.15 <= 12
    proof, shots = proof_slice(
        script, [{"index": 1, "duration_seconds": 90}], 60)
    assert proof["proof_ends_sentence_complete"] is True
    assert proof["scenes"][-1]["narration"].rstrip().endswith((".", "!", "?"))
    assert shots[0]["duration_seconds"] <= 60
    assert 180 <= OVERLAY_BAND[1] and OVERLAY_BAND[3] < 400  # visivel no zoom, longe da legenda


def test_register_demo_review_no_invented_rights_or_steps(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "register_demo_assets2",
        Path(__file__).parents[1] / "scripts" / "register_demo_assets.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    demos = tmp_path / "demos"; demos.mkdir()
    (demos / "make.mp4").write_bytes(b"real")
    for kwargs in ({}, {"rights_declared": True, "sanitized": True}):
        try:
            mod.register(Path(tmp_path), "Make", **kwargs)
            raise AssertionError("deveria recusar sem declaracao/passos")
        except ValueError:
            pass
    (demos / "make.mp4").write_bytes(b"")
    try:
        mod.register(Path(tmp_path), "Make", rights_declared=True,
                     sanitized=True, steps=["a", "b"])
        raise AssertionError("arquivo vazio deveria recusar")
    except ValueError:
        pass
