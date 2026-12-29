import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cloud_hub.professional_video_critic import (
    evaluate_pvc, probe_media_durations, frame_dhash,
    hash_similarity, detect_pattern_interrupts)
from cloud_hub.manual_dynamic import correct_subtitle_text


def shots(kinds, dur=6.0, **kw):
    out = []
    for i, k in enumerate(kinds):
        s = {"kind": k, "index": i, "duration_seconds": dur,
             "graphic_style": "flow_diagram" if k == "graphic" else None,
             "narration_excerpt": "ChamaLead chamalead.shop/us",
             "frame_hash": (i * 0x9E3779B97F4A7C15) & (2**64 - 1),
             "selected_asset": {
                 "source_asset_id": f"a{i}",
                 "source": "demo_real" if k == "demo" else "licensed"}}
        s.update(kw)
        out.append(s)
    return out


GOOD = ["licensed", "graphic", "demo", "licensed", "graphic",
        "licensed", "demo", "licensed", "graphic", "licensed"]
BASE = dict(title="Lost Leads Are Costing You Jobs", theme="leads",
            thumbnail_text="LOST LEADS = LOST SALES",
            hook_text="Every missed WhatsApp lead could be costing "
                      "your business a customer.",
            planned_seconds=60, actual_seconds=60, proof=True,
            vision_vetting_status="ok")


def codes(r):
    return {i["code"] for i in r["issues"]}


def test_duration_present_validated_and_probe():
    r = evaluate_pvc(shots=shots(GOOD), **BASE)
    assert r["decision"] == "GO", r["issues"]
    assert r["checks"]["durations"]["drift"] == 0
    fake = lambda cmd: json.dumps({"streams": [
        {"codec_type": "video", "duration": "61.2"},
        {"codec_type": "audio", "duration": "61.0"}],
        "format": {"duration": "61.2"}})
    d = probe_media_durations("x.mp4", runner=fake)
    assert d["video_seconds"] == 61.2 and d["audio_seconds"] == 61.0


def test_duration_drift_and_missing():
    r = evaluate_pvc(shots=shots(GOOD), **{**BASE,
                     "planned_seconds": 600.9, "actual_seconds": 62})
    assert "DURATION_DRIFT" in codes(r) and r["decision"] == "NO-GO"
    r = evaluate_pvc(shots=shots(GOOD), **{**BASE,
                     "planned_seconds": 0, "actual_seconds": 0})
    assert "DURATION_EVIDENCE_MISSING" in codes(r)


def test_graphic_excess_vs_tutorial_format():
    many = shots(["licensed"] + ["graphic"] * 7 + ["demo", "licensed"])
    r = evaluate_pvc(shots=many, **BASE)
    assert "GRAPHIC_EXCESS" in codes(r)
    r = evaluate_pvc(shots=many, editorial_format="tutorial",
                     **{**BASE, "proof": False})
    assert "GRAPHIC_EXCESS" not in codes(r), r["issues"]


def test_similar_layouts_different_hashes():
    px = [[x * 20 for x in range(18)] for _ in range(16)]
    assert hash_similarity(frame_dhash(px), frame_dhash(px)) == 1.0
    ss = shots(GOOD)
    for s in ss:
        s["frame_pixels"] = px  # mesmo layout, asset/sha diferentes
    r = evaluate_pvc(shots=ss, **BASE)
    assert "VISUAL_SIMILARITY_HIGH" in codes(r)


def test_pattern_interrupts_real_vs_false_cuts():
    real = detect_pattern_interrupts(shots(GOOD))
    assert len(real) >= 4 and real[0]["timestamp_seconds"] > 0
    false = detect_pattern_interrupts(
        shots(["graphic"] * 10))
    assert false == []  # corte grafico->grafico nao conta
    r = evaluate_pvc(shots=shots(["graphic"] * 10),
                     pattern_interrupts=9, **BASE)
    assert "PATTERN_INTERRUPTS_LOW" in codes(r)


def test_thumbnail_hook_demo_late_qr_sync_black():
    r = evaluate_pvc(shots=shots(GOOD),
                     **{**BASE, "thumbnail_text": "STOP WASTING $$$"})
    assert "THUMBNAIL_MISMATCH" in codes(r)
    r = evaluate_pvc(shots=shots(GOOD),
                     **{**BASE, "hook_text": "THE COST OF SILENCE"})
    assert "HOOK_TEXT_WEAK" in codes(r)
    late = shots(["licensed", "graphic"] * 4 + ["demo", "licensed"])
    r = evaluate_pvc(shots=late, **BASE)
    assert "DEMO_LATE" in codes(r)
    r = evaluate_pvc(shots=shots(GOOD), qr_status="qr_white", **BASE)
    assert "QR_EMPTY_OR_MISSING" in codes(r)
    assert r["decision"] == "CONDITIONAL GO"  # major sem critico
    r = evaluate_pvc(shots=shots(GOOD), sync_ok=False,
                     black_frame_samples=3, **BASE)
    assert {"SYNC_GATE_FAILED", "BLACK_FRAMES"} <= codes(r)
    assert r["gates"]["technical"]["decision"] == "NO-GO"


def test_subtitle_brand_correction():
    assert correct_subtitle_text(
        "go to camelat.shop/us with Chamalegh") == \
        "go to chamalead.shop/us with ChamaLead"



def test_review_no_auto_approval():
    # Corte grafico->grafico com layout alternado e SEM hash
    # nao e pattern interrupt comprovado.
    alt = shots(["graphic"] * 10)
    for i, s in enumerate(alt):
        s["graphic_style"] = "flow" if i % 2 else "checklist"
        s.pop("frame_hash", None)
    assert detect_pattern_interrupts(alt) == []
    # Grafico nao conta como real; licensed sem asset idem.
    fake = shots(["licensed"] * 10)
    for s in fake:
        s["graphic_style"] = "flow"
        s["selected_asset"] = {}
    r = evaluate_pvc(shots=fake, **BASE)
    assert r["checks"]["visual_mix"]["real_ratio"] == 0
    assert "REAL_SCENES_INSUFFICIENT" in codes(r)
    # ffprobe falho nao e resgatado por duracao declarada.
    r = evaluate_pvc(shots=shots(GOOD), video_path="x.mp4",
                     probe_runner=lambda cmd: "not json", **BASE)
    assert "DURATION_EVIDENCE_MISSING" in codes(r)
    assert r["decision"] == "NO-GO"
    # Sem frame_hash/local asset: similaridade sem evidencia.
    no_hash = shots(GOOD)
    for s in no_hash:
        s.pop("frame_hash", None)
    r = evaluate_pvc(shots=no_hash, **BASE)
    assert "VISUAL_SIMILARITY_EVIDENCE_MISSING" in codes(r)

if __name__ == "__main__":
    test_duration_present_validated_and_probe()
    test_duration_drift_and_missing()
    test_graphic_excess_vs_tutorial_format()
    test_similar_layouts_different_hashes()
    test_pattern_interrupts_real_vs_false_cuts()
    test_thumbnail_hook_demo_late_qr_sync_black()
    test_subtitle_brand_correction()
    test_review_no_auto_approval()
    print("PVC V2 8/8 PASS")

