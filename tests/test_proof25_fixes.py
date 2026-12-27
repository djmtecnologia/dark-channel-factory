import sys,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).parents[1]))
from cloud_hub.manual_dynamic import BLOCKLIST_VERSION,blocked_candidate_reason,vetting_description_blocked,contact_sheet_vetting,affiliate_qr_windows
import ast,os
_src=open(os.path.join(os.path.dirname(__file__),"..","desktop_node.py")).read();_tree=ast.parse(_src)
_nodes=[n for n in _tree.body if isinstance(n,ast.FunctionDef) and n.name=="qr_overlay_filter"]
_consts=[n for n in _tree.body if isinstance(n,ast.Assign) and getattr(n.targets[0],"id","").startswith("QR_")]
_ns={"os":os};exec(compile(ast.Module(body=_consts+_nodes,type_ignores=[]),"qr","exec"),_ns)
class desktop_node: qr_overlay_filter=staticmethod(_ns["qr_overlay_filter"])
def test_blocklist_v7():
 assert BLOCKLIST_VERSION==9
 for meta in ["code on monitor developer","masked person office","google icons screen","app icons on screen"]:
  assert blocked_candidate_reason({"tags_text":meta}),meta
 assert not blocked_candidate_reason({"tags_text":"person reviewing dashboard results"})
 assert vetting_description_blocked("person wearing a mask with google icons")
 assert not vetting_description_blocked("no google icons visible, generic dashboard")
 assert not vetting_description_blocked("dashboard without app icons")
def test_qr_windows():
 scenes=[{"duration_seconds":60,"way_number":1},{"duration_seconds":60,"way_number":4},{"duration_seconds":60,"way_number":5},{"duration_seconds":30,"section":"cta_affiliate"}]
 assert affiliate_qr_windows(scenes)==[[180,210]]  # so CTA final, nunca way_4/B-roll
 assert affiliate_qr_windows([{"duration_seconds":63,"way_number":1}],60)==[]  # prova sem CTA: sem QR
def test_qr_enable(tmp_path=None):
 import tempfile,os,struct,zlib
 d=tempfile.mkdtemp();p=os.path.join(d,"qr.png")
 # minimal png header enough for filter validation
 open(p,"wb").write(b"\x89PNG\r\n\x1a\n"+b"\x00\x00\x00\rIHDR"+(100).to_bytes(4,"big")+(100).to_bytes(4,"big")+b"\x08\x02\x00\x00\x00")
 f=desktop_node.qr_overlay_filter(p,1920,1080,windows=[[51,63],[180,210]])
 assert "enable='between(t,51.00,63.00)+between(t,180.00,210.00)'" in f
 assert desktop_node.qr_overlay_filter(p,windows=[]) is None
 assert desktop_node.qr_overlay_filter(None,windows=[[1,2]]) is None
def test_partial_problem_beats():
 cand={"hook":[{"source":"x","source_asset_id":"1"}]}
 def prov(beat,cands): return {"approved_ids":["x:1"],"evidence":[]}
 r=contact_sheet_vetting(cand,prov,max_calls=2)
 assert r["status"]=="partial" and r["not_vetted_beats"]==[]
 assert r["problem_beats"][0]["beat"]=="hook"
 assert r["problem_beats"][0]["kind"]=="incomplete_evidence"
 assert r["long_production_auto_approval_blocked"]

def test_blocklist_v7_no_false_positive():
 assert not blocked_candidate_reason({"tags_text":"developer reviewing dashboard on monitor"})
 assert not blocked_candidate_reason({"tags_text":"person using google screen research"})
 assert not blocked_candidate_reason({"tags_text":"dashboard icons screen"})
 assert not blocked_candidate_reason({"tags_text":"woman face mask skincare"})
 assert not vetting_description_blocked("dashboard with generic icons on screen")
 assert not vetting_description_blocked("woman applying face mask skincare")

def test_qr_windows_robust_and_scaled():
 assert affiliate_qr_windows([{"duration_seconds":"60","way_number":"4","section":"way_4"},{"duration_seconds":float("nan")},{"duration_seconds":30,"section":"cta_affiliate"}])==[[60,90]]
 assert affiliate_qr_windows([{"duration_seconds":"abc","way_number":4}])==[]

def test_incompatible_rejected_rest_ok():
 cand={"hook":[{"source":"x","source_asset_id":"1"},{"source":"x","source_asset_id":"2"}]}
 def ev(cid,desc): return {"candidate_id":cid,"description":desc,"correspondence":"matches","relevance_score":90,"decision":"APPROVE","model":"llava","image_sha256_sent":"a"*64,"preview_sha256":"b"*64}
 def prov(b,c): return {"approved_ids":["x:1","x:2"],"evidence":[ev("x:1","masked person"),ev("x:2","person dashboard")]}
 r=contact_sheet_vetting(cand,prov,max_calls=2)
 assert r["status"]=="ok" and r["problem_beats"]==[] and r["rejected_ids"]["hook"]==["x:1"]
 def prov2(b,c): return {"approved_ids":["x:1"],"evidence":[ev("x:1","masked person")]}
 r=contact_sheet_vetting(cand,prov2,max_calls=2)
 assert r["status"]=="partial" and r["problem_beats"][0]["kind"]=="no_approved_evidence"
 assert r["long_production_auto_approval_blocked"]
