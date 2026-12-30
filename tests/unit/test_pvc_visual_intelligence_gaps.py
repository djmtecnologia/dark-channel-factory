import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cloud_hub.professional_video_critic import evaluate_pvc
from test_pvc_hardening_v2_20261229 import shots, GOOD, BASE, codes


def test_hook_too_long_and_limits_override():
    long_hook = " ".join(["missed lead customer reply"] * 5)
    r = evaluate_pvc(shots=shots(GOOD), **{**BASE, "hook_text": long_hook})
    assert "HOOK_TOO_LONG" in codes(r)
    assert r["checks"]["hook"]["max_words"] == 15
    r = evaluate_pvc(shots=shots(GOOD), limits={"hook_max_words": 25},
                     **{**BASE, "hook_text": long_hook})
    assert "HOOK_TOO_LONG" not in codes(r)


def test_first30_framing_rhythm_subtitle_relevance():
    ss = shots(["graphic"] * 5 + ["licensed", "demo", "licensed",
                                  "graphic", "licensed"])
    r = evaluate_pvc(shots=ss, **BASE)
    assert "FIRST30_GRAPHIC_EXCESS" in codes(r)
    ss = shots(GOOD)
    for s in ss:
        s["framing"] = "medium"
    assert "FRAMING_DIVERSITY_LOW" in codes(evaluate_pvc(shots=ss, **BASE))
    ss = shots(GOOD); ss[3]["duration_seconds"] = 30
    r = evaluate_pvc(shots=ss, **{**BASE, "planned_seconds": 84,
                                  "actual_seconds": 84})
    assert "SHOT_TOO_LONG" in codes(r)
    assert "SUBTITLE_ILLEGIBLE" in codes(
        evaluate_pvc(shots=shots(GOOD), subtitle_legible=False, **BASE))
    ss = shots(GOOD); ss[1]["relevance_score"] = 20
    assert "NARRATION_IMAGE_INCOHERENT" in codes(
        evaluate_pvc(shots=ss, **BASE))


def test_promise_chapters_asset_declared_list():
    r = evaluate_pvc(shots=shots(GOOD),
                     **{**BASE, "title": "Guaranteed Income From Leads"})
    assert "UNPROVEN_PROMISE" in codes(r) and r["decision"] == "NO-GO"
    r = evaluate_pvc(shots=shots(GOOD),
                     chapters=["hook", "demo", "demo"], **BASE)
    assert "CHAPTER_PROGRESSION_REPEATED" in codes(r)
    ss = shots(GOOD)
    for s in ss[:4]:
        if s["kind"] != "demo":
            s["selected_asset"]["source_asset_id"] = "same"
    assert "ASSET_REPEATED" in codes(evaluate_pvc(shots=ss, **BASE))
    r = evaluate_pvc(shots=shots(["graphic"] * 10),
                     pattern_interrupts=[{"timestamp_seconds": 5}] * 9,
                     **BASE)
    assert r["checks"]["pattern_interrupts"]["declared"] == 9
    assert "PATTERN_INTERRUPTS_LOW" in codes(r)  # declarado nao conta


def test_good_fixture_still_go():
    r = evaluate_pvc(shots=shots(GOOD), **BASE)
    assert r["decision"] == "GO", r["issues"]
    assert r["checks"]["retention_potential"][
        "pattern_interrupts_counted"] >= 2


if __name__ == "__main__":
    test_hook_too_long_and_limits_override()
    test_first30_framing_rhythm_subtitle_relevance()
    test_promise_chapters_asset_declared_list()
    test_good_fixture_still_go()
    print("PVC gaps 4/4 PASS")
