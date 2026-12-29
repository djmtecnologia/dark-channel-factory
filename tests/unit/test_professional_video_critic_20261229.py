import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cloud_hub.professional_video_critic import (
    evaluate_pvc, tts_phonetic_text, card_keywords,
    fix_title_grammar, thumbnail_alignment, build_metadata_text)


def bad_proof():
    shots = [{"kind": "graphic", "graphic_style": "flow_diagram",
              "duration_seconds": 4.0, "index": i,
              "narration_excerpt": "same sentence",
              "card_body": "same sentence",
              "selected_asset": {"source_asset_id": "g1"}}
             for i in range(13)]
    shots += [{"kind": "demo", "duration_seconds": 4.0,
               "selected_asset": {"source": "demo_real",
                                  "source_asset_id": "vsl"}}
              for _ in range(2)]
    return evaluate_pvc(
        shots=shots,
        title="Leads that never get a reply Is Costing You Jobs",
        theme="leads that never get a reply",
        thumbnail_text="STOP WASTING $$$",
        hook_text="Paying monthly and still finishing nothing — resultado financeiro",
        planned_seconds=600.9, actual_seconds=62.0, proof=True,
        vision_vetting_status="partial", pattern_interrupts=0)


def good_fixture():
    kinds = [("licensed", None), ("graphic", "flow_diagram"),
             ("demo", None), ("licensed", None),
             ("graphic", "checklist"), ("licensed", None),
             ("demo", None), ("licensed", None),
             ("graphic", "end_card"), ("licensed", None)]
    shots = [{"kind": k, "graphic_style": g, "duration_seconds": 6.0,
              "index": i, "pattern_interrupt": i in (3, 7),
              "frame_hash": (i * 0x9E3779B97F4A7C15) & (2**64 - 1),
              "narration_excerpt": "ChamaLead chamalead.shop/us",
              "selected_asset": {"source_asset_id": f"a{i}",
                                 "source": "demo_real" if k == "demo" else "licensed"}}
             for i, (k, g) in enumerate(kinds)]
    return evaluate_pvc(
        shots=shots, title="Lost Leads Are Costing You Jobs",
        theme="leads that never get a reply",
        thumbnail_text="LOST LEADS = LOST SALES",
        hook_text="Every missed WhatsApp lead could be costing your business a customer.",
        planned_seconds=60, actual_seconds=60, proof=True,
        vision_vetting_status="ok")


def test_pvc_reprova_prova_atual():
    r = bad_proof()
    assert r["decision"] == "NO-GO" and not r["ok"]
    joined = " ".join(r["reasons"])
    for needle in ("hook", "thumbnail", "slides", "pattern",
                   "vetagem", "duracao"):
        assert needle in joined, joined


def test_pvc_aprova_fixture_boa():
    r = good_fixture()
    assert r["ok"], r["reasons"]


def test_pronuncia_e_legenda():
    assert "Chama-Lead" in tts_phonetic_text("Try ChamaLead at chamalead.shop/us", "en")
    assert "chamalead.shop" not in tts_phonetic_text("chamalead.shop/us", "en")
    for lang in ("es", "fr", "de"):
        assert "ChamaLead" not in tts_phonetic_text("ChamaLead", lang)


def test_correcoes():
    assert fix_title_grammar(
        "Leads that never get a reply Is Costing You Jobs") == \
        "Leads that never get a reply Are Costing You Jobs"
    a = thumbnail_alignment("Lost leads", "leads", "STOP WASTING $$$")
    assert a["stale_thumbnail_invalidated"]
    assert a["requested_text"] == "LOST LEADS = LOST SALES"
    assert card_keywords("Every missed lead costs a customer today")
    meta = build_metadata_text(title="T", description="D",
                               chapters=["0:00 hook"], tags=["leads"])
    assert "chamalead.shop/us" in meta and "CHAPTERS" in meta


def test_review_sem_auto_aprovacao():
    # Reproducao do review: hook de slide, thumb vaga, demo so
    # declarada, CTA sem landing, duracoes ausentes e vetagem
    # vazia aprovavam (GO) antes da correcao.
    shots = [{"kind": k, "duration_seconds": 6.0,
              "pattern_interrupt": i == 3,
              "narration_excerpt": "ChamaLead is great",
              "selected_asset": {"source_asset_id": f"a{i}"}}
             for i, k in enumerate(
                 ["licensed", "graphic", "demo", "licensed",
                  "graphic", "licensed", "demo", "licensed",
                  "graphic", "licensed"])]
    r = evaluate_pvc(
        shots=shots, title="Lost leads", theme="leads",
        thumbnail_text="LEAD", hook_text="THE COST OF SILENCE",
        planned_seconds=0, actual_seconds=0, proof=True,
        vision_vetting_status="")
    assert r["decision"] == "NO-GO", r
    joined = " ".join(r["reasons"])
    for needle in ("hook", "thumbnail", "demonstracao", "CTA",
                   "duracao", "vetagem"):
        assert needle in joined, joined


if __name__ == "__main__":
    test_pvc_reprova_prova_atual(); test_pvc_aprova_fixture_boa()
    test_pronuncia_e_legenda(); test_correcoes(); test_review_sem_auto_aprovacao()
    print("PVC 5/5 PASS")
