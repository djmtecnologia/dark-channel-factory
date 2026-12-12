"""Sprint 1 Global Viral Scout — cenários obrigatórios 1-5, 13, 14 + bordas.

Fixtures sintéticas no formato da YouTube Data API v3; nenhuma chamada real.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, select

from cloud_hub.global_viral_scout import (
    GlobalViralScout, MonitoringProfile, ScoutStore, downgrade,
    evaluate_video, fixture_transport, gvs_country_results, gvs_quota_ledger,
    gvs_snapshots, gvs_videos, upgrade,
)

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


def make_store():
    engine = create_engine("sqlite:///:memory:")
    return ScoutStore(engine), engine


def item(vid, title, views, days_ago, lang="en", likes="50000", comments="2000"):
    return {
        "id": vid,
        "snippet": {
            "title": title, "description": "AI business", "channelId": "UCx",
            "channelTitle": "Canal X",
            "publishedAt": (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "defaultAudioLanguage": lang, "tags": ["AI business"],
        },
        "statistics": {"viewCount": str(views), "likeCount": likes,
                       "commentCount": comments},
        "contentDetails": {"duration": "PT10M"},
    }


def transport_for(catalog, countries_with_results=("US",), page_tokens=None, search_keyword="AI business"):
    """catalog: {video_id: item}. search devolve todos na 1ª keyword/página."""
    calls = []

    def transport(url, params):
        calls.append((url, dict(params)))
        if url.endswith("/search"):
            if params.get("regionCode") not in countries_with_results:
                return 200, {"items": []}
            token = params.get("pageToken")
            if page_tokens is not None:
                ids = page_tokens.get(token, [])
                nxt = "p2" if token is None and "p2" in page_tokens else None
                payload = {"items": [{"id": {"videoId": v}} for v in ids]}
                if nxt:
                    payload["nextPageToken"] = nxt
                return 200, payload
            if params.get("q") != search_keyword:
                return 200, {"items": []}
            return 200, {"items": [{"id": {"videoId": v}} for v in catalog]}
        if url.endswith("/videos"):
            return 200, {"items": [catalog[v] for v in params["id"].split(",")
                                   if v in catalog]}
        return 404, {}

    transport.calls = calls
    return transport


def profile(**kw):
    base = dict(target_countries=["US"], primary_keywords=["AI business"],
                secondary_keywords=[])
    base.update(kw)
    return MonitoringProfile(**base)


# Cenário 1: 2M views / 30 dias -> elegível
def test_cenario1_elegivel():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    result = GlobalViralScout(store, transport=transport_for(cat)).run(
        profile(), now=NOW, mode="live")
    assert result["status"] == "completed"
    ranking = store.ranking("us_aibusinessus")
    assert [v["video_id"] for v in ranking["US"]] == ["v1"]
    assert ranking["US"][0]["views"] == 2_000_000


# Cenário 2: 900k -> inelegível, fora do ranking
def test_cenario2_900k_inelegivel():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 900_000, 10)}
    GlobalViralScout(store, transport=transport_for(cat)).run(profile(), now=NOW)
    assert store.ranking("us_aibusinessus") == {}


# Cenário 3: 2M / 150 dias -> inelegível por janela
def test_cenario3_fora_da_janela():
    v = evaluate_video(profile(), item("v1", "AI business", 2_000_000, 150),
                       "AI business", NOW)
    assert not v["eligible"] and any("janela" in r for r in v["reasons"])


# Cenário 4: nicho incompatível -> inelegível
def test_cenario4_nicho_incompativel():
    bad = item("v1", "Best football goals compilation", 5_000_000, 5)
    bad["snippet"]["description"] = "sports highlights"
    bad["snippet"]["tags"] = ["football"]
    v = evaluate_video(profile(), bad, "AI business", NOW)
    assert not v["eligible"] and "nicho_incompativel" in v["reasons"]


# Cenário 5: país sem resultados registra ausência sem baixar limiar
def test_cenario5_ausencia_registrada():
    store, engine = make_store()
    cat = {"v1": item("v1", "AI business tools", 900_000, 10)}
    p = profile(target_countries=["US", "GB"])
    result = GlobalViralScout(store, transport=transport_for(cat)).run(p, now=NOW)
    assert result["countries"]["GB"]["absence"] is True
    assert result["countries"]["US"]["absence"] is True  # 900k não entra
    with engine.connect() as conn:
        rows = conn.execute(select(gvs_country_results)).mappings().all()
    assert len(rows) == 2
    assert all(r["absence"] and r["min_views"] == 1_000_000 for r in rows)
    assert all("NÃO reduzido" in r["reason"] for r in rows)


# Cenário 13: reprocessamento idempotente (sem duplicar vídeo; snapshot novo)
def test_cenario13_idempotencia():
    store, engine = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    scout = GlobalViralScout(store, transport=transport_for(cat))
    scout.run(profile(), now=NOW)
    cat["v1"] = item("v1", "AI business tools", 2_500_000, 30)
    scout2 = GlobalViralScout(store, transport=transport_for(cat))
    scout2.run(profile(), now=NOW + timedelta(hours=7))  # após TTL do cache
    with engine.connect() as conn:
        videos = conn.execute(select(gvs_videos)).mappings().all()
        snaps = conn.execute(select(gvs_snapshots)).mappings().all()
    assert len(videos) == 1 and videos[0]["views"] == 2_500_000
    assert len(snaps) == 2  # histórico de coleta preservado


# Cenário 14: dois canais/nichos não misturam perfis/resultados
def test_cenario14_dois_canais_isolados():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    GlobalViralScout(store, transport=transport_for(cat)).run(profile(), now=NOW)
    other = MonitoringProfile(
        profile_key="de_kibusiness", channel_handle="@KIBusiness-AL",
        language="de", niche="KI Business", primary_keywords=["KI Business"],
        secondary_keywords=[], target_countries=["DE"], active=False)
    cat_de = {"v2": item("v2", "KI Business Tools", 3_000_000, 20, lang="de")}
    cat_de["v2"]["snippet"]["description"] = "KI Business"
    cat_de["v2"]["snippet"]["tags"] = ["KI Business"]
    GlobalViralScout(store, transport=transport_for(
        cat_de, countries_with_results=("DE",), search_keyword="KI Business")).run(other, now=NOW)
    assert [v["video_id"] for v in store.ranking("us_aibusinessus")["US"]] == ["v1"]
    assert [v["video_id"] for v in store.ranking("de_kibusiness")["DE"]] == ["v2"]


# Bordas: exatamente 1.000.000 inelegível; exatamente 90 dias elegível
def test_borda_1m_exato_inelegivel():
    v = evaluate_video(profile(), item("v1", "AI business", 1_000_000, 10),
                       "AI business", NOW)
    assert not v["eligible"]
    v2 = evaluate_video(profile(), item("v1", "AI business", 1_000_001, 10),
                        "AI business", NOW)
    assert v2["eligible"]


def test_borda_90_dias_inclusiva():
    v = evaluate_video(profile(), item("v1", "AI business", 2_000_000, 90),
                       "AI business", NOW)
    assert v["eligible"]  # publicado exatamente no corte entra
    v2 = evaluate_video(profile(), item("v1", "AI business", 2_000_000, 90.01),
                        "AI business", NOW)
    assert not v2["eligible"]


# Quota: orçamento estouraria -> API não é chamada
def test_quota_orcamento_nao_chama_api():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    transport = transport_for(cat)
    p = profile(run_search_budget=0)
    result = GlobalViralScout(store, transport=transport).run(p, now=NOW)
    assert result["status"] == "partial"
    assert transport.calls == []
    assert result["quota_search_calls"] == 0


def test_quota_teto_diario_respeitado():
    store, engine = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    p = profile(daily_search_cap=1, primary_keywords=["AI business", "AI tools"])
    GlobalViralScout(store, transport=transport_for(cat)).run(p, now=NOW)
    usage = store.quota_usage(NOW)
    assert usage["search_calls"] == 1  # segunda keyword não chamou search


# quotaExceeded da API para a execução, sem retry
def test_quota_exceeded_para_execucao():
    store, _ = make_store()
    calls = []

    def transport(url, params):
        calls.append(url)
        return 403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}

    result = GlobalViralScout(store, transport=transport).run(profile(), now=NOW)
    assert result["status"] == "stopped_quota"
    assert len(calls) == 1


def test_auth_invalida_para_execucao():
    store, _ = make_store()

    def transport(url, params):
        return 400, {"error": {"errors": [{"reason": "keyInvalid"}]}}

    result = GlobalViralScout(store, transport=transport).run(profile(), now=NOW)
    assert result["status"] == "stopped_auth"


def test_retry_transitorio_conta_quota():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    inner = transport_for(cat)
    state = {"failed": False}

    def transport(url, params):
        if url.endswith("/search") and not state["failed"]:
            state["failed"] = True
            return 503, {}
        return inner(url, params)

    result = GlobalViralScout(store, transport=transport,
                              sleep=lambda s: None).run(profile(), now=NOW)
    assert result["status"] == "completed"
    assert result["quota_search_calls"] == 2  # tentativa + retry, ambos contados


# Paginação + limite de 20 elegíveis/país
def test_paginacao_e_limite_20():
    store, _ = make_store()
    cat = {f"v{i}": item(f"v{i}", "AI business tools", 2_000_000 + i, 10)
           for i in range(30)}
    pages = {None: [f"v{i}" for i in range(15)],
             "p2": [f"v{i}" for i in range(15, 30)]}
    result = GlobalViralScout(store, transport=transport_for(
        cat, page_tokens=pages)).run(profile(), now=NOW)
    assert result["countries"]["US"]["candidates_evaluated"] == 30
    assert len(store.ranking("us_aibusinessus")["US"]) == 20


# Migration up/down
def test_migration_up_down():
    engine = create_engine("sqlite:///:memory:")
    upgrade(engine)
    tables = set(inspect(engine).get_table_names())
    assert {"gvs_profiles", "gvs_runs", "gvs_videos", "gvs_snapshots",
            "gvs_country_results", "gvs_quota_ledger", "gvs_api_cache"} <= tables
    upgrade(engine)  # idempotente
    downgrade(engine)
    assert not [t for t in inspect(engine).get_table_names() if t.startswith("gvs_")]


# Retenção 30 dias
def test_retencao_30_dias():
    store, engine = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    GlobalViralScout(store, transport=transport_for(cat)).run(profile(), now=NOW)
    counts = store.purge_expired(NOW + timedelta(days=31))
    assert counts["videos"] == 1 and counts["snapshots"] == 1
    assert store.ranking("us_aibusinessus") == {}
    with engine.connect() as conn:  # ledger de quota (agregado) permanece
        assert conn.execute(select(gvs_quota_ledger)).first() is not None


# Dry-run com fixtures: sem tocar ledger real de quota
def test_dry_run_fixtures_sem_quota_real():
    store, _ = make_store()
    p = MonitoringProfile()  # default US/GB/CA
    result = GlobalViralScout(store, transport=fixture_transport(NOW)).run(
        p, now=NOW, mode="dry_run")
    assert result["status"] == "completed" and result["shadow_mode"] is True
    assert result["countries"]["US"]["eligible"] == 1
    assert result["countries"]["GB"]["absence"] is True
    assert store.quota_usage(NOW) == {"search_calls": 0, "units": 0}


# Score explicável e proveniência (país-alvo, não origem)
def test_score_e_proveniencia():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    GlobalViralScout(store, transport=transport_for(cat)).run(profile(), now=NOW)
    row = store.ranking("us_aibusinessus")["US"][0]
    assert row["target_country"] == "US"
    assert row["query_keyword"] == "AI business"
    assert row["url"].endswith("watch?v=v1")
    assert 0 < row["score"] <= 100
    import json
    components = json.loads(row["score_components_json"])
    assert set(components) == {"views_log", "velocity_proxy", "engagement",
                               "recency", "niche_match"}
