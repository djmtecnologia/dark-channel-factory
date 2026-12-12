"""Sprint 1 Global Viral Scout — cenários obrigatórios 1-5, 13, 14 + bordas.

Fixtures sintéticas no formato da YouTube Data API v3; nenhuma chamada real.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, select

from cloud_hub.global_viral_scout import (
    GlobalViralScout, MonitoringProfile, ScoutStore, downgrade,
    engagement_sanity, evaluate_video, fixture_transport,
    gvs_country_results, gvs_quota_ledger, gvs_snapshots, gvs_videos,
    legacy_default_us_profile, main, upgrade,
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
        cat_de, countries_with_results=("DE",), search_keyword="KI Business")).run(
        other, now=NOW, allow_inactive=True)  # template inativo exige opt-in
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
    # teto duro de 20 elegíveis/país: para de avaliar ao atingir o teto
    assert result["countries"]["US"]["candidates_found"] == 30
    assert result["countries"]["US"]["candidates_evaluated"] == 20
    assert result["countries"]["US"]["eligible"] == 20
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
    # dry-run não polui ranking/painel com vídeo fixture
    assert store.ranking("us_aibusinessus") == {}
    panel = store.panel_data("us_aibusinessus", NOW)
    assert panel["last_run"] is None and panel["absences"] == []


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
                               "recency", "niche_match",
                               "engagement_sanity_penalty"}
    assert components["engagement_sanity_penalty"] == 0  # legítimo: sem teto
    assert row["engagement_flag"] is None
    assert not row["suspicious_low_engagement"]


# --- Regressões do code review do PR #11 ---

def test_review_perfil_nao_baixa_regra_dura():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    for bad in (dict(min_views=999_999), dict(window_days=91),
                dict(max_eligible_per_country=21), dict(daily_search_cap=101),
                dict(retention_days=31), dict(target_countries=["USA"]),
                dict(primary_keywords=[])):
        with pytest.raises(ValueError):
            GlobalViralScout(store, transport=transport_for(cat)).run(
                profile(**bad), now=NOW)


def test_review_perfil_inativo_recusado():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    with pytest.raises(ValueError):
        GlobalViralScout(store, transport=transport_for(cat)).run(
            profile(active=False), now=NOW)


def test_review_seed_nao_sobrescreve_customizacao():
    store, _ = make_store()
    custom = MonitoringProfile(primary_keywords=["keyword do Derik"],
                               target_countries=["US"])
    store.upsert_profile(custom, NOW)
    store.seed_default_profiles(NOW)
    loaded = store.get_profile("us_aibusinessus")
    assert loaded.primary_keywords == ["keyword do Derik"]
    assert loaded.target_countries == ["US"]
    assert store.get_profile("de_kibusiness") is not None  # templates semeados


def test_review_payload_malformado_nao_derruba():
    bad = item("v1", "AI business", "abc", 10, likes="x", comments=None)
    bad["snippet"]["publishedAt"] = "2026-11-01T12:00:00"  # naive, sem tz
    bad["snippet"]["tags"] = "AI business"  # string, não lista
    bad["contentDetails"]["duration"] = "PT"  # inválida
    v = evaluate_video(profile(), bad, "AI business", NOW)
    assert v["views"] == 0 and v["likes"] is None and v["comments"] is None
    assert v["duration_seconds"] is None and not v["eligible"]
    ok = item("v2", "AI business", 2_000_000, 10)
    ok["snippet"]["publishedAt"] = "2026-12-01T12:00:00"  # naive = UTC
    ok["contentDetails"]["duration"] = "P1DT2H"
    v2 = evaluate_video(profile(), ok, "AI business", NOW)
    assert v2["eligible"] and v2["duration_seconds"] == 93600


def test_review_nicho_fronteira_de_palavra_e_idioma():
    p = profile(primary_keywords=["AI"], niche="AI", sub_niches=[])
    said = item("v1", "Said business weekly", 5_000_000, 5)
    said["snippet"]["description"] = "weekly show"
    said["snippet"]["tags"] = []
    assert not evaluate_video(p, said, "AI", NOW)["eligible"]
    en_us = item("v2", "AI business", 5_000_000, 5, lang="en-US")
    assert evaluate_video(profile(), en_us, "AI business", NOW)["eligible"]
    english = item("v3", "AI business", 5_000_000, 5, lang="english")
    v = evaluate_video(profile(), english, "AI business", NOW)
    assert not v["eligible"] and any("idioma" in r for r in v["reasons"])


def test_review_cache_acerta_entre_execucoes():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    transport = transport_for(cat)
    GlobalViralScout(store, transport=transport).run(profile(), now=NOW)
    calls_after_first = len(transport.calls)
    assert calls_after_first > 0
    # 1h depois publishedAfter mudou, mas o cache (TTL 6h) deve acertar
    result = GlobalViralScout(store, transport=transport).run(
        profile(), now=NOW + timedelta(hours=1))
    assert result["status"] == "completed"
    assert len(transport.calls) == calls_after_first
    assert result["quota_search_calls"] == 0


def test_review_erro_parcial_pais_continua():
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    inner = transport_for(cat, countries_with_results=("GB",))

    def transport(url, params):
        if url.endswith("/search") and params.get("regionCode") == "US":
            return 400, {"error": {"errors": [{"reason": "invalidParameter"}]}}
        return inner(url, params)

    p = profile(target_countries=["US", "GB"])
    result = GlobalViralScout(store, transport=transport).run(p, now=NOW)
    assert result["status"] == "partial"
    assert result["countries"]["US"]["absence"] is False  # erro != ausência
    assert result["countries"]["GB"]["eligible"] == 1


def test_review_quota_registra_pais_nao_executado():
    store, engine = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}
    p = profile(target_countries=["US", "GB"], daily_search_cap=0)
    result = GlobalViralScout(store, transport=transport_for(cat)).run(p, now=NOW)
    assert result["status"] == "partial"
    with engine.connect() as conn:
        rows = {r["target_country"]: r for r in
                conn.execute(select(gvs_country_results)).mappings().all()}
    assert set(rows) == {"US", "GB"}
    assert rows["GB"]["absence"] is False
    assert "não executado" in rows["GB"]["reason"]


def test_review_teto_candidatos_duro():
    store, _ = make_store()
    cat = {f"v{i}": item(f"v{i}", "AI business tools", 900_000, 10)
           for i in range(30)}
    result = GlobalViralScout(store, transport=transport_for(cat)).run(
        profile(max_candidates_per_country=20), now=NOW)
    assert result["countries"]["US"]["candidates_found"] == 20
    assert result["countries"]["US"]["candidates_evaluated"] == 20


def test_review_quota_concorrente_nao_fura_teto(tmp_path):
    import threading
    from sqlalchemy import create_engine as ce
    engine = ce(f"sqlite:///{tmp_path}/quota.db",
                connect_args={"check_same_thread": False, "timeout": 30})
    store = ScoutStore(engine)
    p = profile(daily_search_cap=5)
    results = []

    def reserve():
        results.append(store.reserve_quota(
            method="search.list", units=0, now=NOW, run_search_used=0,
            run_units_used=0, profile=p))

    threads = [threading.Thread(target=reserve) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 5
    assert store.quota_usage(NOW)["search_calls"] == 5


def test_review_views_bigint_e_ranking_retencao():
    from sqlalchemy import BigInteger
    assert isinstance(gvs_videos.c.views.type, BigInteger)
    store, _ = make_store()
    cat = {"v1": item("v1", "AI business tools", 3_000_000_000, 10)}
    GlobalViralScout(store, transport=transport_for(cat)).run(profile(), now=NOW)
    assert store.ranking("us_aibusinessus", now=NOW)["US"][0]["views"] == 3_000_000_000
    # metadado vencido não aparece no ranking mesmo sem expurgo
    assert store.ranking("us_aibusinessus", now=NOW + timedelta(days=31)) == {}


def test_review_template_escape_xss_e_cli():
    from pathlib import Path
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    templates = Path(__file__).resolve().parents[2] / "cloud_hub" / "templates"
    env = Environment(loader=FileSystemLoader(str(templates)),
                      autoescape=select_autoescape(["html"]))
    panel = {"last_run": None, "quota_today": {"search_calls": 0, "units": 0},
             "profile_key": "us_aibusinessus", "absences": [],
             "ranking": {"US": [{"url": "https://www.youtube.com/watch?v=v1",
                                  "title": "<script>alert(1)</script>",
                                  "channel_title": "<b>x</b>", "views": 2000000,
                                  "published_at": "2026-12-01", "score": 50.0}]}}
    html = env.get_template("global_viral_scout.html").render(panel=panel)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    empty = dict(panel, ranking={})
    html_empty = env.get_template("global_viral_scout.html").render(panel=empty)
    assert "python -m cloud_hub.global_viral_scout --dry-run" in html_empty


# --- Correção score/keywords (1ª execução live 2026-12-12) ---

# Exemplos reais da execução live: legítimos ~1,1–1,7% likes/views;
# suspeitos <=0,011% (provável view promovida/comprada).
REAL_EXAMPLES = [
    # (id, título, views, likes, comments, dias, duração, suspeito?)
    ("tilburyClaude", "I Started Again From Scratch Only Following Claude's Advice",
     3_940_154, "62429", "5045", 25, "PT27M30S", False),
    ("tilburyLazy", "I Tried The LAZIEST Way to Make Money With AI",
     11_633_071, "198888", "14794", 81, "PT33M19S", False),
    ("jayAnthropic", "Anthropic's Engineers Stopped Building AI Agents",
     1_535_827, "16818", "458", 18, "PT16M34S", False),
    ("lipskyX", "Starting a Solo AI Business Using The New X Subscription",
     10_546_701, "1173", "89", 43, "PT16M39S", True),
    ("aiJourney", "Dmitry Chernyshenko: AI Agents Are Changing How Business Grows",
     1_671_944, "1", "0", 13, "PT29S", True),
    ("bizInsider", "How AI Agents Are Changing Business Decision-Making",
     2_687_938, "121", None, 78, "PT4M3S", True),
]


def _real_item(spec):
    vid, title, views, likes, comments, days, duration, _ = spec
    it = item(vid, title, views, days, likes=likes, comments=comments)
    it["contentDetails"]["duration"] = duration
    return it


def test_fix_exemplos_reais_legitimos_acima_dos_suspeitos():
    evaluated = [evaluate_video(profile(), _real_item(s), "AI business", NOW)
                 for s in REAL_EXAMPLES]
    by_id = {v["video_id"]: v for v in evaluated}
    for spec in REAL_EXAMPLES:
        v = by_id[spec[0]]
        assert v["eligible"]  # suspeito continua elegível, só sinalizado
        if spec[7]:
            assert v["suspicious_low_engagement"]
            assert v["engagement_flag"] == "suspicious_low_engagement"
            assert v["engagement_flag_reason"]
            assert v["score"] <= 35
            assert v["score_components"]["engagement_sanity_penalty"] < 0
        else:
            assert v["engagement_flag"] is None
            assert v["score_components"]["engagement_sanity_penalty"] == 0
        # score explicável: componentes somam o score final
        assert abs(sum(v["score_components"].values()) - v["score"]) < 0.01
    ranking = sorted(evaluated, key=lambda v: -v["score"])
    assert [v["video_id"] for v in ranking[:3]] == [
        "tilburyClaude", "tilburyLazy", "jayAnthropic"]
    assert all(v["suspicious_low_engagement"] for v in ranking[3:])
    assert by_id["aiJourney"]["score"] <= 30  # curto + anômalo reforça


def test_fix_bordas_faixas_engajamento():
    views = 2_000_000
    # comentários em 0,05% (nem corroboram nem resgatam) isolam a faixa
    assert engagement_sanity(views, 1999, 1000)["level"] == "strong"    # 0,09995%
    assert engagement_sanity(views, 2000, 1000)["level"] == "moderate"  # 0,1% exato
    assert engagement_sanity(views, 5999, 1000)["level"] == "moderate"  # 0,29995%
    assert engagement_sanity(views, 6000, 1000)["level"] == "ok"        # 0,3% exato
    assert engagement_sanity(views, 0, 0)["level"] == "strong"           # likes=0 é evidência
    # moderado + comentários quase zero corrobora -> forte
    assert engagement_sanity(views, 4000, 10)["level"] == "strong"
    # moderado + comentários normais fica moderado (teto 55)
    s = engagement_sanity(views, 4000, 1000)
    assert s["level"] == "moderate" and s["score_cap"] == 55
    assert s["flag"] == "low_engagement"


def test_fix_likes_ausentes_e_comentarios_null_nao_condenam():
    sem_likes = item("v1", "AI business", 2_000_000, 10, likes=None)
    v = evaluate_video(profile(), sem_likes, "AI business", NOW)
    assert v["eligible"] and v["engagement_flag"] is None
    assert v["engagement_sanity"]["level"] == "unknown"
    assert v["score_components"]["engagement_sanity_penalty"] == 0
    sem_comentarios = item("v2", "AI business", 2_000_000, 10,
                           likes="50000", comments=None)
    v2 = evaluate_video(profile(), sem_comentarios, "AI business", NOW)
    assert v2["eligible"] and v2["engagement_flag"] is None


def test_fix_short_legitimo_nao_punido():
    short = item("v1", "AI business", 2_000_000, 10, likes="50000")
    short["contentDetails"]["duration"] = "PT29S"
    v = evaluate_video(profile(), short, "AI business", NOW)
    assert v["eligible"] and v["engagement_flag"] is None
    assert v["score_components"]["engagement_sanity_penalty"] == 0


def test_fix_dedup_keywords():
    p = profile(primary_keywords=["AI business", " ai  BUSINESS ",
                                  "AI tools", "AI TOOLS"])
    assert p.search_keywords() == ["AI business", "AI tools"]


def test_fix_alocacao_default_18_buscas_sem_duplicar():
    store, _ = make_store()
    p = MonitoringProfile()  # default: 6 keywords, US/GB/CA, orçamento 18
    assert len(p.search_keywords()) == 6
    assert len(set(k.casefold() for k in p.search_keywords())) == 6
    result = GlobalViralScout(store, transport=fixture_transport(NOW)).run(
        p, now=NOW, mode="dry_run")
    assert result["status"] == "completed"
    assert result["quota_search_calls"] == 18  # 6 keywords x 3 países
    assert result["search_slots_per_country"] == {"US": 6, "GB": 6, "CA": 6}
    for country in ("US", "GB", "CA"):
        queries = result["countries"][country]["queries"]
        assert queries == result["keywords_planned"]  # diversas, sem repetir


def test_fix_rotacao_keywords_cobre_conjunto():
    store, _ = make_store()
    seen = []

    def transport(url, params):
        if url.endswith("/search"):
            seen.append(params["q"])
            return 200, {"items": []}
        return 200, {"items": []}

    p = profile(target_countries=["US", "GB"], run_search_budget=4,
                primary_keywords=["kw1", "kw2", "kw3", "kw4"])
    scout = GlobalViralScout(store, transport=transport)
    r1 = scout.run(p, now=NOW)
    r2 = scout.run(p, now=NOW + timedelta(hours=7))   # após TTL do cache
    r3 = scout.run(p, now=NOW + timedelta(hours=14))
    assert r1["keywords_planned"] == ["kw1", "kw2"]
    assert r2["keywords_planned"] == ["kw3", "kw4"]  # cobre sem repetir
    assert r3["keywords_planned"] == ["kw1", "kw2"]  # só repete após cobrir
    assert r1["quota_search_calls"] == r2["quota_search_calls"] == 4
    assert seen == ["kw1", "kw2", "kw1", "kw2",
                    "kw3", "kw4", "kw3", "kw4",
                    "kw1", "kw2", "kw1", "kw2"]


def test_fix_video_achado_por_duas_keywords_nao_duplica():
    store, engine = make_store()
    cat = {"v1": item("v1", "AI business tools", 2_000_000, 30)}

    def transport(url, params):
        if url.endswith("/search"):
            return 200, {"items": [{"id": {"videoId": "v1"}}]}
        return 200, {"items": [cat["v1"]]}

    p = profile(primary_keywords=["AI business", "make money with AI"])
    result = GlobalViralScout(store, transport=transport).run(p, now=NOW)
    assert result["countries"]["US"]["candidates_found"] == 1
    with engine.connect() as conn:
        rows = conn.execute(select(gvs_videos)).mappings().all()
    assert len(rows) == 1
    assert rows[0]["query_keyword"] == "AI business"  # 1ª que encontrou


def test_fix_seed_atualiza_default_antigo_mas_nao_customizacao():
    store, _ = make_store()
    store.upsert_profile(legacy_default_us_profile(), NOW)
    store.seed_default_profiles(NOW)
    loaded = store.get_profile("us_aibusinessus")
    assert loaded.config_version == 2
    assert loaded.search_keywords() == MonitoringProfile().search_keywords()
    assert loaded.max_candidates_per_country == 300
    # customização (qualquer diferença do default antigo) é preservada
    store2, _ = make_store()
    custom = legacy_default_us_profile()
    custom.primary_keywords = ["keyword do Derik"]
    store2.upsert_profile(custom, NOW)
    store2.seed_default_profiles(NOW)
    assert store2.get_profile("us_aibusinessus").primary_keywords == [
        "keyword do Derik"]


def test_fix_rescore_sem_api_rebaixa_suspeito():
    store, engine = make_store()
    cat = {s[0]: _real_item(s) for s in REAL_EXAMPLES}
    GlobalViralScout(store, transport=transport_for(cat)).run(profile(), now=NOW)
    # simula o estado pré-correção: suspeito no topo, sem flag
    import json as _json
    with engine.begin() as conn:
        conn.execute(gvs_videos.update().where(
            gvs_videos.c.video_id == "lipskyX").values(
            score=76.8, suspicious_low_engagement=False, engagement_flag=None,
            engagement_flag_reason=None, likes_ratio=None,
            score_components_json=_json.dumps(
                {"views_log": 40.0, "velocity_proxy": 30.0,
                 "engagement": 0.04, "recency": 5.09, "niche_match": 1.67})))
    usage_before = store.quota_usage(NOW)
    out = store.rescore_profile("us_aibusinessus")
    assert out["rescored"] == 6 and out["flagged"] == 3
    assert store.quota_usage(NOW) == usage_before  # quota zero
    ranking = store.ranking("us_aibusinessus")["US"]
    assert ranking[0]["video_id"] == "tilburyClaude"
    lipsky = [v for v in ranking if v["video_id"] == "lipskyX"][0]
    assert lipsky["score"] <= 35 and lipsky["suspicious_low_engagement"]
    assert lipsky["engagement_flag"] == "suspicious_low_engagement"
    assert lipsky["eligible"]  # continua elegível e visível
    panel = store.panel_data("us_aibusinessus", NOW)
    assert panel["ranking"]["US"][0]["engagement_flag"] is None


def test_fix_cli_seed_rescore_sem_live(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    db = tmp_path / "gvs.db"
    engine = create_engine(f"sqlite:///{db}")
    store = ScoutStore(engine)
    store.upsert_profile(legacy_default_us_profile(), NOW)
    cat = {s[0]: _real_item(s) for s in REAL_EXAMPLES[:4]}
    GlobalViralScout(store, transport=transport_for(cat)).run(
        legacy_default_us_profile(), now=NOW)
    # --seed-profiles --rescore: atualiza default antigo e reavalia,
    # sem chave e sem disparar execução live
    rc = main(["--db-url", f"sqlite:///{db}", "--seed-profiles", "--rescore"])
    assert rc == 0
    out = capsys.readouterr().out
    assert '"quota_search_calls": 0' in out
    loaded = store.get_profile("us_aibusinessus")
    assert loaded.config_version == 2
    assert len(loaded.search_keywords()) == 6


def test_fix_migration_adiciona_colunas_em_banco_antigo():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE gvs_videos (id VARCHAR(36) PRIMARY KEY, "
            "profile_key VARCHAR(64), video_id VARCHAR(32), "
            "target_country VARCHAR(2), score FLOAT)")
    upgrade(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("gvs_videos")}
    assert {"suspicious_low_engagement", "engagement_flag",
            "engagement_flag_reason", "likes_ratio",
            "comments_ratio"} <= cols
    assert "gvs_state" in inspect(engine).get_table_names()
    upgrade(engine)  # idempotente


def test_fix_template_mostra_flag_escapada():
    from pathlib import Path
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    templates = Path(__file__).resolve().parents[2] / "cloud_hub" / "templates"
    env = Environment(loader=FileSystemLoader(str(templates)),
                      autoescape=select_autoescape(["html"]))
    panel = {"last_run": None, "quota_today": {"search_calls": 0, "units": 0},
             "profile_key": "us_aibusinessus", "absences": [],
             "ranking": {"US": [{"url": "https://www.youtube.com/watch?v=v1",
                                  "title": "AI business", "channel_title": "X",
                                  "views": 10546701, "published_at": "2026-10-29",
                                  "score": 35.0, "query_keyword": "AI business",
                                  "likes_ratio": 0.000111,
                                  "engagement_flag": "suspicious_low_engagement",
                                  "engagement_flag_reason": "<b>likes/views 0.011%</b>"}]}}
    html = env.get_template("global_viral_scout.html").render(panel=panel)
    assert "suspicious_low_engagement" in html
    assert "<b>likes/views" not in html and "&lt;b&gt;" in html


# --- Code review PR #12: regressões ---

def test_review_estatistica_malformada_nao_quebra_score():
    # likes/comments negativos são malformados (desconhecido), não
    # evidência: nada de componente -75 nem flag por ratio negativo.
    neg = item("v1", "AI business", 2_000_000, 10,
               likes="-500000", comments="-100")
    v = evaluate_video(profile(), neg, "AI business", NOW)
    assert v["likes"] is None and v["comments"] is None
    assert v["engagement_flag"] is None
    assert v["engagement_sanity"]["level"] == "unknown"
    assert all(0 <= c <= 40 for c in v["score_components"].values())
    assert abs(sum(v["score_components"].values()) - v["score"]) < 0.01
    assert engagement_sanity(-100, 10, 10)["level"] == "unknown"
    assert engagement_sanity(2_000_000, True, 10)["level"] == "unknown"
    assert engagement_sanity(0, 0, 0)["level"] == "unknown"
    assert engagement_sanity(2_000_000, 100, 0, duration_seconds=-5)["score_cap"] == 35


def test_review_comentarios_altos_atenuam_sinal():
    views = 2_000_000
    # polêmico legítimo: likes moderados + conversa alta -> sem flag
    assert engagement_sanity(views, 4000, 40000)["level"] == "ok"
    # borda exata do resgate: comments/views 0,1%
    assert engagement_sanity(views, 4000, 2000)["level"] == "ok"
    assert engagement_sanity(views, 4000, 1999)["level"] == "moderate"
    # forte + conversa alta atenua para moderado (não limpa de vez)
    s = engagement_sanity(views, 1000, 40000)
    assert s["level"] == "moderate" and s["score_cap"] == 55
    assert s["flag"] == "low_engagement" and "atenuam" in s["reason"]
    # suspeito real (Lipsky) segue forte: comentários ~0,0008%
    assert engagement_sanity(10_546_701, 1173, 89)["level"] == "strong"


def test_review_dedup_keywords_sem_acento():
    p = profile(primary_keywords=["Inteligência Artificial",
                                  "inteligencia artificial", "AI business"])
    assert p.search_keywords() == ["Inteligência Artificial", "AI business"]


def test_review_rotacao_nao_avanca_em_falha_parcial():
    store, _ = make_store()

    def transport(url, params):
        if url.endswith("/search") and params.get("regionCode") == "GB":
            return 500, {"error": {"errors": [{"reason": "backendError"}]}}
        return 200, {"items": []}

    p = profile(target_countries=["US", "GB"], run_search_budget=2,
                primary_keywords=["kw1", "kw2", "kw3", "kw4"])
    scout = GlobalViralScout(store, transport=transport, sleep=lambda s: None)
    r = scout.run(p, now=NOW)
    assert r["status"] == "partial"
    # GB nunca cobriu kw1: cursor não pode pular para kw2
    assert store.get_state("keyword_cursor:us_aibusinessus") is None


def test_review_teto_elegiveis_nao_gasta_unidade_em_lote_novo():
    store, _ = make_store()
    calls = []

    def transport(url, params):
        calls.append(url)
        items = [item(vid, "AI business", 2_000_000, 10)
                 for vid in params["id"].split(",")]
        return 200, {"items": items}

    p = profile(max_eligible_per_country=1)
    scout = GlobalViralScout(store, transport=transport)
    eligible = []
    ids = [f"v{i}" for i in range(120)]
    scout._evaluate_batch(p, "US", "run1", NOW, ids,
                          {i: "AI business" for i in ids}, eligible)
    assert len(eligible) == 1
    assert scout.units_used == 1  # 1 lote, não 3


def test_review_rescore_componentes_malformados_e_idempotente():
    store, engine = make_store()
    import json as _json
    with engine.begin() as conn:
        conn.execute(gvs_videos.insert().values(
            id="x1", profile_key="us_aibusinessus", video_id="v1",
            target_country="US", title="AI business", views=10_546_701,
            likes=1173, comments=89, duration_seconds=999, eligible=True,
            score=76.8, last_seen_at=NOW,
            score_components_json=_json.dumps(
                {"views_log": 40.0, "velocity_proxy": 30.0, "junk": True,
                 "txt": "50", "nan": float("nan")})))
    out1 = store.rescore_profile("us_aibusinessus")
    with engine.connect() as conn:
        row1 = dict(conn.execute(select(gvs_videos)).mappings().first())
    out2 = store.rescore_profile("us_aibusinessus")
    with engine.connect() as conn:
        row2 = dict(conn.execute(select(gvs_videos)).mappings().first())
    assert out1["flagged"] == out2["flagged"] == 1
    assert row1["score"] == row2["score"] <= 35  # idempotente
    assert row1["suspicious_low_engagement"]
    comps = _json.loads(row2["score_components_json"])
    assert abs(sum(v for v in comps.values()
                   if isinstance(v, (int, float))
                   and not isinstance(v, bool)) - row2["score"]) < 0.01
