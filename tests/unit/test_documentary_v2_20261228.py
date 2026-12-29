"""V2 Documentary & Retention — 9 cenarios da fase 11."""
import copy
import sys
import types

# bofu_engine nao vem no checkout parcial: stub minimo.
bofu = types.ModuleType("cloud_hub.bofu_engine")
import re
bofu._DISCLOSURE_DEFAULT = {r: "disclosure" for r in
                            ("US", "ES", "FR", "DE", "EU", "en-US", "es-ES", "fr-FR", "de-DE")}
bofu._FORBIDDEN = re.compile(r"(?i)guaranteed income")
bofu._clean = lambda t, n=120: (t or "").strip()[:n]
bofu.resolve_affiliate = lambda *a: {
    "status": "disabled", "url": None, "product_name": None}
bofu.validate_affiliate_link = lambda u: []
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
_pkg = types.ModuleType("cloud_hub")
_pkg.__path__ = [os.path.join(os.path.dirname(__file__), "..", "..", "cloud_hub")]
sys.modules["cloud_hub"] = _pkg
sys.modules["cloud_hub.bofu_engine"] = bofu

from cloud_hub.content_architect import build_content_package
from cloud_hub.documentary_engine import (
    build_hooks, quality_gates, record_override,
    route_monetization, score_hook, validate_documentary)


def pkg(lang="EN-US", pillar="dor_mercado"):
    return build_content_package(
        idioma_alvo=lang, pilar=pillar,
        ferramenta_foco="ChamaLead",
        tema_video="leads that never get a reply",
        config={}, target_words=1850)


def test_1_hook_5_layers_master_loop_payoff():
    p = pkg(); d = p["documentary"]
    assert len(d["hooks"]) == 3
    assert {h["kind"] for h in d["hooks"]} == {
        "curiosity_paradox", "contrarian", "problem_stakes"}
    assert all(len(h["layers"]) == 5 for h in d["hooks"])
    assert d["selected_hook"]["passes"]
    master = [l for l in d["open_loops"]
              if l["loop_id"] == "master_loop"][0]
    assert master["payoff_act"] == 5
    assert d["acts"][4]["payoff"]
    print("PASS 1 hook/loop")


def test_2_clickbait_and_open_loop_block():
    bad = score_hook("Guaranteed rich secret trick 100%!",
                     "leads")
    assert bad["clickbait_free"] == 0
    p = pkg(); d = copy.deepcopy(p["documentary"])
    d["open_loops"][0]["payoff_act"] = None
    assert validate_documentary(d, p)
    print("PASS 2 clickbait/loop aberto bloqueia")


def test_3_technical_without_analogy_fails():
    p = pkg(); d = copy.deepcopy(p["documentary"])
    d["analogy_present"] = True  # flag mentindo nao aprova
    p = copy.deepcopy(p)
    for sec in p["sections"]:
        sec["narration"] = sec["narration"].replace(
            "tap left dripping", "removed")
    gates = {g["gate"]: g["status"]
             for g in quality_gates(d, p)}
    assert gates["physical_analogy"] == "fail"
    assert "tap left dripping" in p["roteiro"]
    print("PASS 3 analogia")


def test_4_counterpoint_required():
    p = pkg(); d = copy.deepcopy(p["documentary"])
    assert "Honest limits" in p["roteiro"]
    d["counterpoint_present"] = True
    p = copy.deepcopy(p)
    for sec in p["sections"]:
        sec["narration"] = sec["narration"].replace(
            "Honest limits", "removed")
    gates = {g["gate"]: g["status"]
             for g in quality_gates(d, p)}
    assert gates["editorial_balance_counterpoint"] == "fail"
    print("PASS 4 contraponto")


def test_5_missing_demo_blocks():
    p = pkg(); p2 = copy.deepcopy(p)
    p2["demo_real_required"] = False
    gates = {g["gate"]: g["status"] for g in
             quality_gates(p["documentary"], p2)}
    assert gates["demo_authenticity"] == "fail"
    print("PASS 5 missing_demo")


def test_6_scene_diversity_safe_area():
    p = pkg(); d = p["documentary"]
    assert len({s["category"] for s in d["scenes"]}) >= 4
    assert all(s["safe_area"]["text_inside_frame"]
               for s in d["scenes"])
    assert any(s["is_recreation"] for s in d["scenes"])
    d2 = copy.deepcopy(d)
    for s in d2["scenes"]:
        s["category"] = "infographic_split"
    gates = {g["gate"]: g["status"]
             for g in quality_gates(d2, p)}
    assert gates["scene_diversity"] == "fail"
    print("PASS 6 cenas/safe area")


def test_7_monetization_routing():
    assert route_monetization(
        "leads whatsapp follow-up", "EN-US"
    )["monetization_type"] == "chamalead"
    amz = route_monetization("history of bridges", "EN-US", {
        "name": "Bridge book", "relevance_score": 85,
        "url": "https://www.amazon.com/dp/B000000000"})
    assert amz["monetization_type"] == "amazon_associates"
    assert amz["affiliate_disclosure"]
    fake = route_monetization("history of bridges", "EN-US", {
        "name": "X", "relevance_score": 90,
        "url": "https://example.com/x"})
    assert fake["monetization_type"] == "bridge_only"
    assert route_monetization(
        "history of bridges", "EN-US"
    )["monetization_type"] == "bridge_only"
    print("PASS 7 monetizacao")


def test_8_hook_audio_sync():
    p = pkg(); d = copy.deepcopy(p["documentary"])
    assert d["hook_tts_text"] == d["hook_subtitle_text"]
    d["hook_subtitle_text"] = "different words"
    gates = {g["gate"]: g["status"]
             for g in quality_gates(d, p)}
    assert gates["hook_to_audio_consistency"] == "fail"
    assert gates["subtitle_sync"] == "fail"
    print("PASS 8 sync")


def test_9_bridge_and_16_gates_all_langs():
    for lang in ("EN-US", "ES", "FR", "DE"):
        for pillar in ("dor_mercado", "tutorial_chamalead",
                       "sistema_completo"):
            p = pkg(lang, pillar); d = p["documentary"]
            assert len(d["gates"]) == 16, (lang, pillar)
            assert all(g["status"] == "pass"
                       for g in d["gates"]), (
                lang, pillar,
                [g for g in d["gates"]
                 if g["status"] != "pass"])
            assert d["bridge_cta"]["text"]
            assert len(d["acts"]) == 5
            assert all(a["micro_cliffhanger"]
                       for a in d["acts"])
            assert d["retention_score"] >= 70
    print("PASS 9 bridge/16 gates/4 idiomas/3 pilares")


def test_override_never_silent():
    p = pkg(); d = p["documentary"]
    try:
        record_override(d, "hook_quality", "", "")
        raise AssertionError("override silencioso aceito")
    except ValueError:
        pass
    record_override(d, "hook_quality", "revisao manual",
                    "Derik")
    assert d["overrides"]
    print("PASS override auditavel")



def test_review_evidence_not_flags():
    p = pkg(); d = p["documentary"]
    hook_sec = [s for s in p["sections"]
                if s["beat"] == "hook"][0]
    assert d["selected_hook"]["text"] in hook_sec["narration"]
    assert d["bridge_cta"]["connected"]
    p2 = copy.deepcopy(p)
    for sec in p2["sections"]:
        if sec["beat"] == "veredito_cta":
            sec["narration"] = "verdict only"
    gates = {g["gate"]: g["status"]
             for g in quality_gates(d, p2)}
    assert gates["open_loop_planting_payoff"] == "fail"
    assert gates["bridge_thumbnail_consistency"] == "fail"
    print("PASS review evidencia nao flag")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ALL PASS")
