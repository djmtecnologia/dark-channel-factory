import io, sys
sys.path.insert(0, ".")
from cloud_hub.manual_dynamic import (OVERLAY_BAND, candidate_rank_score,
    closeup_penalty, contact_sheet_vetting, render_graphic_overlay,
    visual_theme, THEME_CAPS)

def test_card_discreto_margem_segura():
    x0,y0,x1,y1 = OVERLAY_BAND
    assert (y1-y0) <= 150 and y0 >= 60 and x0 >= 400 and x1 <= 1520
    from PIL import Image
    base = Image.new("RGB",(1920,1080),(200,180,160))
    out = Image.open(io.BytesIO(render_graphic_overlay(base,"WAY 1/7","STEP BY STEP")))
    # fora da faixa, topo/laterais intactos
    for xy in [(100,40),(960,40),(960,900)]:
        px=out.getpixel(xy)
        assert all(abs(a-b)<12 for a,b in zip(px,(200,180,160)))

def test_closeup_penalizado_pessoa_dashboard_preferido():
    shot={"beat":"way_1","way_number":1,"query":"software dashboard work"}
    hands={"tags_text":"hands typing keyboard closeup","page_url":"hands-keyboard","title":"hands keyboard"}
    person={"tags_text":"person dashboard software","page_url":"person-dashboard","title":"person dashboard"}
    assert closeup_penalty(hands) > closeup_penalty(person)
    assert candidate_rank_score(person,shot) > candidate_rank_score(hands,shot)
    assert visual_theme(hands)=="hands_closeup" and THEME_CAPS["hands_closeup"]==3

class ConnErr(Exception):
    kind="connection"
    diagnostic={"kind":"connection","detail":"refused","http_calls":1}

def test_vetagem_retry_transitorio_dentro_teto():
    calls={"n":0}
    def provider(beat,cands):
        calls["n"]+=1
        if calls["n"]==1: raise ConnErr("refused")
        return {"approved_ids":[],"rejected_ids":[],"evidence":[],"meta":{"http_calls":1}}
    r=contact_sheet_vetting({"hook":[{"source":"x","source_asset_id":"1"}]},provider,max_calls=12)
    assert calls["n"]==2 and r["calls_used"]==2 and r["not_vetted_beats"]==[]

def test_vetagem_connection_persistente_not_vetted_next_step():
    def provider(beat,cands): raise ConnErr("refused")
    r=contact_sheet_vetting({"hook":[{"source":"x","source_asset_id":"1"}]},provider,max_calls=12)
    assert r["status"]=="partial" and r["not_vetted_beats"]==["hook"]
    assert r["long_production_auto_approval_blocked"] is True
    assert "ollama run llava" in r["diagnostics"][0]["next_step"]

def test_qr_instrucao_instalacao_no_codigo():
    src=open("cloud_hub/opportunity_production.py").read()
    assert "pip install segno" in src and "install_command" in src
