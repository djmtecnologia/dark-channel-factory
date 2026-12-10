"""Visão real Gemini/OpenAI: parse, fail-closed, transporte fake (sem rede)."""
import os

from agents.video_director.vision_classifier import (
    GeminiVisionClassifier, OpenAIVisionClassifier,
    get_default_frame_classifier, parse_vision_json,
)


def _img(tmp_path):
    from PIL import Image
    p = tmp_path / "frame.jpg"
    Image.new("RGB", (64, 36), "gray").save(p)
    return p


def test_parse_vision_json():
    r = parse_vision_json('```json\n{"labels":["wind turbine"],'
                          '"periodo_estimado":"2020","confianca":0.9}\n```')
    assert r["labels"] == ["wind turbine"] and r["confianca"] == 0.9
    assert parse_vision_json("sem json")["confianca"] == 0.0
    assert parse_vision_json('{"labels":[],"confianca":7}')["confianca"] == 1.0


def test_gemini_classifier_fake_transport(tmp_path):
    seen = {}

    def fake_post(url, payload, headers):
        seen["url"] = url
        seen["has_key_header"] = "x-goog-api-key" in headers
        return {"candidates": [{"content": {"parts": [{"text":
                '{"labels":["modern wind turbine"],"periodo_estimado":"2020",'
                '"confianca":0.92}'}]}}]}

    clf = GeminiVisionClassifier(api_key="test-key", http_post=fake_post)
    r = clf(_img(tmp_path), {"narration_excerpt": "anos 1930",
                             "historical_period": "anos 1930"})
    assert r["labels"] == ["modern wind turbine"] and seen["has_key_header"]


def test_openai_classifier_fake_transport(tmp_path):
    def fake_post(url, payload, headers):
        assert payload["messages"][0]["content"][1]["type"] == "image_url"
        return {"choices": [{"message": {"content":
                '{"labels":["receber negativa automatizada"],'
                '"periodo_estimado":"contemporâneo","confianca":0.8}'}}]}

    clf = OpenAIVisionClassifier(api_key="test-key", http_post=fake_post)
    r = clf(_img(tmp_path), {"narration_excerpt": "crédito negado"})
    assert r["confianca"] == 0.8


def test_fail_closed_without_key_or_on_error(tmp_path, monkeypatch):
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY",
                "DCF_VISION_PROVIDER"):
        monkeypatch.delenv(var, raising=False)
    assert get_default_frame_classifier() is None
    assert GeminiVisionClassifier(api_key="")(_img(tmp_path), {})["confianca"] == 0.0

    def boom(url, payload, headers):
        raise RuntimeError("rede fora")

    clf = OpenAIVisionClassifier(api_key="k", http_post=boom)
    assert clf(_img(tmp_path), {}) == {"labels": [], "periodo_estimado": None,
                                       "confianca": 0.0}
