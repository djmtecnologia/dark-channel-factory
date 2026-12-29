import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from cloud_hub.manual_dynamic import BEAT_VISUAL_INTENT
from cloud_hub.opportunity_production import LEAD_GENERIC_QUERIES, LEAD_RESCUE_QUERIES, ProductionConfig

def test_intents_are_lead_pain_not_subscriptions():
    for beat in ("hook","way_1","way_2","way_4"):
        t=BEAT_VISUAL_INTENT[beat].lower()
        assert "subscription" not in t and "invoice" not in t
        assert any(w in t for w in ("phone","customer","lead","message"))

def test_rescue_queries_lead_pain():
    allq=[q for v in LEAD_RESCUE_QUERIES.values() for q in v]+LEAD_GENERIC_QUERIES
    assert all("credit card" not in q and "subscription" not in q for q in allq)
    joined=" ".join(allq)
    for term in ("missed call","unanswered","waiting","small business owner"):
        assert term in joined
    for beat in ("hook","way_1","way_2","way_4"):
        assert len(LEAD_RESCUE_QUERIES[beat])>=3

def test_vetting_budget_covers_rounds(monkeypatch=None):
    os.environ.pop("OPP_DYNAMIC_VISION_MAX_CALLS",None)
    assert ProductionConfig().dynamic_vision_max_calls==24
