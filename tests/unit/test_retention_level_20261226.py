"""Nivel AI Search/Skill Leap/Magnates (26/12): retencao mensuravel."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cloud_hub.manual_dynamic import (
    build_manual_script, build_shot_list, validate_manual_script)
from cloud_hub.retention_engine import allocate_demo_first, retention_report


def _script():
    return build_manual_script(
        title="7 Ways to Make Money With AI", brief={},
        affiliate_configured=True, affiliate_product="Make")


def test_hook_open_loop_payoff_verdict():
    script = _script()
    assert validate_manual_script(
        script, affiliate_configured=True,
        affiliate_product="Make") == []
    hook = script["scenes"][0]["narration"]
    assert "?" in hook and "Watch Make" in hook
    tail = " ".join(s["narration"] for s in script["scenes"][-2:])
    assert "Payoff" in tail and "Verdict" in tail
    assert "Next video" in tail


def test_demo_first_60_70_and_retention_ok():
    script = _script()
    shots = allocate_demo_first(build_shot_list(script))
    report = retention_report(
        script, shots, title="7 Ways to Make Money With AI",
        thumbnail_text="STOP WASTING $$$")
    assert report["ok"], report["errors"]
    assert 0.60 <= report["demo_ratio"] <= 0.70
    assert report["open_loops"] >= 7
    assert report["pattern_interrupts"] >= 8
    demo = [s for s in shots if s.get("demo_first")]
    assert demo and all(s["motion"] == "demo_zoom" for s in demo)
    assert len({s["demo_segment_offset_seconds"] for s in demo}) > 1


def test_gate_fails_without_demo_or_loops():
    script = _script()
    shots = build_shot_list(script)  # sem allocate: demo so way_4
    report = retention_report(script, shots)
    assert not report["ok"]
    assert any("demo" in e for e in report["errors"])
    broken = {"scenes": [{"section": "hook", "narration": "Hello."}]}
    report2 = retention_report(broken, shots, demo_expected=False)
    assert not report2["ok"]
    assert any("open loop" in e or "payoff" in e
               for e in report2["errors"])


def test_thumb_coherence_words():
    script = _script()
    shots = allocate_demo_first(build_shot_list(script))
    report = retention_report(
        script, shots, thumbnail_text="one two three four five six")
    assert not report["thumbnail_coherence"]["words_ok"]
    assert not report["ok"]


if __name__ == "__main__":
    test_hook_open_loop_payoff_verdict()
    test_demo_first_60_70_and_retention_ok()
    test_gate_fails_without_demo_or_loops()
    test_thumb_coherence_words()
    print("4/4 PASS")
