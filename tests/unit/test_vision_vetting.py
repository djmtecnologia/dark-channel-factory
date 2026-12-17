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
    assert out["decision"] == "APPROVE" and out["meta"]["pixels_analyzed"]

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
