"""P0.19.6 — integridade visual: anacronismo, ação, veto por cena, áudio final."""
import subprocess
from pathlib import Path


from agents.video_director.asset_validator_p0193 import (
    detect_anachronisms, parse_period_end_year, score_action_match,
    validate_asset_frames_semantic,
)
from agents.video_director.quality_gate_p019 import (
    build_audio_report, evaluate_post_render_scene_integrity,
)


def _img(tmp_path):
    from PIL import Image
    p = tmp_path / "asset.jpg"
    Image.new("RGB", (64, 36), "gray").save(p)
    return p


def test_period_parsing():
    assert parse_period_end_year("anos 1930") == 1939
    assert parse_period_end_year("1935") == 1935
    assert parse_period_end_year("Contemporâneo") is None


def test_anachronism_wind_turbine_1930s():
    found = detect_anachronisms(["modern wind turbine", "field"], "anos 1930")
    assert found and found[0]["elemento"] == "wind turbine"
    assert detect_anachronisms(["wind turbine"], "Contemporâneo") == []


def test_semantic_rejects_anachronism_frame(tmp_path):
    clf = lambda frame, ctx: {"labels": ["wind turbine", "propor contabilidade"],
                              "periodo_estimado": "2020", "confianca": 0.9}
    r = validate_asset_frames_semantic(
        scene_id="s1", asset_path=_img(tmp_path),
        narration_excerpt="Howard Scott e a Technocracy Inc propõem contabilidade energética",
        historical_period="anos 1930", frame_classifier=clf)
    assert r["veredito"] == "rejeitado" and r["anacronismos"]


def test_semantic_fail_closed_without_classifier(tmp_path):
    r = validate_asset_frames_semantic(
        scene_id="s1", asset_path=_img(tmp_path), narration_excerpt="cena histórica",
        historical_period="anos 1930", frame_classifier=None)
    assert r["veredito"] == "rejeitado" and not r["approved"]
    r2 = validate_asset_frames_semantic(
        scene_id="s1", asset_path=_img(tmp_path), narration_excerpt="cena histórica",
        historical_period="anos 1930", frame_classifier=None, allow_illustrative=True)
    assert r2["veredito"] == "ilustrativo" and r2["requires_illustrative_label"]


def test_action_match_requires_action_evidence():
    profile = {"action": "receber negativa automatizada", "object": "interface de crédito"}
    generic = score_action_match(profile, ["credit card", "bank"])
    assert not generic["action_evidence"]
    good = score_action_match(profile, ["receber negativa automatizada interface crédito"])
    assert good["action_evidence"] and good["score"] >= 40


def _mp4(tmp_path):
    out = tmp_path / "final.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-f", "lavfi",
                    "-i", "color=c=blue:s=320x180:r=30:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:d=2",
                    "-shortest", "-c:v", "libx264", "-c:a", "aac", str(out)],
                   check=True)
    return out


def test_post_render_veto_per_scene(tmp_path):
    mp4 = _mp4(tmp_path)
    scenes = [
        {"scene_id": "ok", "start_s": 0, "end_s": 1,
         "narration_excerpt": "empréstimo negado, negativa de crédito",
         "historical_period": "Contemporâneo"},
        {"scene_id": "bad", "start_s": 1, "end_s": 2,
         "narration_excerpt": "Howard Scott Technocracy Inc",
         "historical_period": "anos 1930"},
    ]
    def clf(frame, ctx):
        if ctx["scene_id"] == "bad":
            return {"labels": ["wind turbine"], "confianca": 0.9}
        return {"labels": ["receber negativa automatizada interface crédito"], "confianca": 0.9}
    r = evaluate_post_render_scene_integrity(
        mp4_path=mp4, scenes=scenes, frame_classifier=clf,
        evidence_dir=tmp_path / "ev")
    assert not r["approved"] and r["vetoed_scenes"] == ["bad"]
    assert all(s["evidence_frames"] for s in r["scene_reports"])


def test_audio_report_only_final_mp4(tmp_path):
    mp4 = _mp4(tmp_path)
    r = build_audio_report(mp4, intermediate_report={"true_peak_dbtp": -0.3})
    assert r["source"] == "final_mp4" and r["intermediate_ignored"]
    assert r["true_peak_dbtp"] is not None and r["true_peak_dbtp"] != -0.3
