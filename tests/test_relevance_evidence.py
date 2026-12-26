import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_hub.manual_dynamic import (
    candidate_relevance, rescue_deficit, select_shot_candidates)

def cand(i, tags="smartphone calculator desk"):
    return {"source": "pexels", "source_asset_id": str(i),
            "asset_type": "video", "width": 1920, "tags_text": tags,
            "page_url": "https://x/smartphone-calculator",
            "download_url": "https://x/v.mp4",
            "preview_url": "https://x/p.jpg"}

def ev(cid, desc="person holding smartphone calculator reviewing "
                     "monthly subscription invoice costs"):
    return {"candidate_id": cid, "beat": "hook",
            "decision": "APPROVE", "description": desc,
            "correspondence": "matches subscription cost intent",
            "relevance_score": 90, "model": "llava",
            "image_sha256_sent": "a" * 64,
            "preview_sha256": "b" * 64}

SHOT = {"index": 5, "beat": "hook", "kind": "licensed",
        "query": "worried person reviewing bank statement charges",
        "narration_excerpt": "monthly subscription charges add up"}

def test_vetting_ok_low_query_relevance_completes():
    c = cand(1)
    assert candidate_relevance(c, SHOT) < 1.0
    sel, missing = select_shot_candidates(
        [SHOT], {"hook": [c]}, vetted_ids={"hook": {"pexels:1"}},
        vetting_evidence=[ev("pexels:1")])
    assert not missing and sel[0]["kind"] == "licensed", sel
    assert sel[0]["relevance_score"] >= 1.0
    assert sel[0]["evidence_relevance_score"] >= 1.0
    assert not sel[0].get("relevance_fallback_graphic")

def test_incompatible_evidence_does_not_create_relevance():
    c = cand(1, tags="beach sunset ocean")
    sel, _ = select_shot_candidates(
        [SHOT], {"hook": [c]}, vetted_ids={"hook": {"pexels:1"}},
        vetting_evidence=[{**ev("pexels:1",
                             desc="beach sunset ocean waves"),
                           "correspondence": "pretty scenery"}])
    assert sel[0].get("relevance_fallback_graphic"), sel

def test_no_evidence_no_relevance():
    c = cand(1)
    sel, _ = select_shot_candidates(
        [SHOT], {"hook": [c]}, vetted_ids={"hook": {"pexels:1"}})
    assert sel[0].get("relevance_fallback_graphic"), sel

def test_rescue_deficit_counts_fallback_even_when_approved_covers():
    d = rescue_deficit({"hook": 4, "way_1": 3}, {},
                       {"hook": {"a", "b", "c", "d"},
                        "way_1": {"e", "f", "g"}},
                       {"hook": 1, "way_1": 1})
    assert d == {"hook": 1, "way_1": 1}, d


def test_blocked_candidate_not_resurrected_by_evidence():
    c = cand(1, tags="subscribe button channel smartphone calculator")
    sel, _ = select_shot_candidates(
        [SHOT], {"hook": [c]}, vetted_ids={"hook": {"pexels:1"}},
        vetting_evidence=[ev("pexels:1")])
    assert sel[0].get("relevance_fallback_graphic"), sel

def test_evidence_of_other_candidate_does_not_count():
    c = cand(1)
    sel, _ = select_shot_candidates(
        [SHOT], {"hook": [c]}, vetted_ids={"hook": {"pexels:1"}},
        vetting_evidence=[ev("pexels:999")])
    assert sel[0].get("relevance_fallback_graphic"), sel

def test_single_weak_token_does_not_create_relevance():
    c = cand(1, tags="beach sunset ocean")
    sel, _ = select_shot_candidates(
        [SHOT], {"hook": [c]}, vetted_ids={"hook": {"pexels:1"}},
        vetting_evidence=[{**ev("pexels:1",
                             desc="monthly beach sunset"),
                           "correspondence": "nice monthly view"}])
    assert sel[0].get("relevance_fallback_graphic"), sel
    assert sel[0]["evidence_relevance_score"] is None

def test_rescue_deficit_malformed_counts():
    assert rescue_deficit({"hook": "x"}, {"hook": None},
                          {"hook": None}, {"hook": -2}) == {"hook": 0}
