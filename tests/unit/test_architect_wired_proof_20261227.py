"""Content Architect ligado ao caminho real (Derik 27/12).

Regressao: PR #78 criou o pacote, mas a prova de 60s seguia
template 7 Ways/B-roll generico/demo so no fim. Este teste entra
pelo _build_script da producao (mesmo caminho do
opportunity_engine --produce-approved-rank 1 --proof-seconds 60)
e prova estrutura nova: pilar, demo cedo, zero licenciado.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cloud_hub.manual_dynamic import (
    ARCHITECT_FORMAT, architect_proof_report, build_shot_list,
    proof_slice, rhythm_gate, select_shot_candidates)
from cloud_hub.opportunity_production import OpportunityProduction
from cloud_hub.playbook_integration import apply_demo_assets
from cloud_hub.retention_engine import (
    allocate_demo_first, retention_report)

AFFILIATE = {
    "status": "product_configured", "product_name": "Make",
    "url": "https://www.make.com/en/register?pc=derikmoretti"}
OPP = {"id": "opp-architect-test", "profile_key": "us_aibusinessus",
       "brief": {"theme": "make_money", "angle": "lead follow-up"}}
BRIEF = OPP["brief"]


def _production():
    prod = object.__new__(OpportunityProduction)
    prod._architect_cache = {}
    prod._architect_rank = 1
    prod._qr_writer = None
    return prod


def _script(prod=None, language="en-US", rank=1):
    prod = prod or _production()
    prod._architect_rank = rank
    script, info = prod._build_script(
        OPP, BRIEF, [], "titulo legado ignorado", AFFILIATE,
        language, {"format": "bofu_tutorial_v1",
                   "scenes": []})  # cache antigo nao reaproveita
    return script, info


def test_production_build_script_uses_architect():
    script, info = _script()
    assert script["format"] == ARCHITECT_FORMAT
    assert info["source"] == "content_architect"
    assert info["llm_calls_used"] == 0
    assert info["pilar"] == "dor_mercado"
    assert "7 Ways" not in script["title"]
    assert "ChamaLead" in script["title"]
    assert "make.com" not in str(script).lower()
    beats = [s["architect_beat"] for s in script["scenes"]]
    assert beats[0] == "hook" and beats[1] == "mapa_logico"
    assert beats[-2:] == ["erros_otimizacao", "veredito_cta"]
    assert "midroll_chamalead" in beats
    assert all(s["visual_kind"] in ("demo", "diagram", "card")
               for s in script["scenes"])


def test_proof60_value_first_zero_broll(tmp_path):
    script, _ = _script()
    shots = build_shot_list(script)
    assert not [s for s in shots if s["kind"] == "licensed"]
    proof_script, proof_shots = proof_slice(
        script, shots, 60, include_demo=True)
    report = architect_proof_report(proof_script, proof_shots)
    assert report["ok"], report
    assert report["pilar"] == "dor_mercado"
    assert report["first_demo_start_seconds"] > 15.0
    assert report["demo_ratio"] <= 0.15
    assert report["licensed_shots"] == 0
    assert proof_shots[0]["kind"] == "graphic"  # valor primeiro
    # Demo real registrada entra em todo plano demo da prova.
    demo_file = tmp_path / "demos" / "chamalead-demo.mp4"
    demo_file.parent.mkdir(parents=True)
    demo_file.write_bytes(b"fake-demo-video")
    demo_report = {"ok": True, "satisfied": [{
        "scene_id": "way_4_demo_1", "demo_kind": "workflow",
        "path": "demos/chamalead-demo.mp4", "sha256": None,
        "provenance": "provided", "crop_top_ratio": 0.12}]}
    assets = apply_demo_assets(proof_shots, demo_report, tmp_path)
    demo_shots = [s for s in proof_shots if s["kind"] == "demo"]
    assert len(assets) == len(demo_shots)
    selected, missing = select_shot_candidates(
        proof_shots, {}, preapproved_shots=assets)
    assert missing == []
    for shot in selected:
        shot["mix_role"] = ("demo" if shot["kind"] == "demo"
                            else "graphic")
        if shot["kind"] == "demo":
            shot["downloaded_sha256"] = "a" * 64
    assert rhythm_gate(selected)["ok"], rhythm_gate(selected)


def test_missing_demo_never_falls_back_to_broll():
    script, _ = _script()
    _, proof_shots = proof_slice(
        script, build_shot_list(script), 60, include_demo=True)
    _, missing = select_shot_candidates(proof_shots, {})
    assert missing and all("missing_demo" in m for m in missing)


def test_old_format_fails_architect_proof_gate():
    old_script = {"format": "bofu_tutorial_v1", "scenes": []}
    old_shots = [{"index": 1, "kind": "licensed",
                  "query": "person calculator rent paperwork",
                  "duration_seconds": 6.5},
                 {"index": 2, "kind": "licensed",
                  "query": "candlestick trading chart",
                  "duration_seconds": 6.5}]
    report = architect_proof_report(old_script, old_shots)
    assert not report["ok"]
    assert any("content_architect" in e for e in report["errors"])
    assert any("licenciado" in e for e in report["errors"])


def test_long_retention_and_locales():
    for language, pilar_rank in (("en-US", 1), ("es-ES", 2),
                                 ("fr-FR", 4), ("de-DE", 1)):
        script, info = _script(language=language, rank=pilar_rank)
        shots = build_shot_list(script)
        allocate_demo_first(shots)
        report = retention_report(
            script, shots, demo_expected=True,
            title=script["title"])
        assert report["ok"], (language, report["errors"])
        assert report["demo_ratio"] <= 0.15
        assert report["broll_shots"] == 0


def test_architect_can_be_disabled_only_by_env(monkeypatch):
    monkeypatch.setenv("OPP_CONTENT_ARCHITECT", "0")
    assert OpportunityProduction._architect_enabled() is False
    monkeypatch.delenv("OPP_CONTENT_ARCHITECT")
    assert OpportunityProduction._architect_enabled() is True



def test_review79_graphic_cap_description_and_asset_gate():
    # Mapa grafico nao pode virar plano parado >8s na prova.
    script, _ = _script()
    shots = build_shot_list(script)
    assert max(s["duration_seconds"] for s in shots) <= 8.0
    # Capitulos da descricao seguem o roteiro real (hook curto),
    # nao a spec do pacote (hook 0:45 / total 12min).
    desc = script["content_architect"]["description"]
    assert "00:00 hook" in desc
    assert "00:45 mapa_logico" not in desc
    # Gate pos-materializacao: demo sem asset demo_real reprova,
    # substituicao por cena gerada reprova mesmo sem require.
    proof_script, proof_shots = proof_slice(
        script, shots, 60, include_demo=True)
    report = architect_proof_report(
        proof_script, proof_shots, require_assets=True)
    assert not report["ok"]
    assert any("missing_demo" in e for e in report["errors"])
    fake = [dict(s) for s in proof_shots]
    for shot in fake:
        if shot["kind"] == "demo":
            shot["selected_asset"] = {
                "source": "pipa_gemini_web_scene"}
    report = architect_proof_report(proof_script, fake)
    assert not report["ok"]
    assert any("substituido" in e for e in report["errors"])
    # Pinned do pacote: so landing ChamaLead, sem afiliado Make.
    pinned = script["content_architect"]["pinned_comment"]
    assert pinned == "ChamaLead: https://chamalead.shop/us"

if __name__ == "__main__":
    import tempfile
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_") and callable(fn):
            if fn.__code__.co_argcount:
                continue
            fn()
            print("PASS", name)
    with tempfile.TemporaryDirectory() as tmp:
        test_proof60_value_first_zero_broll(Path(tmp))
        print("PASS test_proof60_value_first_zero_broll")
