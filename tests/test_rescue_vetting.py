import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_hub.manual_dynamic import merge_rescue_vetting, select_shot_candidates

def cand(i,tags="software dashboard report laptop"):
    return {"source":"pexels","source_asset_id":str(i),"asset_type":"video",
            "width":1920,"tags_text":tags,"page_url":"https://x/software-dashboard",
            "download_url":"https://x/v.mp4","preview_url":"https://x/p.jpg"}
def evidence(cid,desc="person reviewing dashboard report"):
    return {"candidate_id":cid,"decision":"APPROVE","description":desc,
            "correspondence":"matches report intent","relevance_score":90,
            "model":"llava","image_sha256_sent":"a"*64,"preview_sha256":"b"*64}
def base():
    return {"status":"ok","calls_used":2,"http_calls_used":2,
            "approved_ids":{"hook":{"pexels:1"}},"rejected_ids":{},
            "candidate_evidence":[],"problem_beats":[],"errors":[]}

def test_rescue_mask_rejected_never_selected():
    v=base(); new={"hook":[cand(2),cand(3)]}
    def provider(beat,cands):
        return {"approved_ids":["pexels:2","pexels:3"],
                "rejected_ids":[],
                "evidence":[evidence("pexels:2"),
                            evidence("pexels:3","masked person with google icons")],
                "meta":{"http_calls":1}}
    excluded=merge_rescue_vetting(v,new,provider,remaining_calls=2)
    assert excluded==["pexels:3"], excluded
    assert "pexels:3" in v["rejected_ids"]["hook"]
    shots=[{"index":1,"beat":"hook","kind":"licensed","query":"software dashboard report"}]
    sel,missing=select_shot_candidates(shots,new,vetted_ids=v["approved_ids"],
                                       excluded_ids=v["rejected_ids"])
    assert sel[0]["selected_asset"]["source_asset_id"]=="2"

def test_rescue_incomplete_evidence_excluded_partial():
    v=base(); new={"way_1":[cand(4)]}
    def provider(beat,cands):
        return {"approved_ids":["pexels:4"],"evidence":[],
                "meta":{"http_calls":1}}
    excluded=merge_rescue_vetting(v,new,provider,remaining_calls=1)
    assert excluded==["pexels:4"] and v["status"]=="partial"
    assert v["long_production_auto_approval_blocked"] is True
    assert v["problem_beats"]

def test_rescue_no_budget_excluded_not_vetted():
    v=base(); new={"hook":[cand(5)]}
    excluded=merge_rescue_vetting(v,new,lambda b,c:{},remaining_calls=0)
    assert excluded==["pexels:5"] and v["status"]=="partial"
    assert v["problem_beats"][0]["kind"]=="rescue_unvetted_excluded"

def test_no_approved_graphic_fallback_declared():
    shots=[{"index":1,"beat":"hook","kind":"licensed","query":"software dashboard report"}]
    sel,missing=select_shot_candidates(shots,{"hook":[cand(6)]},vetted_ids={})
    assert sel[0]["kind"]=="graphic" and sel[0]["relevance_fallback_graphic"]

if __name__=="__main__":
    for n,f in sorted(globals().items()):
        if n.startswith("test_"): f(); print(n,"ok")

def test_rescue_no_provider_partial_blocked():
    v=base(); excluded=merge_rescue_vetting(
        v,{"hook":[cand(7)]},None,remaining_calls=None)
    assert excluded==["pexels:7"] and v["status"]=="partial"
    assert v["long_production_auto_approval_blocked"] is True
    assert v["problem_beats"]

def test_rescue_approved_other_beat_still_excluded():
    v=base(); v["approved_ids"]={"way_1":{"pexels:8"}}
    def provider(beat,cands):
        return {"approved_ids":[],"evidence":[],
                "meta":{"http_calls":1}}
    excluded=merge_rescue_vetting(
        v,{"hook":[cand(8)]},provider,remaining_calls=1)
    assert excluded==["pexels:8"] and v["status"]=="partial"
