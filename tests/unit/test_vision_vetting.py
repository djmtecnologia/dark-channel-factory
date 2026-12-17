import io, json
from PIL import Image
from cloud_hub.vision_vetting import (OllamaVisionClient,
    VisionVettingError, vet_single_image, contact_sheet_schema)
from cloud_hub.manual_dynamic import (blocked_candidate_reason,
    contact_sheet_vetting)

def _img(tmp_path):
    p = tmp_path / "frame.jpg"
    Image.new("RGB", (640, 360), (40, 80, 120)).save(p)
    return str(p)

def test_single_image_structured(tmp_path):
    def post(url, payload, timeout):
        assert payload["images"] and payload["format"]["required"]
        return 200, {"response": json.dumps({
            "description": "person at laptop", "correspondence": "ok",
            "incompatible_elements": [], "relevance_score": 82,
            "decision": "APPROVE", "justification": "matches"})}
    client = OllamaVisionClient("http://x", "llava", 10, http_post=post)
    out = vet_single_image(_img(tmp_path), "weekly report", "report", client)
    assert out["decision"] == "APPROVE"
    assert out["meta"]["pixels_sent"] is True
    assert len(out["evidence"]["image_sha256_sent"]) == 64

def test_schema_refused_falls_back(tmp_path):
    calls = []
    def post(url, payload, timeout):
        calls.append(payload.get("format"))
        if len(calls) == 1:
            return 400, {"error": "format not supported"}
        return 200, {"response": '{"approved": [1, 3]}'}
    client = OllamaVisionClient("http://x", "llava", 10, http_post=post)
    out = client.generate("p", open(_img(tmp_path), "rb").read(),
                          contact_sheet_schema())
    assert out["approved"] == [1, 3] and calls[1] == "json"

def test_failure_has_cause_not_generic(tmp_path):
    def post(url, payload, timeout):
        return 500, {"error": "model exploded"}
    client = OllamaVisionClient("http://x", "llava", 10, http_post=post)
    try:
        client.generate("p", open(_img(tmp_path), "rb").read(),
                        contact_sheet_schema())
        assert False
    except VisionVettingError as exc:
        assert exc.diagnostic["http_status"] == 500
        assert "model exploded" in exc.detail
        assert exc.diagnostic["traceback"]

def test_not_vetted_blocks_auto_approval():
    def boom(beat, cands):
        raise VisionVettingError("timeout", "timeout apos 180s",
                                 stage="http_post", model="llava")
    out = contact_sheet_vetting({"hook": [{"source": "pexels"}]},
                                boom, max_calls=2)
    assert out["status"] == "partial" and out["vetted_beats"] == 0
    assert out["not_vetted_beats"] == ["hook"]
    assert out["long_production_auto_approval_blocked"] is True
    assert "timeout apos 180s" in out["errors"][0]
    assert out["diagnostics"][0]["kind"] == "timeout"

def test_code_glitch_blocklisted():
    assert blocked_candidate_reason(
        {"tags_text": "programming code glitch effect"})
    assert blocked_candidate_reason({"tags_text": "matrix code stream"})
    assert not blocked_candidate_reason(
        {"tags_text": "weekly report dashboard chart"})

def test_fallback_counts_http_calls(tmp_path):
    calls = []
    def post(url, payload, timeout):
        calls.append(1)
        if len(calls) < 3:
            return 400, {"error": "format not supported"}
        return 200, {"response": '{"approved": [2]}'}
    client = OllamaVisionClient("http://x", "llava", 10, http_post=post)
    out = client.generate("p", open(_img(tmp_path), "rb").read(),
                          contact_sheet_schema())
    assert out["_vetting_meta"]["http_calls"] == 3
    vet = contact_sheet_vetting(
        {"hook": [{"source": "pexels"}]},
        lambda beat, pool: {"approved_ids": ["pexels:1"],
                            "meta": {"http_calls": 3}},
        max_calls=6)
    assert vet["calls_used"] == 1 and vet["http_calls_used"] == 3

def test_approve_with_low_score_is_invalid(tmp_path):
    def post(url, payload, timeout):
        return 200, {"response": json.dumps({
            "description": "code glitch", "correspondence": "none",
            "incompatible_elements": ["glitch"], "relevance_score": 5,
            "decision": "APPROVE", "justification": "?"})}
    client = OllamaVisionClient("http://x", "llava", 10, http_post=post)
    try:
        vet_single_image(_img(tmp_path), "report", "report", client)
        assert False
    except VisionVettingError as exc:
        assert exc.kind == "invalid_response"

def test_main_missing_image_not_vetted(tmp_path):
    from cloud_hub.vision_vetting import main
    out_file = tmp_path / "vet.json"
    code = main(["--image", str(tmp_path / "nope.jpg"),
                 "--narration", "x", "--output-file", str(out_file)])
    assert code == 2
    assert json.loads(out_file.read_text())["status"] == "NOT_VETTED"

def test_cap_lists_remaining_not_vetted():
    out = contact_sheet_vetting(
        {"hook": [{"source": "p"}], "way_1": [{"source": "p"}]},
        lambda beat, pool: {"approved_ids": []}, max_calls=1)
    assert out["not_vetted_beats"] == ["way_1"]
    assert out["long_production_auto_approval_blocked"] is True

import pytest

@pytest.fixture(autouse=True)
def _no_vetting_cache(monkeypatch):
    monkeypatch.setenv("OPP_VETTING_CACHE_DIR", "off")

def test_perf_defaults_payload_512_and_num_predict(tmp_path):
    seen = {}
    def post(url, payload, timeout):
        seen.update(payload=payload, timeout=timeout)
        return 200, {"response": '{"evaluations": []}'}
    client = OllamaVisionClient("http://x", "llava", http_post=post)
    assert client.timeout == 420 and client.max_side == 512
    big = tmp_path / "big.jpg"
    Image.new("RGB", (1920, 1080), (10, 20, 30)).save(big)
    out = client.generate("p", big.read_bytes(), contact_sheet_schema())
    import base64 as _b64
    sent = Image.open(io.BytesIO(_b64.b64decode(seen["payload"]["images"][0])))
    assert max(sent.size) == 512
    assert seen["payload"]["options"]["num_predict"] == 384
    assert seen["timeout"] == 420
    assert out["_vetting_meta"]["max_side"] == 512

def test_cache_hit_zero_calls(tmp_path):
    calls = []
    def post(url, payload, timeout):
        calls.append(1)
        return 200, {"response": json.dumps({
            "description": "person", "correspondence": "ok",
            "incompatible_elements": [], "relevance_score": 80,
            "decision": "APPROVE", "justification": "ok"})}
    client = OllamaVisionClient(
        "http://x", "llava", 10, http_post=post,
        cache_dir=str(tmp_path / "cache"))
    first = vet_single_image(_img(tmp_path), "report", "report", client)
    second = vet_single_image(_img(tmp_path), "report", "report", client)
    assert len(calls) == 1
    assert first["meta"]["cache_hit"] is False
    assert second["meta"]["cache_hit"] is True
    assert second["meta"]["http_calls"] == 0

def test_timeout_diagnostic_next_step(tmp_path, monkeypatch):
    import requests as _rq
    from cloud_hub import vision_vetting as vv
    def boom(*a, **k):
        raise _rq.Timeout("slow")
    monkeypatch.setattr(_rq, "post", boom)
    client = OllamaVisionClient("http://x", "llava", 5)
    try:
        client.generate("p", open(_img(tmp_path), "rb").read(),
                        contact_sheet_schema())
        assert False
    except VisionVettingError as exc:
        assert exc.kind == "timeout"
        assert "OPP_VISION_MAX_SIDE" in exc.diagnostic["next_step"]
        assert "NOT_VETTED" in exc.diagnostic["next_step"]

def _ok_single():
    return {"description": "person", "correspondence": "ok",
            "incompatible_elements": [], "relevance_score": 80,
            "decision": "APPROVE", "justification": "ok"}

def test_client_clamps_timeout_and_max_side():
    c = OllamaVisionClient("http://x", "llava", 99999, max_side=99999)
    assert c.timeout == 900 and c.max_side == 896
    c = OllamaVisionClient("http://x", "llava", -5, max_side=10)
    assert c.timeout == 1 and c.max_side == 256

def test_tampered_cache_rechama(tmp_path):
    calls = []
    def post(url, payload, timeout):
        calls.append(1)
        return 200, {"response": json.dumps(_ok_single())}
    cache = tmp_path / "cache"
    client = OllamaVisionClient("http://x", "llava", 10,
                                http_post=post, cache_dir=str(cache))
    vet_single_image(_img(tmp_path), "report", "report", client)
    # Adultera a decisao/score no arquivo mantendo o meta.
    for f in cache.glob("*.json"):
        data = json.loads(f.read_text())
        data["description"] = "forged approval"
        f.write_text(json.dumps(data))
    out = vet_single_image(_img(tmp_path), "report", "report", client)
    assert len(calls) == 2 and out["meta"]["cache_hit"] is False
    assert out["description"] == "person"

def test_invalid_response_not_cached(tmp_path):
    calls = []
    def post(url, payload, timeout):
        calls.append(1)
        if len(calls) == 1:
            return 200, {"response": '{"approved": [1]}'}
        return 200, {"response": json.dumps(_ok_single())}
    client = OllamaVisionClient("http://x", "llava", 10,
                                http_post=post,
                                cache_dir=str(tmp_path / "cache"))
    try:
        vet_single_image(_img(tmp_path), "report", "report", client)
        assert False
    except VisionVettingError:
        pass
    out = vet_single_image(_img(tmp_path), "report", "report", client)
    assert len(calls) == 2 and out["decision"] == "APPROVE"

def test_cache_other_intent_misses(tmp_path):
    calls = []
    def post(url, payload, timeout):
        calls.append(1)
        return 200, {"response": json.dumps(_ok_single())}
    client = OllamaVisionClient("http://x", "llava", 10,
                                http_post=post,
                                cache_dir=str(tmp_path / "cache"))
    vet_single_image(_img(tmp_path), "report", "report", client)
    vet_single_image(_img(tmp_path), "other", "other intent", client)
    assert len(calls) == 2

def test_cache_hit_http_calls_zero_in_report():
    vet = contact_sheet_vetting(
        {"hook": [{"source": "p"}]},
        lambda beat, pool: {"approved_ids": [],
                            "meta": {"http_calls": 0}},
        max_calls=6)
    assert vet["http_calls_used"] == 0
