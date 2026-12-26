"""Testes do playbook editorial (pontos 2-5) — funções puras."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cloud_hub.playbook_editorial import (  # noqa: E402
    channel_formats,
    hook_plan,
    rhythm_plan,
    thumbnail_spec,
    title_options,
    validate_channel_formats,
    validate_hook_plan,
    validate_rhythm_plan,
    validate_thumbnail_spec,
)


# --- 2. Títulos -------------------------------------------------------------

@pytest.mark.parametrize("language,marker", [
    ("en", "vs"), ("es", "¿cuál"), ("fr", "lequel"), ("de", "Was lohnt"),
    ("en-US", "vs"), ("es-ES", "¿cuál"),
])
def test_title_options_five_three_patterns_localized(language, marker):
    options = title_options("Make", "Zapier", 7, 2027, language)
    assert len(options) == 5
    assert len({o["title"] for o in options}) == 5
    assert {o["pattern"] for o in options} == {"threat", "number", "vs"}
    assert [o["pattern"] for o in options].count("threat") == 2
    assert [o["pattern"] for o in options].count("number") == 2
    assert [o["pattern"] for o in options].count("vs") == 1
    assert all("Make" in o["title"] for o in options)
    assert all("2027" in o["title"] for o in options)
    number_titles = [o["title"] for o in options
                     if o["pattern"] == "number"]
    assert all(t.startswith("7 ") for t in number_titles)
    vs_title = [o["title"] for o in options if o["pattern"] == "vs"][0]
    assert "Make" in vs_title and "Zapier" in vs_title
    assert marker in vs_title
    assert all(o["language"] == language.split("-")[0] for o in options)


@pytest.mark.parametrize("kwargs", [
    dict(tool="", rival="Zapier", n=7, year=2027),
    dict(tool="Make", rival="make", n=7, year=2027),
    dict(tool="Make", rival="Zapier", n=1, year=2027),
    dict(tool="Make", rival="Zapier", n=7.5, year=2027),
    dict(tool="Make", rival="Zapier", n=True, year=2027),
    dict(tool="Make", rival="Zapier", n=7, year=1999),
    dict(tool="https://x.example", rival="Zapier", n=7, year=2027),
])
def test_title_options_rejects_invalid(kwargs):
    with pytest.raises(ValueError):
        title_options(**kwargs)


def test_title_options_rejects_unknown_language():
    with pytest.raises(ValueError):
        title_options("Make", "Zapier", 7, 2027, "pt")


# --- 3. Thumbnail -----------------------------------------------------------

def test_thumbnail_spec_ok_text_counts_as_element():
    spec = thumbnail_spec("stop wasting money now",
                          ["presenter", "credit card"])
    assert spec["text"] == "STOP WASTING MONEY NOW"
    assert spec["word_count"] == 4
    assert spec["element_count"] == 3
    assert spec["preview_size"] == (160, 90)
    assert spec["readable_at_preview"] is True
    assert validate_thumbnail_spec(spec) == {"ok": True, "errors": []}


@pytest.mark.parametrize("text,elements", [
    ("too short", ["presenter"]),                       # 2 palavras
    ("one two three four five six", ["presenter"]),     # 6 palavras
    ("stop wasting money", ["a", "b", "c"]),            # 4 elementos
    ("stop wasting money", []),                         # sem visual
    ("stop wasting money", ["presenter", "Presenter"]),  # duplicado
    ("unbelievably expensive tools", ["presenter"]),    # ilegível 160x90
    ("guaranteed income fast", ["presenter"]),          # promessa
])
def test_thumbnail_spec_rejects(text, elements):
    with pytest.raises(ValueError):
        thumbnail_spec(text, elements)


def test_validate_thumbnail_spec_catches_tampering():
    spec = thumbnail_spec("real cost check", ["presenter"])
    broken = copy.deepcopy(spec)
    broken["elements"] = ["a", "b", "c"]
    result = validate_thumbnail_spec(broken)
    assert result["ok"] is False
    assert result["errors"]


# --- 4. Hook ----------------------------------------------------------------

def test_hook_plan_opening_and_segments():
    plan = hook_plan("Paying monthly, finishing nothing",
                     "Here is the cost verdict", duration_seconds=60)
    opening = plan["opening"]
    assert (opening["start_seconds"], opening["end_seconds"]) == (0.0, 3.0)
    assert opening["intro"] is False and opening["logo"] is False
    assert "Paying monthly" in opening["script"]
    assert "cost verdict" in opening["script"]
    assert [s["name"] for s in plan["segments"]] == [
        "setup", "rule", "escalation", "payoff"]
    assert plan["segments"][0]["start_seconds"] == 3.0
    assert plan["segments"][-1]["end_seconds"] == 60.0
    for prev, cur in zip(plan["segments"], plan["segments"][1:]):
        assert prev["end_seconds"] == cur["start_seconds"]
    assert all(s["open_loop"].strip() for s in plan["segments"])
    assert validate_hook_plan(plan) == {"ok": True, "errors": []}


@pytest.mark.parametrize("language", ["en", "es", "fr", "de"])
def test_hook_plan_open_loops_localized(language):
    plan = hook_plan("Paying monthly, finishing nothing",
                     "Here is the verdict", language=language)
    assert plan["language"] == language
    assert len({s["open_loop"] for s in plan["segments"]}) == 4


@pytest.mark.parametrize("contradiction,result", [
    ("Welcome to the channel", "Here is the verdict"),       # intro
    ("Paying monthly and finishing absolutely nothing at all "
     "every single month", "Here is the full cost verdict"),  # >12 palavras
    ("Guaranteed income with AI", "Here is the verdict"),    # promessa
    ("Same thing", "same thing"),                            # iguais
    ("", "Here is the verdict"),
])
def test_hook_plan_rejects(contradiction, result):
    with pytest.raises(ValueError):
        hook_plan(contradiction, result)


def test_validate_hook_plan_catches_intro_and_missing_loop():
    plan = hook_plan("Paying monthly, finishing nothing",
                     "Here is the verdict")
    broken = copy.deepcopy(plan)
    broken["opening"]["intro"] = True
    broken["segments"][1]["open_loop"] = ""
    result = validate_hook_plan(broken)
    assert result["ok"] is False
    assert len(result["errors"]) >= 2


# --- 5a. Ritmo ---------------------------------------------------------------

def test_rhythm_plan_hook_cuts_interrupts_and_zero_starts():
    plan = rhythm_plan(600, 590, narration_words=1800)
    assert plan["captions_start_seconds"] == 0.0
    assert plan["soundtrack_start_seconds"] == 0.0
    assert plan["filler_allowed"] is False
    assert plan["intro"] is False and plan["logo"] is False
    points = [0.0] + plan["cut_points_seconds"]
    hook_gaps = [cur - prev for prev, cur in zip(points, points[1:])
                  if cur <= plan["hook_seconds"]]
    assert hook_gaps and all(2.0 <= g <= 4.0 for g in hook_gaps)
    body_gaps = [cur - prev for prev, cur in zip(points, points[1:])
                 if prev >= plan["hook_seconds"]]
    assert body_gaps and all(g <= 8.0 for g in body_gaps)
    assert plan["cut_points_seconds"][-1] == 600.0
    marks = [0.0] + plan["pattern_interrupts_seconds"] + [600.0]
    assert all(cur - prev <= 45.0 for prev, cur in zip(marks, marks[1:]))
    interrupts = plan["pattern_interrupts_seconds"]
    assert all(cur - prev >= 30.0
               for prev, cur in zip(interrupts, interrupts[1:]))
    assert validate_rhythm_plan(plan) == {"ok": True, "errors": []}


def test_rhythm_plan_short_proof_60s():
    plan = rhythm_plan(60, 60)
    assert plan["pattern_interrupts_seconds"] == [30.0]
    assert validate_rhythm_plan(plan)["ok"] is True


@pytest.mark.parametrize("duration,content", [
    (600, 300),    # enchimento: metade do vídeo sem conteúdo
    (600, 900),    # conteúdo não cabe
    (20, 20),      # curto demais
])
def test_rhythm_plan_rejects_duration_content_mismatch(duration, content):
    with pytest.raises(ValueError):
        rhythm_plan(duration, content)


def test_rhythm_plan_rejects_narration_density_mismatch():
    with pytest.raises(ValueError):
        rhythm_plan(600, 600, narration_words=600)  # 1 palavra/s


def test_validate_rhythm_plan_catches_tampering():
    plan = rhythm_plan(120, 120)
    broken = copy.deepcopy(plan)
    broken["captions_start_seconds"] = 5.0
    broken["filler_allowed"] = True
    broken["pattern_interrupts_seconds"] = []
    result = validate_rhythm_plan(broken)
    assert result["ok"] is False
    assert len(result["errors"]) >= 3


# --- 5b. Canais --------------------------------------------------------------

def test_channel_formats_identical_structure_and_visual():
    formats = channel_formats()
    assert set(formats) == {"US", "DE", "ES", "FR"}
    assert formats["US"]["handle"] == "@AIBusinessUS"
    assert formats["DE"]["handle"] == "@KIBusiness-AL"
    assert formats["ES"]["handle"] == "@NegociosconIA-ES"
    assert formats["FR"]["handle"] == "@SecretsArgentIA"
    assert [formats[c]["language"] for c in ("US", "DE", "ES", "FR")] == \
        ["en", "de", "es", "fr"]
    structures = [formats[c]["structure"] for c in formats]
    visuals = [formats[c]["visual"] for c in formats]
    assert all(s == structures[0] for s in structures)
    assert all(v == visuals[0] for v in visuals)
    assert structures[0][0] == "hook_contradiction_result_0_3s"
    assert visuals[0]["thumbnail_max_elements"] == 3
    assert visuals[0]["captions_start_seconds"] == 0.0
    assert visuals[0]["soundtrack_start_seconds"] == 0.0
    for fmt in formats.values():
        assert fmt["promise"].endswith(".")
        assert fmt["promise"].count(".") == 1  # 1 frase
    assert validate_channel_formats(formats) == {"ok": True, "errors": []}


def test_channel_formats_are_independent_copies():
    formats = channel_formats()
    formats["US"]["structure"].append("mutated")
    formats["US"]["visual"]["intro"] = True
    fresh = channel_formats()
    assert "mutated" not in fresh["DE"]["structure"]
    assert fresh["DE"]["visual"]["intro"] is False
    assert validate_channel_formats(formats)["ok"] is False


# --- Regressões da revisão (malformados/localização/preço-grátis) -----------

@pytest.mark.parametrize("tool,rival", [
    ("Make Free", "Zapier"),          # grátis inventado
    ("Make", "Zapier $20"),           # preço inventado
    ("Make", "Zapier gratuito"),      # es
    ("Make", "Zapier gratuit"),       # fr
    ("Make", "Zapier kostenlos"),     # de
    ("Make!", "make"),                # iguais após normalização
    (123, "Zapier"),                  # tipo malformado
    ("{year}", "Zapier"),             # chaves de template
])
def test_title_options_rejects_price_free_and_malformed(tool, rival):
    with pytest.raises(ValueError):
        title_options(tool, rival, 7, 2027)


def test_title_options_localization_grammar_fixes():
    es = title_options("Make", "Zapier", 7, 2027, "es")
    assert any("pagar por Zapier" in o["title"] for o in es)
    de = title_options("Make", "Zapier", 7, 2027, "de")
    assert any("vor der Wahl von Make" in o["title"] for o in de)
    assert any("im Jahr 2027" in o["title"] for o in de)


@pytest.mark.parametrize("text,elements", [
    ("this tool is free", ["presenter"]),
    ("real cost check", "presenter"),       # string não é lista
    ("real cost check", [123]),
    (123, ["presenter"]),
])
def test_thumbnail_spec_rejects_price_free_and_malformed(text, elements):
    with pytest.raises(ValueError):
        thumbnail_spec(text, elements)


@pytest.mark.parametrize("spec", [
    {"text": "real cost check", "elements": 123,
     "preview_size": (160, 90), "element_count": 2},
    {"text": "real cost check", "elements": ["a"],
     "preview_size": 123, "element_count": 2},
    "not a dict",
])
def test_validate_thumbnail_spec_malformed_does_not_crash(spec):
    assert validate_thumbnail_spec(spec)["ok"] is False


@pytest.mark.parametrize("contradiction,result", [
    ("Earn money fast with AI", "Here is the verdict"),
    ("This tool is free", "Here is the verdict"),
    ("one two three four five six",
     "seven eight nine ten eleven"),  # 11 palavras não cabem em 3s
])
def test_hook_plan_rejects_claims_and_unspoken_opening(contradiction, result):
    with pytest.raises(ValueError):
        hook_plan(contradiction, result)


def test_hook_and_rhythm_reject_non_finite():
    import math
    with pytest.raises(ValueError):
        hook_plan("Paying monthly nothing", "Cost verdict here",
                  duration_seconds=math.inf)
    with pytest.raises(ValueError):
        rhythm_plan(math.inf, math.inf)
    with pytest.raises(ValueError):
        rhythm_plan(math.nan, 60)
    with pytest.raises(ValueError):
        rhythm_plan(60, 60, hook_seconds=60)  # sem corpo


@pytest.mark.parametrize("plan", [
    {"opening": "x", "segments": []},
    {"language": "de", "duration_seconds": 60,
     "opening": {"start_seconds": 0.0, "end_seconds": 3.0,
                 "intro": False, "logo": False,
                 "contradiction": "Paying monthly nothing",
                 "result": "Cost verdict here",
                 "script": "Paying monthly nothing — Cost verdict here"},
     "segments": "abcd"},
])
def test_validate_hook_plan_malformed_does_not_crash(plan):
    assert validate_hook_plan(plan)["ok"] is False


def test_validate_hook_plan_catches_wrong_language_open_loop():
    plan = hook_plan("Pagando cada mes sin terminar", "Aquí el veredicto",
                     language="es")
    plan["segments"][0]["open_loop"] = "But wait, there is more."
    assert validate_hook_plan(plan)["ok"] is False


@pytest.mark.parametrize("plan", [
    {"captions_start_seconds": 0.0, "soundtrack_start_seconds": 0.0,
     "filler_allowed": False, "intro": False, "logo": False},
    {"duration_seconds": "abc"},
])
def test_validate_rhythm_plan_malformed_does_not_crash(plan):
    assert validate_rhythm_plan(plan)["ok"] is False


def test_validate_rhythm_plan_catches_early_interrupt_and_bad_cuts():
    plan = rhythm_plan(120, 120)
    plan["pattern_interrupts_seconds"] = [5.0, 42.5, 80.0]
    assert validate_rhythm_plan(plan)["ok"] is False
    plan = rhythm_plan(120, 120)
    plan["cut_points_seconds"] = list(reversed(plan["cut_points_seconds"]))
    assert validate_rhythm_plan(plan)["ok"] is False


def test_validate_channel_formats_catches_swapped_language_and_visual():
    formats = channel_formats()
    for fmt in formats.values():
        fmt["language"] = "en"
        fmt["visual"]["intro"] = True
    result = validate_channel_formats(formats)
    assert result["ok"] is False
    assert any("idioma" in e for e in result["errors"])
    assert any("visual" in e for e in result["errors"])
    formats = channel_formats()
    formats["DE"] = "not a dict"
    assert validate_channel_formats(formats)["ok"] is False
