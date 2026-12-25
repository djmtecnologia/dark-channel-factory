import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_hub.manual_dynamic import contact_sheet_vetting

def cand(i):
    return {"source": "pexels", "source_asset_id": str(i),
            "asset_type": "video", "width": 1920,
            "tags_text": "software dashboard report laptop",
            "page_url": "https://x/software-dashboard",
            "download_url": "https://x/v.mp4",
            "preview_url": "https://x/p.jpg"}

def ev(cid):
    return {"candidate_id": cid, "decision": "APPROVE",
            "description": "person reviewing dashboard report",
            "correspondence": "matches report intent",
            "relevance_score": 90, "model": "llava",
            "image_sha256_sent": "a" * 64,
            "preview_sha256": "b" * 64}

def sheet_provider(seen):
    """Folha de 4 previews novos, aprova so 1 por rodada."""
    def provider(beat, cands):
        picks = cands[:4]
        ids = [f"pexels:{c['source_asset_id']}" for c in picks]
        seen.append((beat, list(ids)))
        return {"approved_ids": ids[:1], "rejected_ids": ids[1:],
                "shown_ids": ids, "evidence": [ev(ids[0])],
                "meta": {"http_calls": 1}}
    return provider

def test_rounds_complete_after_one_approved_per_sheet():
    pool = {"hook": [cand(i) for i in range(1, 30)],
            "way_1": [cand(i) for i in range(101, 130)]}
    seen = []
    r = contact_sheet_vetting(pool, sheet_provider(seen), max_calls=12,
                              needed_by_beat={"hook": 3, "way_1": 3})
    assert r["status"] == "ok", r["problem_beats"]
    assert r["calls_used"] == 6 and r["rounds_by_beat"] == {
        "hook": 3, "way_1": 3}
    assert len(r["approved_ids"]["hook"]) == 3
    assert len(r["approved_ids"]["way_1"]) == 3
    shown = [i for _b, ids in seen for i in ids]
    assert len(shown) == len(set(shown)) == 24  # nunca repete preview
    assert not r["long_production_auto_approval_blocked"]

def test_cap_exhausted_partial_problem_beats():
    pool = {"hook": [cand(i) for i in range(1, 30)],
            "way_1": [cand(i) for i in range(101, 130)]}
    seen = []
    r = contact_sheet_vetting(pool, sheet_provider(seen), max_calls=2,
                              needed_by_beat={"hook": 3, "way_1": 3})
    assert r["status"] == "partial" and r["calls_used"] == 2
    kinds = {p["beat"]: p["kind"] for p in r["problem_beats"]}
    assert kinds == {"hook": "insufficient_approved",
                     "way_1": "insufficient_approved"}, kinds
    assert r["long_production_auto_approval_blocked"]

def test_rejected_never_reshown_and_pool_exhausted():
    pool = {"hook": [cand(i) for i in range(1, 9)]}
    seen = []
    r = contact_sheet_vetting(pool, sheet_provider(seen), max_calls=12,
                              needed_by_beat={"hook": 5})
    assert r["status"] == "partial"
    assert r["problem_beats"][0]["kind"] == "insufficient_approved"
    assert "pool" in r["problem_beats"][0]["detail"]
    shown = [i for _b, ids in seen for i in ids]
    assert len(shown) == len(set(shown)) == 8
    assert len(r["approved_ids"]["hook"]) == 2


def test_approved_not_in_shown_ids_never_reshown():
    pool = {"hook": [cand(i) for i in range(1, 20)]}
    seen = []
    def provider(beat, cands):
        picks = cands[:4]
        ids = [f"pexels:{c['source_asset_id']}" for c in picks]
        seen.append(list(ids))
        # shown_ids omite o aprovado: nao pode reaparecer
        return {"approved_ids": ids[:1], "rejected_ids": ids[1:],
                "shown_ids": ids[1:], "evidence": [ev(ids[0])],
                "meta": {"http_calls": 1}}
    r = contact_sheet_vetting(pool, provider, max_calls=12,
                              needed_by_beat={"hook": 3})
    assert r["status"] == "ok", r["problem_beats"]
    shown = [i for ids in seen for i in ids]
    assert len(shown) == len(set(shown))

if __name__ == "__main__":
    for n, f in sorted(globals().items()):
        if n.startswith("test_"):
            f(); print(n, "ok")
