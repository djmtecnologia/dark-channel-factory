import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cloud_hub.demo_contract import validate_demo_assets
from cloud_hub.manual_dynamic import proof_slice, contact_sheet_vetting
from cloud_hub.playbook_queue import bofu_checklist
from datetime import datetime, timezone

def _asset(tmp, scene="way_4_demo_34"):
    data=b"real-demo-bytes"; (tmp/"demos").mkdir(exist_ok=True)
    (tmp/"demos"/"make-demo.mp4").write_bytes(data)
    return {"scene_id":scene,"tool":"Make","provenance":"provided",
      "demo_kind":"workflow","workflow_steps":["run once","output ok"],
      "rights_declared":True,"path":"demos/make-demo.mp4",
      "sha256":hashlib.sha256(data).hexdigest()}

def test_demo_reuse_all_tool_scenes(tmp_path):
    shots=[{"scene_id":f"way_4_demo_{i}","tool":"Make","requires_demo":True} for i in range(34,42)]
    r=validate_demo_assets(shots,[_asset(tmp_path)],asset_root=tmp_path)
    assert r["ok"] and r["file_verified"] and len(r["satisfied"])==8
    assert sum(s["reused_for_scene"] for s in r["satisfied"])==7

def test_demo_reuse_hash_mismatch_fail_closed(tmp_path):
    a=_asset(tmp_path); a["sha256"]="0"*64
    shots=[{"scene_id":"way_4_demo_35","tool":"Make","requires_demo":True}]
    assert not validate_demo_assets(shots,[a],asset_root=tmp_path)["ok"]

def test_proof_includes_demo():
    script={"scenes":[{"section":"hook","narration":" ".join(["Hook sentence here now."]*20)},
                      {"section":"way_4","way_number":4,"narration":"Make runs the workflow and shows the result clearly today."}]}
    shots=[{"section":"hook","beat":"hook","duration_seconds":7.5,"index":i} for i in range(10)]+[{"section":"way_4","way_number":4,"beat":"way_4","duration_seconds":7.5,"index":34},{"section":"way_4","way_number":4,"beat":"way_4","duration_seconds":7.5,"index":35}]
    s,ps=proof_slice(script,shots,60,include_demo=True)
    assert s["proof_demo_included"] and any(p.get("proof_demo_excerpt") for p in ps)
    s2,ps2=proof_slice(script,shots,60,include_demo=False)
    assert not s2["proof_demo_included"]

def test_vetting_no_preview_after_approved_partial_not_not_vetted():
    cands=[{"source":"pexels","source_asset_id":str(i),"preview_url":f"https://x/{i}.jpg"} for i in range(4)]+[{"source":"pexels","source_asset_id":"np"}]
    calls={"n":0}
    def provider(beat,candidates):
        calls["n"]+=1
        if calls["n"]>1: raise RuntimeError("no_preview")
        ev=[{"candidate_id":f"pexels:{i}","model":"llava","decision":"APPROVE","description":"person working at desk clearly","correspondence":"matches beat intent","relevance_score":80,"image_sha256_sent":"a"*64,"preview_sha256":"b"*64} for i in range(3)]
        return {"approved_ids":[f"pexels:{i}" for i in range(3)],"shown_ids":[f"pexels:{i}" for i in range(4)],"evidence":ev}
    # provider error kind unknown -> use no-preview pool exhaustion path:
    r=contact_sheet_vetting({"way_1":cands},provider,max_calls=4,needed_by_beat={"way_1":4})
    assert r["status"]=="partial" and "way_1" not in r["not_vetted_beats"]
    assert r["problem_beats"][0]["kind"]=="insufficient_approved"

def test_bofu_cost_evidence_region_and_link_shown():
    plan={"format":"review","region":"en","criteria":["setup","workflow_result","limits","cost"],
      "products":[{"name":"Make","key":"Make","shown":True,"criteria":{c:"x" for c in ["setup","workflow_result","limits","cost"]},"worth_if":"repeats weekly","skip_if":"rare task",
        "cost_evidence":{"amount":9,"source":"https://www.make.com/pricing","checked_at":"2026-12-26","region":"BR"}}],
      "affiliate":{"product_key":"Make","url":"https://www.make.com/en/register?pc=derikmoretti"},
      "disclosure":"Affiliate disclosure: link in description","disclosure_surfaces":["on_screen","description","pinned_comment"],
      "qr_window":"cta","beats":[{"beat":"cta","qr_on_screen":True}]}
    r=bofu_checklist(plan,now=datetime(2026,12,26,tzinfo=timezone.utc))
    assert r["checks"]["cost_source_and_date"], r
    assert r["checks"]["affiliate_link_only_shown"], r

def test_demo_workflow_video_wins_over_image_and_unrelated_no_reuse(tmp_path):
    img=_asset(tmp_path); img.update({"demo_kind":"before_after","before":"manual x","after":"pronto y","path":"demos/a.jpg"})
    (tmp_path/"demos"/"a.jpg").write_bytes(b"real-demo-bytes")
    vid=_asset(tmp_path,scene="way_4_demo_38")
    shots=[{"scene_id":f"way_4_demo_{i}","tool":"Make","requires_demo":True} for i in range(34,42)]
    r=validate_demo_assets(shots,[img,vid],asset_root=tmp_path)
    assert r["ok"] and all(s["path"].endswith(".mp4") for s in r["satisfied"])
    bad=dict(vid,scene_id="hook_1")
    assert not validate_demo_assets(shots[:1],[bad],asset_root=tmp_path)["ok"]

def test_proof_demo_no_duplicate_and_long_sentence_excluded():
    script={"scenes":[{"section":"hook","narration":"Hook sentence here now."},
                      {"section":"way_4","way_number":4,"narration":"Make runs workflow today."}]}
    shots=[{"section":"hook","duration_seconds":7.5,"index":0},
           {"section":"way_4","way_number":4,"duration_seconds":7.5,"index":34}]
    s,_=proof_slice(script,shots,60,include_demo=True)
    assert [x["section"] for x in s["scenes"]].count("way_4")==1
    script["scenes"][1]["narration"]=" ".join(["word"]*100)+"."
    s2,_=proof_slice(script,shots,60,include_demo=True)
    assert not s2["proof_demo_included"]
