import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from cloud_hub.manual_dynamic import (build_manual_script,
    correct_subtitle_text, subtitle_hook_gate_reasons,
    validate_manual_script)
from cloud_hub.demo_contract import expected_demo_steps

def test_hook_product_make_and_lowercase():
    for name in ("Make", "make"):
        s = build_manual_script(title="t", brief={},
            affiliate_configured=True, affiliate_product=name)
        assert s["scenes"][0]["narration"].startswith(
            "Watch Make finish one repeated task"), name
        assert not validate_manual_script(
            s, affiliate_configured=True, affiliate_product=name)

def test_whisper_subtitle_corrected_from_known_script():
    known = "Watch Make finish one repeated task end to end."
    fixed = correct_subtitle_text(
        "Watch make Finish 1 repeated task end to end.",
        known_text=known)
    assert fixed == known, fixed
    assert not subtitle_hook_gate_reasons(fixed)
    assert subtitle_hook_gate_reasons(
        "Watch make Finish 1 repeated task")

def test_make_tutorial_blueprint_and_demo_steps():
    s = build_manual_script(title="t", brief={},
        affiliate_configured=True, affiliate_product="Make")
    chapters = [b["chapter"] for b in s["tutorial_blueprint"]]
    assert chapters[0] == "hook_result"
    assert "run_once" in chapters and "output" in chapters
    assert s["demo_steps_expected"] == expected_demo_steps("Make")
    assert any("ficticios" in c
               for c in s["demo_recording_checklist"])
    narr = " ".join(x["narration"] for x in s["scenes"]).lower()
    assert "fictional form" in narr and "run once" in narr

def test_subtitle_correction_no_false_positives():
    known = "Watch Make finish one repeated task end to end."
    # Segmento partido do Whisper tambem corrige.
    assert correct_subtitle_text(
        "Finish 1 repeated task end to end.",
        known_text=known) == "finish one repeated task end to end."
    assert subtitle_hook_gate_reasons("Finish one repeated task")
    # Botao "Run once"/"Start" e ingles correto: nao barrar.
    assert not subtitle_hook_gate_reasons("press Start, then click Run once")
    # Verbo comum "make" nao vira marca; nome proprio nao rebaixa.
    assert correct_subtitle_text(
        "steps in make money fast", known_text=known) == \
        "steps in make money fast"
    assert correct_subtitle_text(
        "Watch Make Google Forms connect", known_text=known) == \
        "Watch Make Google Forms connect"
    # CTA do tutorial Make nao fala "way four" (way 4 virou filtro).
    s = build_manual_script(title="t", brief={},
        affiliate_configured=True, affiliate_product="Make")
    cta = s["scenes"][-1]["narration"]
    assert "way four is your leak" not in cta
    assert "this workflow is your leak" in cta

if __name__ == "__main__":
    test_hook_product_make_and_lowercase()
    test_whisper_subtitle_corrected_from_known_script()
    test_make_tutorial_blueprint_and_demo_steps()
    test_subtitle_correction_no_false_positives()
    print("4/4 PASS")
