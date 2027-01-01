import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cloud_hub.documentary_engine import build_hooks
from cloud_hub.professional_video_critic import evaluate_pvc
from test_pvc_hardening_v2_20261229 import shots, GOOD, BASE, codes


def test_hook_openings_fit_5s_all_languages():
    for lang in ("EN-US", "ES", "FR", "DE"):
        for h in build_hooks(lang, "leads that never get a reply"):
            opening = h["text"].split(". ")[0]
            assert 6 <= len(opening.split()) <= 15, (lang, opening)


def test_pvc_counts_opening_sentence_not_whole_scene():
    hook = ("A customer waits, nobody replies, and that silence "
            "costs sales. Somewhere right now a customer is "
            "staring at a silent phone because of leads that "
            "never get a reply and the job went elsewhere.")
    r = evaluate_pvc(shots=shots(GOOD),
                     **{**BASE, "hook_text": hook})
    assert "HOOK_TOO_LONG" not in codes(r)
    assert "HOOK_TEXT_WEAK" not in codes(r)


def test_relevance_normalized_scale_not_0_100():
    # Prova 31/12: planos licenciados 1.8-6.0 (metadados/
    # evidencia normalizado, piso 1.0) nao sao incoerentes.
    ss = shots(GOOD)
    for s, v in zip(ss, [6.0, 3.0, 1.9, 1.9, 1.8, 3.5, 1.9]):
        s["relevance_score"] = v
    r = evaluate_pvc(shots=ss, **BASE)
    assert "NARRATION_IMAGE_INCOHERENT" not in codes(r)
    # Abaixo do piso real continua reprovando.
    ss[0]["relevance_score"] = 0.5
    r = evaluate_pvc(shots=ss, **BASE)
    assert "NARRATION_IMAGE_INCOHERENT" in codes(r)
    # Escala bruta legada 0-100: piso 50 continua valendo.
    ss[0]["relevance_score"] = 30
    r = evaluate_pvc(shots=ss, **BASE)
    assert "NARRATION_IMAGE_INCOHERENT" in codes(r)
