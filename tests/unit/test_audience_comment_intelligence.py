"""Sprint 3 Audience Comment Intelligence — fixtures/mocks, rede zero.

Nenhuma chamada real a YouTube/Ollama/OpenRouter: transport e LLM são
injetados; quota/custo reais = 0.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import OperationalError

from cloud_hub.global_viral_scout import (
    MonitoringProfile, ScoutStore, gvs_quota_ledger, gvs_state,
)
from cloud_hub.audience_comment_intelligence import (
    CLASSIFIER_VERSION, AudienceBlocked, AudienceCommentIntelligence,
    AudienceConfig, aci_comments, aci_demands, aci_runs, build_demands,
    classify_comment, demand_score, downgrade, is_ambiguous, main,
    mark_duplicates, spam_reason, suggested_angle, top_demand_for_video,
    upgrade,
)

NOW = datetime(2026, 12, 13, 15, 0, tzinfo=timezone.utc)


def make_store():
    engine = create_engine("sqlite:///:memory:")
    return ScoutStore(engine), engine


def seed_video(store, video_id="ZzDRSxx3zgY", score=84.89, eligible=True,
               suspicious=False, country="US", title="Viral AI business"):
    profile = MonitoringProfile()
    store.upsert_profile(profile, NOW)
    store.upsert_video("run-1", profile, country, {
        "video_id": video_id, "title": title, "channel_id": "UCx",
        "channel_title": "Creator", "published_at": NOW - timedelta(days=20),
        "views": 3_940_154, "likes": 62_429, "comments": 5_045,
        "duration_seconds": 1650, "declared_language": "en",
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
        "query_keyword": "AI business", "eligible": eligible,
        "reasons": [] if eligible else ["views<=1000000"], "score": score,
        "score_components": {}, "suspicious_low_engagement": suspicious,
        "engagement_flag": "suspicious_low_engagement" if suspicious else None,
        "engagement_flag_reason": "likes/views baixo" if suspicious else None,
        "likes_ratio": 0.0158, "comments_ratio": 0.00128,
    }, NOW)


def comment_item(cid, text, likes=10, age_days=2, author="Alice Example",
                 channel="UCalice", replies=None, total_replies=0):
    item = {"id": f"thread-{cid}", "snippet": {
        "totalReplyCount": total_replies,
        "topLevelComment": {"id": cid, "snippet": {
            "textOriginal": text, "likeCount": likes,
            "publishedAt": (NOW - timedelta(days=age_days)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "authorDisplayName": author,
            "authorChannelId": {"value": channel},
            "authorProfileImageUrl": "https://example.invalid/a.jpg"}}}}
    if replies is not None:
        item["replies"] = {"comments": replies}
    return item


def reply_item(cid, text, parent, likes=3):
    return {"id": cid, "snippet": {
        "textOriginal": text, "likeCount": likes, "parentId": parent,
        "publishedAt": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "authorDisplayName": "Bob Example",
        "authorChannelId": {"value": "UCbob"}}}


class FakeYouTube:
    """commentThreads/comments paginado, com erros programáveis."""

    def __init__(self, pages=None, errors=None):
        self.pages = pages or {}
        self.errors = errors or {}
        self.calls = []

    def __call__(self, url, params):
        self.calls.append((url, dict(params)))
        if url.endswith("/commentThreads"):
            video_id = params["videoId"]
            if video_id in self.errors:
                return self.errors[video_id]
            pages = self.pages.get(video_id, [[]])
            token = params.get("pageToken")
            idx = int(token) if token else 0
            items = pages[idx] if idx < len(pages) else []
            payload = {"items": items}
            if idx + 1 < len(pages):
                payload["nextPageToken"] = str(idx + 1)
            return 200, payload
        if url.endswith("/comments"):
            return 200, {"items": [reply_item(
                "reply-extra", "How do I do step 2 of the tutorial?",
                params["parentId"])]}
        return 404, {}


def service(store, transport=None, config=None, llm=None):
    cfg = config or AudienceConfig(llm_max_calls=0)
    return AudienceCommentIntelligence(
        store, config=cfg, youtube_transport=transport,
        llm_provider=llm, sleep=lambda s: None)


SAMPLE = [
    comment_item("c1", "How do I set up Claude agents step by step?", 320),
    comment_item("c2", "Please make a tutorial on the n8n workflow", 210,
                 author="Carol", channel="UCcarol"),
    comment_item("c3", "What tool is that? Share the link please", 180,
                 author="Dan", channel="UCdan"),
    comment_item("c4", "Part 2 please, go deeper on the numbers", 150,
                 author="Eve", channel="UCeve"),
    comment_item("c5", "Great video, thank you!", 40,
                 author="Fred", channel="UCfred"),
]


# ---------------------------------------------------------------------------
# Classificação / spam / dedup / score
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,intent", [
    ("How do I set up Claude agents step by step?", "tutorial_request"),
    ("What tool is that? Share the link please", "tool_link_request"),
    ("Part 2 please, go deeper", "part2_request"),
    ("Can a beginner start from scratch?", "unanswered_question"),
    ("This is too good to be true, does it actually work?",
     "objection_skepticism"),
    ("I tried it and made my first sale, it worked for me", "result_report"),
    ("The audio is bad and it is too fast", "complaint"),
    ("Great video, thank you!", "generic_praise"),
    ("Interesting perspective on the market", "other"),
    ("Como fazer isso passo a passo?", "tutorial_request"),
    ("Qual ferramenta você usa? Manda o link por favor", "tool_link_request"),
    ("Wie macht man das? Anleitung bitte", "tutorial_request"),
    ("Comment faire un tutoriel pas a pas?", "tutorial_request"),
])
def test_classify_intents(text, intent):
    assert classify_comment(text)["intent"] == intent


def test_spam_detection_and_link_request_not_spam():
    assert spam_reason("Check my channel https://x.example https://y.example")
    assert spam_reason("WhatsApp +55 18 99999-0000 contact me for crypto profit")
    assert classify_comment("Share the link please")["is_spam"] is False


def test_mark_duplicates_keeps_highest_likes():
    comments = [
        {"video_id": "v1", "text": "How do I set up Claude agents?",
         "likes": 5, "is_spam": False},
        {"video_id": "v1", "text": "How do I set up Claude agents?",
         "likes": 50, "is_spam": False},
        {"video_id": "v1", "text": "Totally different question here?",
         "likes": 1, "is_spam": False},
    ]
    mark_duplicates(comments)
    assert comments[0]["is_duplicate"] is True
    assert comments[1]["is_duplicate"] is False
    assert comments[2]["is_duplicate"] is False


def test_demand_score_components_and_ranking():
    comments = []
    for i in range(12):
        comments.append({
            "video_id": f"v{i % 3}", "text": f"tutorial please {i}",
            "likes": 100, "intent": "tutorial_request", "theme": "claude",
            "published_at": NOW - timedelta(days=1),
            "_author_key": f"a{i}", "is_spam": False, "is_duplicate": False})
    comments.append({
        "video_id": "v0", "text": "great", "likes": 1,
        "intent": "generic_praise", "theme": "general",
        "published_at": NOW, "_author_key": "z",
        "is_spam": False, "is_duplicate": False})
    demands = build_demands(comments, videos_collected=3, now=NOW)
    assert len(demands) == 1
    top = demands[0]
    assert top["cluster_key"] == "tutorial_request:claude"
    assert top["distinct_authors"] == 12
    assert set(top["score_components"]) == {
        "volume", "intensity", "comment_likes", "recurrence_across_videos",
        "recency", "author_diversity", "spam_duplicate_penalty",
        "general_theme_penalty"}
    assert top["score_components"]["general_theme_penalty"] == 0
    assert 0 < top["demand_score"] <= 100
    assert "Claude" in top["suggested_angle"]


def test_demand_score_penalty_for_duplicates():
    base = [{"video_id": "v1", "likes": 10, "intent": "tutorial_request",
              "published_at": NOW, "_author_key": "a"}]
    clean = demand_score(base, videos_collected=1, now=NOW)
    dirty = demand_score(base, videos_collected=1, now=NOW,
                         excluded_related=9)
    assert dirty["score"] < clean["score"]
    assert dirty["components"]["spam_duplicate_penalty"] < 0


def test_config_clamps():
    cfg = AudienceConfig(top_videos=999, comments_per_video=99999,
                         run_units_budget=99999, daily_units_cap=99999,
                         llm_max_calls=999, openrouter_max_calls=999,
                         order="bogus")
    assert cfg.top_videos == 10
    assert cfg.comments_per_video == 500
    assert cfg.run_units_budget == 200
    assert cfg.daily_units_cap == 1000
    assert cfg.llm_max_calls == 20
    assert AudienceConfig().ollama_model == "qwen2.5:3b"
    assert AudienceConfig().llm_batch_size == 5
    assert cfg.openrouter_max_calls == 5
    assert cfg.order == "relevance"
    assert AudienceConfig().openrouter_max_calls == 0


# ---------------------------------------------------------------------------
# Coleta / quota / estados por vídeo
# ---------------------------------------------------------------------------

def test_collect_paginated_and_quota_ledger():
    store, engine = make_store()
    seed_video(store)
    page1 = [comment_item(f"c{i}", f"How do I do step {i} of the tutorial?",
                          10 + i, author=f"U{i}", channel=f"UC{i}")
             for i in range(100)]
    page2 = [comment_item(f"d{i}", f"What tool number {i}? Link please",
                          5, author=f"V{i}", channel=f"UCv{i}")
             for i in range(50)]
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [page1, page2]})
    result = service(store, fake).analyze(now=NOW)
    assert result["status"] == "completed"
    assert result["videos"][0]["comments_collected"] == 150
    assert result["quota_units"] == 2
    assert len(fake.calls) == 2
    with engine.connect() as conn:
        ledger = conn.execute(select(gvs_quota_ledger).where(
            gvs_quota_ledger.c.method == "commentThreads.list")
            ).mappings().all()
    assert ledger[0]["calls"] == 2 and ledger[0]["units"] == 2


def test_comments_cap_respected():
    store, _ = make_store()
    seed_video(store)
    page = [comment_item(f"c{i}", "Tutorial please step by step", i,
                         author=f"U{i}", channel=f"UC{i}")
            for i in range(100)]
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [page, page]})
    cfg = AudienceConfig(llm_max_calls=0, comments_per_video=10)
    result = service(store, fake, cfg).analyze(now=NOW)
    assert result["videos"][0]["comments_collected"] == 10
    assert result["quota_units"] == 1


def test_comments_disabled_is_explicit_state():
    store, _ = make_store()
    seed_video(store)
    seed_video(store, video_id="videoOk1234", score=70.0)
    fake = FakeYouTube(
        pages={"videoOk1234": [SAMPLE]},
        errors={"ZzDRSxx3zgY": (403, {"error": {"errors": [
            {"reason": "commentsDisabled"}]}})})
    result = service(store, fake).analyze(now=NOW)
    states = {v["video_id"]: v["state"] for v in result["videos"]}
    assert states["ZzDRSxx3zgY"] == "comments_disabled"
    assert states["videoOk1234"] == "collected"
    assert result["status"] == "partial"
    assert result["partial"] is True


def test_quota_budget_stops_before_calling():
    store, _ = make_store()
    seed_video(store)
    seed_video(store, video_id="videoOk1234", score=70.0)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE],
                              "videoOk1234": [SAMPLE]})
    cfg = AudienceConfig(llm_max_calls=0, run_units_budget=1)
    result = service(store, fake, cfg).analyze(now=NOW)
    assert result["quota_units"] == 1
    assert len(fake.calls) == 1
    states = {v["state"] for v in result["videos"]}
    assert states == {"collected", "quota_stopped"}
    assert result["status"] == "partial"


def test_quota_exceeded_stops_run():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(errors={"ZzDRSxx3zgY": (403, {"error": {"errors": [
        {"reason": "quotaExceeded"}]}})})
    result = service(store, fake).analyze(now=NOW)
    assert result["status"] == "stopped_quota"
    assert result["videos"][0]["state"] == "quota_stopped"


def test_transient_retry_counts_quota():
    store, _ = make_store()
    seed_video(store)
    calls = {"n": 0}
    def flaky(url, params):
        calls["n"] += 1
        if calls["n"] == 1:
            return 500, {}
        return 200, {"items": SAMPLE}
    result = service(store, flaky).analyze(now=NOW)
    assert result["status"] == "completed"
    assert result["quota_units"] == 2  # retry reservou quota de novo


def test_include_replies_inline_and_extra_call():
    store, _ = make_store()
    seed_video(store)
    item = comment_item(
        "c1", "How do I set up Claude agents step by step?", 100,
        replies=[reply_item("r1", "Part 2 please", "c1")],
        total_replies=5)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [[item]]})
    cfg = AudienceConfig(llm_max_calls=0, include_replies=True)
    result = service(store, fake, cfg).analyze(now=NOW)
    assert result["videos"][0]["replies_collected"] == 2
    assert result["quota_units"] == 2  # threads + comments.list extra
    assert any(url.endswith("/comments") for url, _ in fake.calls)


# ---------------------------------------------------------------------------
# Privacidade / idempotência / lock / persist
# ---------------------------------------------------------------------------

def test_no_author_identifiable_persisted():
    store, engine = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    service(store, fake).analyze(now=NOW)
    columns = {c["name"] for c in inspect(engine).get_columns("aci_comments")}
    assert not any("author" in c for c in columns)
    with engine.connect() as conn:
        rows = conn.execute(select(aci_comments)).mappings().all()
        cache_rows = conn.execute(
            select(gvs_quota_ledger)).mappings().all()
    blob = json.dumps([dict(r) for r in rows], default=str)
    assert "Alice Example" not in blob
    assert "UCalice" not in blob
    assert "example.invalid" not in blob
    assert cache_rows  # ledger registrou, sem payload de autor


def test_idempotent_cache_and_force():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    svc = service(store, fake)
    first = svc.analyze(now=NOW)
    second = svc.analyze(now=NOW)
    assert second["cached"] is True
    assert second["id"] == first["id"]
    assert len(fake.calls) == 1
    third = svc.analyze(now=NOW, force=True)
    assert third["cached"] is False
    assert len(fake.calls) == 2


def test_suspicious_and_ineligible_video_refused():
    store, _ = make_store()
    seed_video(store, suspicious=True)
    seed_video(store, video_id="videoBad123", eligible=False, score=10.0)
    svc = service(store, FakeYouTube())
    with pytest.raises(AudienceBlocked, match="suspeito"):
        svc.analyze(video_id="ZzDRSxx3zgY", now=NOW)
    with pytest.raises(AudienceBlocked, match="inelegível"):
        svc.analyze(video_id="videoBad123", now=NOW)
    with pytest.raises(AudienceBlocked, match="inválido"):
        svc.analyze(video_id="!!", now=NOW)


def test_top_selection_dedupes_countries_and_skips_suspicious():
    store, _ = make_store()
    seed_video(store, country="US", score=84.89)
    seed_video(store, country="GB", score=84.89)
    seed_video(store, video_id="suspicious1", score=99.0, suspicious=True)
    seed_video(store, video_id="videoOk1234", score=70.0)
    refs = service(store).select_references("us_aibusinessus", now=NOW)
    assert [r["video_id"] for r in refs] == ["ZzDRSxx3zgY", "videoOk1234"]


def test_lock_blocks_concurrent_run():
    store, engine = make_store()
    seed_video(store)
    with engine.begin() as conn:
        conn.execute(gvs_state.insert().values(
            key="aci_lock:us_aibusinessus:live", value="other",
            updated_at=datetime.now(timezone.utc)))
    cfg = AudienceConfig(llm_max_calls=0, lock_wait_seconds=0.2)
    with pytest.raises(AudienceBlocked, match="em andamento"):
        service(store, FakeYouTube(), cfg).analyze(now=NOW)


def test_persist_retry_stale_without_recalling_api():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    svc = service(store, fake)
    original = svc._persist_once
    attempts = {"n": 0}
    def flaky(record, comments, now):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise OperationalError(
                "UPDATE", {}, Exception(
                    "SSL connection has been closed unexpectedly"))
        return original(record, comments, now)
    svc._persist_once = flaky
    result = svc.analyze(now=NOW)
    assert result["status"] == "completed"
    assert attempts["n"] == 2
    assert len(fake.calls) == 1  # API não foi rechamada


def test_retention_purge_and_panel_hides_expired():
    store, engine = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    svc = service(store, fake)
    svc.analyze(now=NOW)
    later = NOW + timedelta(days=31)
    assert svc.panel_data(now=later)["latest_run"] is None
    counts = svc.purge_expired(later)
    assert counts["runs"] == 1
    assert counts["comments"] == len(SAMPLE)
    with engine.connect() as conn:
        assert conn.execute(select(aci_runs)).first() is None
        assert conn.execute(select(aci_demands)).first() is None


def test_upgrade_downgrade_roundtrip():
    engine = create_engine("sqlite:///:memory:")
    upgrade(engine)
    names = set(inspect(engine).get_table_names())
    assert {"aci_runs", "aci_video_results", "aci_comments",
            "aci_demands"} <= names
    downgrade(engine)
    names = set(inspect(engine).get_table_names())
    assert not any(n.startswith("aci_") for n in names)


# ---------------------------------------------------------------------------
# LLM opcional
# ---------------------------------------------------------------------------

class FakeLLM:
    name = "ollama"
    model = "qwen2.5:3b"
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail
    def __call__(self, prompt):
        self.calls += 1
        if self.fail:
            raise RuntimeError("ollama down")
        return json.dumps({
            "tutorial_request:claude":
                "Claude agents tutorial: build your first workflow live"})


def test_llm_enriches_angle_within_cap():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    llm = FakeLLM()
    cfg = AudienceConfig(llm_max_calls=3)
    result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
    assert result["llm_status"] == "ok"
    assert result["provider_calls"] == 1
    assert llm.calls == 1
    top = result["demands"][0]
    assert top["angle_source"] == "ollama"


def test_llm_failure_is_partial_honest_deterministic():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    cfg = AudienceConfig(llm_max_calls=3)
    result = service(store, fake, cfg, llm=FakeLLM(fail=True)).analyze(now=NOW)
    assert result["llm_status"] == "unavailable"
    assert result["partial"] is True
    assert result["demands"]  # determinístico continua
    assert all(d["angle_source"] == "deterministic"
               for d in result["demands"])


def test_llm_disabled_by_zero_cap():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    result = service(store, fake).analyze(now=NOW)
    assert result["llm_status"] == "disabled"
    assert result["provider_calls"] == 0
    assert result["partial"] is False


# ---------------------------------------------------------------------------
# Painel / CLI / integração VCI
# ---------------------------------------------------------------------------

def test_panel_data_ranking_and_quota():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    svc = service(store, fake)
    svc.analyze(now=NOW)
    panel = svc.panel_data(now=NOW)
    assert panel["shadow_mode"] is True
    assert panel["demands"]
    assert panel["videos"][0]["state"] == "collected"
    assert panel["quota_today"]["units"] == 1


def test_cli_dry_run_and_panel_json(tmp_path, capsys):
    db = f"sqlite:///{tmp_path}/aci.db"
    assert main(["--db-url", db, "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "dry_run"
    assert out["demands"]
    assert main(["--db-url", db, "--panel-json"]) == 0
    panel = json.loads(capsys.readouterr().out)
    assert panel["latest_run"] is None  # dry-run não vira painel live


def test_cli_blocked_without_api_key(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    db = f"sqlite:///{tmp_path}/aci2.db"
    assert main(["--db-url", db]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "blocked"


def test_top_demand_for_video_and_vci_brief(tmp_path):
    store, engine = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    service(store, fake).analyze(now=NOW)
    demand = top_demand_for_video(engine, "us_aibusinessus",
                                  "ZzDRSxx3zgY", now=NOW)
    assert demand is not None
    assert demand["source"] == "audience_comments"
    assert top_demand_for_video(engine, "us_aibusinessus", "nope12345",
                                now=NOW) is None

    from cloud_hub.viral_content_intelligence import (
        Brief, ProviderConfig, ViralContentIntelligence)
    def download(url):
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (1280, 720), (20, 24, 60)).save(buf, format="JPEG")
        return {"status": 200, "headers": {"Content-Type": "image/jpeg"},
                "body": buf.getvalue(), "url": url}
    vci = ViralContentIntelligence(
        store, config=ProviderConfig(max_vision_calls=0),
        vision_providers=[], download_transport=download,
        sleep=lambda s: None)
    record = vci.analyze(brief=Brief(topic="AI business"), now=NOW,
                         package_base=str(tmp_path / "thumbnails"))
    assert record["audience_demand"]["cluster_key"] == demand["cluster_key"]
    assert record["brief_derived_from_comments"] is True
    assert record["brief_title"] == demand["suggested_angle"][:160]
    manifest = json.loads(
        (tmp_path / "thumbnails" /
         record["package_dir"].split("/")[-1] / "prompt.json")
        .read_text(encoding="utf-8"))
    assert manifest["persist"]["audience_demand"]["cluster_key"] == \
        demand["cluster_key"]


def test_admin_panel_route_registered_with_admin_auth():
    from cloud_hub import main as cloud_hub_main
    routes = {r.path: r for r in cloud_hub_main.app.routes
              if getattr(r, "path", None) == "/audience-comment-intelligence"}
    assert routes
    route = routes["/audience-comment-intelligence"]
    assert "GET" in route.methods
    deps = [d.call for d in route.dependant.dependencies]
    assert cloud_hub_main.authenticate_admin in deps


# ---------------------------------------------------------------------------
# Regressões do code review PR #15
# ---------------------------------------------------------------------------

def test_review_score_components_capped_and_sum_to_score():
    comments = [{"video_id": "v1", "intent": "tutorial_request",
                 "theme": "claude", "likes": 5000, "published_at": NOW,
                 "_author_key": str(i)} for i in range(300)]
    scored = demand_score(comments, videos_collected=1, now=NOW)
    assert scored["components"]["volume"] <= 25
    assert scored["components"]["comment_likes"] <= 15
    assert abs(sum(scored["components"].values())
               - scored["score"]) < 0.05


def test_review_spam_penalty_applies_and_caps_not_spam():
    assert classify_comment(
        "HOW DO I SET UP CLAUDE AGENTS STEP BY STEP PLEASE"
    )["intent"] == "tutorial_request"
    comments = []
    for i in range(10):
        comments.append({
            "video_id": "v1", "intent": "tutorial_request",
            "theme": "claude", "likes": 1, "published_at": NOW,
            "text": f"how do i use claude step {i}", "is_spam": False,
            "is_duplicate": False, "_author_key": str(i)})
    for i in range(10):
        classified = classify_comment(
            "How do I use Claude? Check my channel https://spam.example")
        comments.append({
            "video_id": "v1", "intent": classified["intent"],
            "theme": classified["theme"], "likes": 0, "published_at": NOW,
            "text": "spam", "is_spam": True, "is_duplicate": False,
            "_author_key": f"s{i}",
            "_underlying_intent": classified["underlying_intent"]})
    demands = build_demands(comments, videos_collected=1, now=NOW)
    assert demands[0]["score_components"]["spam_duplicate_penalty"] < 0


def test_review_openrouter_fallback_after_ollama_failure():
    store, _ = make_store()
    cfg = AudienceConfig(llm_max_calls=3, openrouter_max_calls=1)
    svc = service(store, FakeYouTube(), cfg)
    svc._ollama_health = lambda: None
    svc._ollama_complete = lambda p, **kw: (_ for _ in ()).throw(
        RuntimeError("down"))
    called = []
    svc._openrouter_complete = lambda p, **kw: called.append(1) or json.dumps(
        {"tutorial_request:claude": "Original Claude setup angle"})
    demands = [{"cluster_key": "tutorial_request:claude",
                "intent": "tutorial_request", "theme": "claude",
                "comment_count": 5, "examples": ["how?"],
                "suggested_angle": "x", "angle_source": "deterministic"}]
    budget = svc._new_llm_budget()
    svc._llm_angles(demands, "AI business", budget)
    result = svc._llm_summary(budget)
    assert called and result["status"] == "partial"
    assert result["provider"] == "openrouter"
    assert demands[0]["angle_source"] == "openrouter"


def test_review_stopped_run_not_served_from_cache():
    store, _ = make_store()
    seed_video(store)
    err = FakeYouTube(errors={"ZzDRSxx3zgY": (
        403, {"error": {"errors": [{"reason": "quotaExceeded"}]}})})
    first = service(store, err).analyze(now=NOW)
    assert first["status"] == "stopped_quota"
    ok = FakeYouTube(pages={"ZzDRSxx3zgY": [SAMPLE]})
    second = service(store, ok).analyze(now=NOW)
    assert second["status"] == "completed"
    assert second["cached"] is False
    assert len(ok.calls) == 1


def test_review_dry_run_does_not_persist_fixture():
    store, engine = make_store()
    result = service(store).analyze(dry_run=True, now=NOW)
    assert result["demands"]
    with engine.connect() as conn:
        assert conn.execute(select(aci_runs)).all() == []
        assert conn.execute(select(aci_comments)).all() == []


def test_review_selection_revalidates_window_and_views():
    store, _ = make_store()
    profile = MonitoringProfile()
    store.upsert_profile(profile, NOW)
    store.upsert_video("run-1", profile, "US", {
        "video_id": "oldVideo123", "title": "Old", "channel_id": "UCx",
        "channel_title": "C", "published_at": NOW - timedelta(days=200),
        "views": 500, "likes": 10, "comments": 5,
        "duration_seconds": 600, "declared_language": "en",
        "url": "https://www.youtube.com/watch?v=oldVideo123",
        "thumbnail_url": None, "query_keyword": "AI business",
        "eligible": True, "reasons": [], "score": 99.0,
        "score_components": {}, "suspicious_low_engagement": False}, NOW)
    with pytest.raises(AudienceBlocked):
        service(store).select_references("us_aibusinessus", now=NOW)
    with pytest.raises(AudienceBlocked, match="inelegível ou vencido"):
        service(store).select_references(
            "us_aibusinessus", video_id="oldVideo123", now=NOW)


def test_review_pagination_no_progress_stops():
    store, _ = make_store()
    seed_video(store)
    class Loop:
        def __init__(self):
            self.calls = 0
        def __call__(self, url, params):
            self.calls += 1
            return 200, {"items": [comment_item(
                "c1", "How do I set up Claude step by step?", 10)],
                "nextPageToken": "same"}
    loop = Loop()
    cfg = AudienceConfig(llm_max_calls=0, comments_per_video=200)
    result = service(store, loop, cfg).analyze(now=NOW)
    assert loop.calls <= 2
    assert result["quota_units"] <= 2
    assert result["videos"][0]["state"] == "collected"


def test_review_llm_angle_html_and_link_rejected():
    demands = [{"cluster_key": "tutorial_request:claude",
                "examples": ["how do i"]}]
    angles = AudienceCommentIntelligence._parse_angles(json.dumps({
        "tutorial_request:claude":
            "<script>alert(1)</script> [click](https://evil.example) now"}),
        demands)
    assert angles == {}


# ---------------------------------------------------------------------------
# Classificador v2 — avaliação rotulada (padrões da coleta real 2026-12-13)
# Comentários sintéticos/parafraseados, sem autor. Baseline v1 neste
# conjunto: intenção 43/53 (81,1%), tema 12/29 (41,4%).
# ---------------------------------------------------------------------------

EVAL_CASES = [
    # tutorial explícito / passo a passo
    ("How do I set up Claude agents step by step for my business?", "tutorial_request", "claude"),
    ("Please make a tutorial on the exact workflow with n8n", "tutorial_request", "automation_workflow"),
    ("Can you show us how to build the skill from zero, without skipping steps?", "tutorial_request", "skills_agents"),
    ("Any tutorial for animating the video like that? It looks insane", "tutorial_request", None),
    ("Teach me how to automate client follow-ups with AI", "tutorial_request", "automation_workflow"),
    ("Como fazer isso passo a passo sem pular etapas?", "tutorial_request", None),
    ("Wie richtet man das ein? Anleitung bitte", "tutorial_request", None),
    # elogio que menciona tutorial/passo a passo (não é pedido)
    ("This is the first real step by step video I have seen for this journey. Thank you!", "generic_praise", None),
    ("Always bringing the gold nuggets, great breakdown as usual", "generic_praise", None),
    ("Just amazing, congratulations on all the intel, it really helped me understand better", "generic_praise", None),
    ("Top tier AI content, from concept to practical instructions. Thank you", "generic_praise", None),
    ("Great video Mark, thank you so much for all the work", "generic_praise", None),
    # custo / créditos / modelo
    ("Serious question, how much in AI credits did it cost you to make all the images and videos? Which model did you use?", "unanswered_question", "cost_pricing"),
    ("The thing missing in this tutorial is the damn expensive cost of the video tool", "complaint", "cost_pricing"),
    ("How much does the tool stack cost per month in total?", "unanswered_question", "cost_pricing"),
    ("I have no money at all, not even one dollar. Is there a free way to start?", "unanswered_question", "cost_pricing"),
    ("Anyone else confused how 20 percent off is a better deal than 55 percent off?", "unanswered_question", "cost_pricing"),
    ("What was your total budget for the whole experiment, including refunds?", "unanswered_question", "cost_pricing"),
    # ceticismo / transparência / ética
    ("This does not work. Turns out it was just a promo video for the tool the whole time. Brutal not being transparent about it", "objection_skepticism", "transparency_ethics"),
    ("I cannot believe people are paying fake people. We are entering the Blade Runner era", "objection_skepticism", "transparency_ethics"),
    ("How can this be moral? Selling health advice from a fake person who never lived", "objection_skepticism", "transparency_ethics"),
    ("Why would anyone pay for this AI slop when they can do the same themselves?", "objection_skepticism", "transparency_ethics"),
    ("This sounds too good to be true, does it actually work?", "objection_skepticism", None),
    ("Fake sales, all the sales are dated the same day", "objection_skepticism", "clients_sales"),
    ("Ok I know that video was AI slop, but do they even try to make it make sense?", "objection_skepticism", "transparency_ethics"),
    # comparação Claude vs ChatGPT
    ("Is Claude the only AI you recommend or is ChatGPT just as good?", "unanswered_question", "claude_vs_chatgpt"),
    ("Is this concept also applicable for Codex and ChatGPT, or only Claude?", "unanswered_question", "claude_vs_chatgpt"),
    ("Why do you do the research and not Claude? That gives you an unfair advantage", "unanswered_question", "claude"),
    # parte 2 / follow-up
    ("I would like a part 2 on how to expand the strategy", "part2_request", None),
    ("We need a part two showing how these businesses did after a longer trial", "part2_request", None),
    ("Could you do a follow up video on the businesses that replied late?", "part2_request", None),
    ("Part 2 please, go deeper on the numbers", "part2_request", None),
    # skills vs agentes / segurança
    ("Skills and agents seem complementary. How do you handle permissions when a skill needs access to other systems?", "unanswered_question", "skills_agents"),
    ("Does the skill creation also work in VS Code with GitHub Copilot?", "unanswered_question", "setup_code"),
    ("Turning a screen recording into a skill is clever. Does it still work when the app layout changes?", "unanswered_question", "skills_agents"),
    ("More skills do not necessarily make agents better, the benchmark found self-generated skills hurt. What do you think?", "unanswered_question", "skills_agents"),
    ("What about agentic applications that require secure access and defined roles?", "unanswered_question", "skills_agents"),
    # ferramenta / link
    ("What tool is that? Share the link please", "tool_link_request", None),
    ("Can you link the Claude video please?", "tool_link_request", "claude"),
    ("Which app did you use for the voice? Name of the tool please", "tool_link_request", None),
    ("Qual ferramenta você usa para gerar os vídeos? Manda o link", "tool_link_request", None),
    # pergunta real genérica / iniciante / clientes
    ("Can a beginner with no experience start this from scratch?", "unanswered_question", "beginners"),
    ("Why did you refund the digital product sales at the end?", "unanswered_question", "clients_sales"),
    ("Is it possible to do this with custom built agents using a cloud API?", "unanswered_question", "setup_code"),
    # junk / begging / autopromoção não é demanda
    ("Please Mark can I get the money?", "other", None),
    ("I have officially made a million, the real flex is generational wealth, anybody can get rich for a moment", "spam_off_topic", None),
    ("Check my channel and subscribe to my channel for free money", "spam_off_topic", None),
    # resultado / reclamação / outro
    ("I tried it and made my first sale this week, it worked for me", "result_report", None),
    ("The audio is bad and the video is too fast to follow", "complaint", None),
    ("Interesting perspective on the market this year", "other", None),
    ("If I were doing this challenge I would help my mom advertise her wedding business", "other", None),
    ("Fifteen years ago I worked in advertising with teams of twenty people", "other", None),
    ("The skillify level is the one that clicked for me, doing the job once and correcting it like an intern", "other", "skills_agents"),
]


def test_classifier_v2_eval_metrics():
    intent_ok = theme_ok = theme_total = 0
    demand_pred = demand_true = demand_tp = 0
    other = 0
    for text, intent, theme in EVAL_CASES:
        result = classify_comment(text)
        intent_ok += result["intent"] == intent
        other += result["intent"] == "other"
        if theme:
            theme_total += 1
            theme_ok += result["theme"] == theme
        pred_demand = result["intent"] in (
            "unanswered_question", "tutorial_request", "tool_link_request",
            "part2_request", "objection_skepticism", "complaint")
        true_demand = intent in (
            "unanswered_question", "tutorial_request", "tool_link_request",
            "part2_request", "objection_skepticism", "complaint")
        demand_pred += pred_demand
        demand_true += true_demand
        demand_tp += pred_demand and true_demand
        assert result["classifier_version"] == CLASSIFIER_VERSION
        assert 0 < result["confidence"] <= 1
    assert intent_ok / len(EVAL_CASES) >= 0.94
    assert theme_ok / theme_total >= 0.90
    assert other / len(EVAL_CASES) <= 0.15  # other não domina mais
    assert demand_tp / demand_pred >= 0.95   # precisão de demanda
    assert demand_tp / demand_true >= 0.95   # revocação de demanda


def test_classifier_v2_real_signals():
    # Elogio que menciona passo a passo não vira tutorial.
    praise = classify_comment(
        "First real step by step video I have seen, thank you so much")
    assert praise["intent"] == "generic_praise"
    # Junk não vira pergunta/demanda.
    assert classify_comment("please Mark can I get the money?")["intent"] \
        == "other"
    # Objeção ética/transparência vence forma de pergunta.
    obj = classify_comment(
        "How can this be moral, selling advice from a fake person?")
    assert obj["intent"] == "objection_skepticism"
    assert obj["theme"] == "transparency_ethics"
    # Parte 2 explícita vence tutorial.
    assert classify_comment(
        "Part 2 on how to expand the strategy please")["intent"] \
        == "part2_request"
    # Custo com modelo é dúvida de custo, não pedido de link.
    cost = classify_comment(
        "How much in credits did it cost, which model did you use?")
    assert cost["intent"] == "unanswered_question"
    assert cost["theme"] == "cost_pricing"
    # Comparação ganha tema próprio e ângulo específico.
    comp = classify_comment("Claude or ChatGPT, which is better for this?")
    assert comp["theme"] == "claude_vs_chatgpt"
    assert "Claude vs ChatGPT" in suggested_angle(
        comp["intent"], comp["theme"])
    assert "cost" in suggested_angle(
        "unanswered_question", "cost_pricing").lower()
    assert "disclosure" in suggested_angle(
        "objection_skepticism", "transparency_ethics")


def test_general_theme_capped_and_examples_adherent():
    comments = []
    for i in range(30):
        comments.append({
            "video_id": f"v{i % 3}", "text": f"how do I do thing {i}?",
            "likes": 500, "intent": "unanswered_question",
            "theme": "general", "confidence": 0.75,
            "published_at": NOW, "_author_key": f"a{i}",
            "is_spam": False, "is_duplicate": False})
    for i in range(30):
        comments.append({
            "video_id": f"v{i % 3}",
            "text": f"how much did the credits cost {i}?",
            "likes": 500, "intent": "unanswered_question",
            "theme": "cost_pricing", "confidence": 0.75,
            "published_at": NOW, "_author_key": f"b{i}",
            "is_spam": False, "is_duplicate": False})
    demands = build_demands(comments, videos_collected=3, now=NOW)
    by_key = {d["cluster_key"]: d for d in demands}
    general = by_key["unanswered_question:general"]
    assert general["demand_score"] <= 72.0
    assert general["score_components"]["general_theme_penalty"] < 0
    assert demands[0]["theme"] == "cost_pricing"
    for d in demands:
        assert abs(sum(d["score_components"].values())
                   - d["demand_score"]) < 0.05
    # Exemplo aderente vence exemplo curtido mas fraco no cluster.
    mixed = [
        {"video_id": "v1", "text": "great stuff, how much was it?",
         "likes": 9999, "intent": "unanswered_question",
         "theme": "cost_pricing", "confidence": 0.55,
         "published_at": NOW, "_author_key": "x",
         "is_spam": False, "is_duplicate": False},
        {"video_id": "v1",
         "text": "How much in AI credits did the whole experiment cost?",
         "likes": 3, "intent": "unanswered_question",
         "theme": "cost_pricing", "confidence": 0.95,
         "published_at": NOW, "_author_key": "y",
         "is_spam": False, "is_duplicate": False},
    ]
    top = build_demands(mixed, videos_collected=1, now=NOW)[0]
    assert "credits" in top["examples"][0]


# ---------------------------------------------------------------------------
# Reclassificação sem quota
# ---------------------------------------------------------------------------

REALISH = [
    comment_item("r1", "This is the first real step by step video I see. "
                       "Thank you!!!", 900),
    comment_item("r2", "Serious question, how much in AI credits did it "
                       "cost you? Which model did you use?", 120,
                 author="U2", channel="UC2"),
    comment_item("r3", "This doesnt work, it was just a promo video the "
                       "whole time, not transparent at all", 800,
                 author="U3", channel="UC3"),
    comment_item("r4", "please Mark can I get the money?", 5,
                 author="U4", channel="UC4"),
    comment_item("r5", "Interesting perspective on the market", 2,
                 author="U5", channel="UC5"),
]


def test_reclassify_zero_quota_idempotent_preserves_original():
    store, engine = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [REALISH]})
    svc = service(store, fake)
    first = svc.analyze(now=NOW)
    assert first["quota_units"] == 1
    calls_after_collect = len(fake.calls)
    again = svc.reclassify(now=NOW)
    assert again["run_kind"] == "reclassify"
    assert again["source_run_id"] == first["id"]
    assert again["quota_units"] == 0
    assert again["classifier_version"] == CLASSIFIER_VERSION
    assert len(fake.calls) == calls_after_collect  # YouTube não chamado
    # Elogio não é mais demanda; junk não é pergunta; custo/transparência
    # aparecem com tema específico.
    keys = {d["cluster_key"] for d in again["demands"]}
    assert "unanswered_question:cost_pricing" in keys
    assert "objection_skepticism:transparency_ethics" in keys
    assert not any(k.startswith("tutorial_request") for k in keys)
    assert again["intent_counts"].get("generic_praise") == 1
    # Idempotente: segunda reclassificação vem do cache, sem nova run.
    cached = svc.reclassify(now=NOW)
    assert cached["cached"] is True
    assert cached["id"] == again["id"]
    with engine.connect() as conn:
        runs = conn.execute(select(aci_runs)).mappings().all()
    assert len(runs) == 2  # original preservada + reclassify
    # Painel mostra a mais recente (reclassify) e a versão.
    panel = svc.panel_data(now=NOW)
    assert panel["latest_run"]["id"] == again["id"]
    assert panel["classifier_version"] == CLASSIFIER_VERSION
    # Fonte/confiança persistidas por comentário, sem autor.
    with engine.connect() as conn:
        rows = conn.execute(select(aci_comments).where(
            aci_comments.c.run_id == again["id"])).mappings().all()
    assert rows and all(r["classification_source"] == "deterministic"
                        for r in rows)
    assert all(r["classifier_version"] == CLASSIFIER_VERSION for r in rows)
    # force gera nova run de reclassificação, ainda quota 0.
    forced = svc.reclassify(now=NOW, force=True)
    assert forced["id"] != again["id"]
    assert forced["quota_units"] == 0


def test_reclassify_without_collection_blocked():
    store, _ = make_store()
    with pytest.raises(AudienceBlocked):
        service(store, FakeYouTube()).reclassify(now=NOW)


def test_analyze_reuses_collection_via_reclassify_not_recollect():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [REALISH]})
    svc = service(store, fake)
    svc.analyze(now=NOW)
    # Simula coleta antiga (versão anterior): analyze sem force deve
    # reclassificar com quota 0, não recoletar.
    with store.engine.begin() as conn:
        conn.execute(aci_runs.update().values(
            config_hash="old-hash", classifier_version="aci-classifier-v1"))
    result = svc.analyze(now=NOW)
    assert result["run_kind"] == "reclassify"
    assert result["quota_units"] == 0
    assert len(fake.calls) == 1


# ---------------------------------------------------------------------------
# LLM em lote (ambíguos), teto, health, JSON inválido
# ---------------------------------------------------------------------------

class BatchLLM:
    name = "ollama"
    model = "qwen2.5:3b"

    def __init__(self, fail=False, garbage=False):
        self.calls = 0
        self.prompts = []
        self.fail = fail
        self.garbage = garbage

    def __call__(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("ollama down")
        if "Classify YouTube comments" in prompt:
            if self.garbage:
                return "not json at all"
            return json.dumps({"results": [
                {"i": 0, "intent": "unanswered_question",
                 "theme": "skills_agents", "confidence": 0.9},
                {"i": 99, "intent": "tutorial_request",
                 "theme": "general", "confidence": 0.9},
                {"i": 1, "intent": "invented_intent",
                 "theme": "general", "confidence": 0.9},
            ]})
        return json.dumps({})


AMBIGUOUS = [
    comment_item("a1", "The skillify level clicked for me, doing the job "
                       "once and correcting it like an intern", 50),
    comment_item("a2", "Interesting perspective on the market", 40,
                 author="U2", channel="UC2"),
    comment_item("a3", "How do I set up Claude agents step by step?", 30,
                 author="U3", channel="UC3"),
]


def test_llm_batch_classifies_ambiguous_within_cap():
    store, engine = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
    llm = BatchLLM()
    cfg = AudienceConfig(llm_max_calls=2, llm_batch_size=10)
    result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
    assert result["llm_status"] in ("ok", "partial")
    assert result["provider_calls"] <= 2
    # Prompt sem autor identificável.
    assert "Alice" not in llm.prompts[0]
    with engine.connect() as conn:
        rows = {r["comment_id"]: dict(r) for r in conn.execute(
            select(aci_comments)).mappings().all()}
    assert rows["a1"]["intent"] == "unanswered_question"
    assert rows["a1"]["theme"] == "skills_agents"
    assert rows["a1"]["classification_source"] == "ollama"
    # Índice/intenção inválidos do LLM são ignorados.
    assert rows["a2"]["intent"] == "other"
    # Confiante determinístico não vai ao lote nem é sobrescrito.
    assert rows["a3"]["classification_source"] == "deterministic"


def test_llm_batch_garbage_and_failure_partial_honest():
    for llm in (BatchLLM(garbage=True), BatchLLM(fail=True)):
        store, _ = make_store()
        seed_video(store)
        fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
        cfg = AudienceConfig(llm_max_calls=2)
        result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
        assert result["llm_status"] in ("unavailable", "partial")
        assert result["partial"] is True
        assert result["demands"]  # determinístico preservado
        assert result["provider_calls"] <= 2


def test_llm_cap_never_exceeded_many_ambiguous():
    store, _ = make_store()
    seed_video(store)
    many = [comment_item(f"m{i}", f"Random thought number {i} about stuff",
                         10 + i, author=f"U{i}", channel=f"UC{i}")
            for i in range(35)]
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [many]})
    llm = BatchLLM()
    cfg = AudienceConfig(llm_max_calls=2, llm_batch_size=10)
    result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
    assert llm.calls <= 2
    assert result["provider_calls"] <= 2


def test_ollama_health_failure_costs_zero_calls():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
    cfg = AudienceConfig(llm_max_calls=3, openrouter_max_calls=0)
    svc = service(store, fake, cfg)  # sem provider injetado: ollama real
    svc._ollama_health = lambda: (_ for _ in ()).throw(
        RuntimeError("modelo qwen2.5:3b não instalado"))
    called = []
    svc._ollama_complete = lambda p, **kw: called.append(1) or "{}"
    result = svc.analyze(now=NOW)
    assert called == []            # health falhou antes de consumir teto
    assert result["provider_calls"] == 0
    assert result["llm_status"] == "unavailable"
    assert result["partial"] is True
    assert result["demands"]


def test_is_ambiguous_rules():
    assert is_ambiguous({"intent": "other", "confidence": 0.4})
    assert is_ambiguous({"intent": "unanswered_question",
                         "theme": "general", "confidence": 0.75})
    assert not is_ambiguous({"intent": "tutorial_request",
                             "theme": "claude", "confidence": 0.9})
    assert not is_ambiguous({"intent": "other", "is_spam": True})


def test_upgrade_adds_columns_to_sprint3_schema(tmp_path):
    # Banco no schema da Sprint 3 (sem colunas v2) ganha colunas sem
    # perder a run antiga; top_demand lê schema antigo sem quebrar.
    from sqlalchemy import text
    engine = create_engine(f"sqlite:///{tmp_path}/old.db")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE aci_runs (id VARCHAR(36) PRIMARY KEY, "
            "profile_key VARCHAR(64), mode VARCHAR(16), status VARCHAR(32), "
            "config_hash VARCHAR(64), config_json TEXT, "
            "video_ids_json TEXT, quota_units INTEGER, provider VARCHAR(64), "
            "model VARCHAR(128), provider_calls INTEGER, "
            "llm_status VARCHAR(32), partial BOOLEAN, error TEXT, "
            "started_at DATETIME, finished_at DATETIME, "
            "expires_at DATETIME)"))
        conn.execute(text(
            "CREATE TABLE aci_demands (id VARCHAR(36) PRIMARY KEY, "
            "run_id VARCHAR(36), profile_key VARCHAR(64), "
            "cluster_key VARCHAR(128), intent VARCHAR(32), theme VARCHAR(64), "
            "demand_score FLOAT, score_components_json TEXT, "
            "comment_count INTEGER, distinct_authors INTEGER, "
            "total_likes BIGINT, video_ids_json TEXT, examples_json TEXT, "
            "suggested_angle TEXT, angle_source VARCHAR(32), "
            "created_at DATETIME, expires_at DATETIME)"))
        conn.execute(text(
            "INSERT INTO aci_runs VALUES ('run-old','us_aibusinessus',"
            "'live','completed','h','{}','[\"ZzDRSxx3zgY\"]',6,NULL,NULL,0,"
            "'unavailable',1,NULL,'2026-12-13 15:00:00',"
            "'2026-12-13 15:05:00','2027-01-12 15:00:00')"))
        conn.execute(text(
            "INSERT INTO aci_demands VALUES ('d1','run-old',"
            "'us_aibusinessus','tutorial_request:general',"
            "'tutorial_request','general',86.5,'{}',13,13,2917,"
            "'[\"ZzDRSxx3zgY\"]','[\"step by step please\"]',"
            "'Step-by-step tutorial','deterministic',"
            "'2026-12-13 15:05:00','2027-01-12 15:00:00')"))
    top = top_demand_for_video(engine, "us_aibusinessus", "ZzDRSxx3zgY",
                               now=NOW)
    assert top["cluster_key"] == "tutorial_request:general"
    assert top["classifier_version"] is None
    upgrade(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("aci_runs")}
    assert {"classifier_version", "run_kind", "source_run_id"} <= cols
    with engine.connect() as conn:
        assert conn.execute(select(aci_runs.c.id)).first()[0] == "run-old"
    upgrade(engine)  # idempotente


# ---------------------------------------------------------------------------
# Review PR #16: held-out (frases diferentes das regras/eval) + regressões
# ---------------------------------------------------------------------------

HELD_OUT_CASES = [
    ("Great video, but can you show exactly how you set up the skill?",
     "tutorial_request", None),
    ("¿Puedes hacer un tutorial paso a paso de Claude? ¡Gracias!",
     "tutorial_request", "claude"),
    ("Kannst du bitte eine Anleitung für Claude Agenten machen?",
     "tutorial_request", None),
    ("Tu peux faire un tutoriel pas à pas sur les agents Claude ?",
     "tutorial_request", None),
    ("This is not a tutorial, it's just an ad for Higgsfield, right?",
     "objection_skepticism", "transparency_ethics"),
    ("Not transparent at all. He never disclosed the Higgsfield "
     "sponsorship.", "objection_skepticism", "transparency_ethics"),
    ("Ele nunca falou quanto custou, isso é propaganda escondida",
     "objection_skepticism", "transparency_ethics"),
    ("I made my first sale yesterday using this workflow, thank you!",
     "result_report", None),
    ("Where do I download the template you mentioned?",
     "tool_link_request", None),
    ("Tutorial?", "other", None),
    ("link?", "other", None),
    ("why", "other", None),
    ("Part 2?", "part2_request", None),
    ("Is Claude worth paying for if I have no money?",
     "unanswered_question", "cost_pricing"),
    ("Amazing tutorial! I finally understand agents now.",
     "generic_praise", None),
    ("PLEASE MAKE A TUTORIAL ON CLAUDE SKILLS!!!",
     "tutorial_request", None),
]


def test_review_held_out_classifier_cases():
    for text, intent, theme in HELD_OUT_CASES:
        result = classify_comment(text)
        assert result["intent"] == intent, (text, result)
        if theme:
            assert result["theme"] == theme, (text, result)


def test_review_llm_provider_failure_not_retried_per_batch():
    # Provedor que falha (timeout) não é retentado lote a lote.
    store, _ = make_store()
    seed_video(store)
    many = [comment_item(f"m{i}", f"Random thought number {i} about stuff",
                         10 + i, author=f"U{i}", channel=f"UC{i}")
            for i in range(35)]
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [many]})
    llm = BatchLLM(fail=True)
    cfg = AudienceConfig(llm_max_calls=6, llm_batch_size=10)
    result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
    assert llm.calls == 1
    assert result["llm_status"] == "unavailable"
    assert result["partial"] is True


def test_review_llm_garbage_json_does_not_burn_cap():
    store, _ = make_store()
    seed_video(store)
    many = [comment_item(f"m{i}", f"Random thought number {i} about stuff",
                         10 + i, author=f"U{i}", channel=f"UC{i}")
            for i in range(35)]
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [many]})
    llm = BatchLLM(garbage=True)
    cfg = AudienceConfig(llm_max_calls=6, llm_batch_size=10)
    result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
    # 1 chamada + 1 reparo único; depois o provedor para (não queima o
    # teto lote a lote).
    assert llm.calls == 2
    assert result["partial"] is True
    assert result["llm_status"] in ("unavailable", "partial")
    assert "JSON de classificação inválido após reparo" in (
        result["error"] or "")


def test_review_parse_classifications_adversarial():
    parse = AudienceCommentIntelligence._parse_classifications
    # Texto ao redor do JSON e chaves depois não quebram o parse.
    ok = parse('here: {"results":[{"i":0,"intent":"other",'
               '"theme":"general","confidence":0.9}]} done {extra}', 2)
    assert ok == {0: ("other", "general", 0.9)}
    # Bool não é índice/confiança; duplicado mantém o primeiro; NaN fora.
    bad = parse(json.dumps({"results": [
        {"i": True, "intent": "other", "theme": "general",
         "confidence": 0.9},
        {"i": 0, "intent": "other", "theme": "general",
         "confidence": True},
        {"i": 1, "intent": "other", "theme": "general",
         "confidence": 0.9},
        {"i": 1, "intent": "tutorial_request", "theme": "general",
         "confidence": 0.99},
    ]}), 2)
    assert bad == {1: ("other", "general", 0.9)}


def test_review_reclassify_rejects_reclassify_source():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [REALISH]})
    svc = service(store, fake)
    svc.analyze(now=NOW)
    again = svc.reclassify(now=NOW)
    with pytest.raises(AudienceBlocked):
        svc.reclassify(now=NOW, run_id=again["id"], force=True)


def test_review_analyze_recollects_when_collection_config_changes():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [REALISH]})
    service(store, fake).analyze(now=NOW)
    assert len(fake.calls) == 1
    # Pedir mais comentários por vídeo não pode reusar a amostra antiga.
    cfg = AudienceConfig(comments_per_video=500)
    result = service(store, fake, cfg).analyze(now=NOW)
    assert result["run_kind"] == "collect"
    assert len(fake.calls) > 1


# ---------------------------------------------------------------------------
# JSON estruturado do LLM (evidência real: qwen2.5:3b devolveu JSON
# inválido no --reclassify dos 600 comentários, lote 10 sem schema)
# ---------------------------------------------------------------------------

def test_ollama_payload_structured_schema_json_text():
    from cloud_hub.audience_comment_intelligence import (
        classification_schema)
    schema = classification_schema()
    payload = AudienceCommentIntelligence._ollama_payload(
        "qwen2.5:3b", "prompt", schema=schema, output_mode="schema",
        max_tokens=384)
    assert payload["format"] == schema
    assert payload["options"] == {"num_predict": 384, "temperature": 0}
    intent_enum = schema["properties"]["results"]["items"]["properties"][
        "intent"]["enum"]
    assert "unanswered_question" in intent_enum
    assert "spam_off_topic" not in intent_enum  # spam nunca via LLM
    as_json = AudienceCommentIntelligence._ollama_payload(
        "qwen2.5:3b", "prompt", schema=schema, output_mode="json")
    assert as_json["format"] == "json"
    as_text = AudienceCommentIntelligence._ollama_payload(
        "qwen2.5:3b", "prompt", schema=schema, output_mode="text")
    assert "format" not in as_text
    # Default novo: lote 5 + schema; config inválida volta p/ schema.
    assert AudienceConfig().llm_structured_output == "schema"
    assert AudienceConfig(llm_structured_output="bogus"
                          ).llm_structured_output == "schema"


class SequenceLLM:
    name = "ollama"
    model = "qwen2.5:3b"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.prompts = []

    def __call__(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if self.replies else "{}"
        if reply == "ANGLES":
            import re as _re
            keys = _re.findall(r'"cluster_key": "([^"]+)"', prompt)
            return json.dumps({k: "Original angle from audience demand"
                               for k in keys})
        if isinstance(reply, Exception):
            raise reply
        return reply


VALID_BATCH = json.dumps({"results": [
    {"i": 0, "intent": "unanswered_question", "theme": "skills_agents",
     "confidence": 0.9}]})


def test_llm_invalid_json_single_repair_then_applies():
    store, engine = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
    llm = SequenceLLM(["Sure! Here is the classification: [broken",
                       VALID_BATCH, "ANGLES"])
    cfg = AudienceConfig(llm_max_calls=3)
    result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
    assert llm.calls == 3  # inválido + reparo + ângulos
    assert result["llm_status"] == "ok"
    assert result["partial"] is False
    with engine.connect() as conn:
        rows = {r["comment_id"]: dict(r) for r in conn.execute(
            select(aci_comments)).mappings().all()}
    assert rows["a1"]["classification_source"] == "ollama"
    assert rows["a1"]["theme"] == "skills_agents"


def test_llm_repair_counts_against_cap():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
    llm = SequenceLLM(["garbage", VALID_BATCH])
    cfg = AudienceConfig(llm_max_calls=1)
    result = service(store, fake, cfg, llm=llm).analyze(now=NOW)
    assert llm.calls == 1  # teto 1: sem reparo além do teto
    assert result["provider_calls"] == 1
    assert result["partial"] is True


def test_parse_classifications_fences_list_and_truncated():
    parse = AudienceCommentIntelligence._parse_classifications
    fenced = "```json\n" + VALID_BATCH + "\n```"
    assert parse(fenced, 2) == {0: ("unanswered_question",
                                    "skills_agents", 0.9)}
    as_list = json.dumps([{"i": 1, "intent": "other", "theme": "general",
                           "confidence": 0.7}])
    assert parse("prefix " + as_list, 2) == {1: ("other", "general", 0.7)}
    assert parse('{"results":[{"i":0,"intent":"oth', 2) == {}
    assert parse("no json here", 2) == {}
    angles = AudienceCommentIntelligence._parse_angles(
        '```json\n{"angles":{"tutorial_request:claude":'
        '"Claude setup from zero, honestly"}}\n```',
        [{"cluster_key": "tutorial_request:claude", "examples": ["how?"]}])
    assert angles == {"tutorial_request:claude":
                      "Claude setup from zero, honestly"}


def test_schema_refused_fallback_counts_cap():
    from cloud_hub.audience_comment_intelligence import LlmSchemaRefused
    store, _ = make_store()
    cfg = AudienceConfig(llm_max_calls=3, openrouter_max_calls=0)
    svc = service(store, FakeYouTube(), cfg)
    svc._ollama_health = lambda: None
    modes = []

    def fake_complete(prompt, *, schema=None, output_mode="schema",
                      max_tokens=320):
        modes.append(output_mode)
        if output_mode == "schema":
            raise LlmSchemaRefused("ollama HTTP 400 com format=schema")
        return json.dumps({"tutorial_request:claude":
                           "Claude setup from zero, honestly"})
    svc._ollama_complete = fake_complete
    demands = [{"cluster_key": "tutorial_request:claude",
                "intent": "tutorial_request", "theme": "claude",
                "comment_count": 5, "examples": ["how?"],
                "suggested_angle": "x", "angle_source": "deterministic"}]
    budget = svc._new_llm_budget()
    svc._llm_angles(demands, "AI business", budget)
    result = svc._llm_summary(budget)
    assert modes == ["schema", "json"]  # fallback documentado
    assert result["calls"] == 2         # fallback conta no teto
    assert "schema recusado" in (result["error"] or "")
    assert demands[0]["angle_source"] == "ollama"


def test_ollama_http_400_raises_schema_refused(monkeypatch):
    import sys
    import types
    from cloud_hub.audience_comment_intelligence import LlmSchemaRefused
    store, _ = make_store()
    svc = service(store, FakeYouTube(), AudienceConfig(llm_max_calls=1))
    sent = {}

    class Resp:
        status_code = 400

        def json(self):
            return {}

    fake_requests = types.SimpleNamespace(
        post=lambda url, json=None, timeout=None: sent.update(json) or Resp())
    monkeypatch.setitem(sys.modules, "requests", fake_requests)
    with pytest.raises(LlmSchemaRefused):
        svc._ollama_complete("prompt", schema={"type": "object"},
                             output_mode="schema")
    assert sent["format"] == {"type": "object"}


def test_reclassify_force_llm_after_partial_no_quota_no_duplicate():
    store, engine = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
    cfg = AudienceConfig(llm_max_calls=3)
    service(store, fake, cfg, llm=BatchLLM()).analyze(now=NOW)
    # Reclassify com LLM quebrado: parcial (como a evidência real).
    broken = SequenceLLM(["garbage", "still garbage"])
    partial = service(store, fake, cfg, llm=broken).reclassify(now=NOW)
    assert partial["partial"] is True
    assert partial["quota_units"] == 0
    assert "JSON de classificação inválido" in (partial["error"] or "")
    # Sem --force-llm: cache parcial é servido (idempotente).
    cached = service(store, fake, cfg, llm=BatchLLM()).reclassify(now=NOW)
    assert cached["cached"] is True and cached["id"] == partial["id"]
    # Com --force-llm: refaz sem quota e classifica.
    fixed = SequenceLLM([VALID_BATCH, "ANGLES"])
    redone = service(store, fake, cfg, llm=fixed).reclassify(
        now=NOW, force_llm=True)
    assert redone["cached"] is False
    assert redone["quota_units"] == 0
    assert redone["llm_status"] == "ok"
    # Run completa não duplica nem regasta com --force-llm.
    again_llm = SequenceLLM([VALID_BATCH])
    again = service(store, fake, cfg, llm=again_llm).reclassify(
        now=NOW, force_llm=True)
    assert again["cached"] is True and again["id"] == redone["id"]
    assert again_llm.calls == 0
    with engine.connect() as conn:
        runs = conn.execute(select(aci_runs)).mappings().all()
    assert len(runs) == 3  # coleta + parcial + refeita


def test_reclassify_config_change_invalidates_partial_cache():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
    service(store, fake, AudienceConfig(llm_max_calls=0)).analyze(now=NOW)
    partial = service(
        store, fake, AudienceConfig(llm_max_calls=3),
        llm=SequenceLLM(["garbage", "garbage"])).reclassify(now=NOW)
    assert partial["partial"] is True
    # Mudar a config do LLM muda o config_hash: nova tentativa sem flag.
    redone = service(
        store, fake,
        AudienceConfig(llm_max_calls=3, llm_batch_size=3),
        llm=SequenceLLM([VALID_BATCH, "ANGLES"])).reclassify(now=NOW)
    assert redone["cached"] is False
    assert redone["llm_status"] == "ok"
    assert redone["quota_units"] == 0


def test_review_parse_prose_bracket_and_strict_confidence():
    parse = AudienceCommentIntelligence._parse_classifications
    # Colchete na prosa antes do JSON não derruba o parse.
    assert parse('see [note] {"results":[{"i":0,"intent":"other",'
                 '"theme":"general","confidence":0.9}]}', 2) == {
        0: ("other", "general", 0.9)}
    # Confiança string/fora de 0..1 não é aceita nem clampada.
    assert parse('{"results":[{"i":0,"intent":"other","theme":"general",'
                 '"confidence":"0.9"}]}', 2) == {}
    assert parse('{"results":[{"i":0,"intent":"other","theme":"general",'
                 '"confidence":5}]}', 2) == {}


def test_review_angles_schema_strict_required():
    from cloud_hub.audience_comment_intelligence import angles_schema
    schema = angles_schema(["a:b", "c:d"])
    assert schema["required"] == ["a:b", "c:d"]
    assert schema["additionalProperties"] is False


def test_review_cap_exhausted_by_schema_downgrade_is_failure():
    from cloud_hub.audience_comment_intelligence import LlmSchemaRefused
    store, _ = make_store()
    svc = service(store, FakeYouTube(), AudienceConfig(llm_max_calls=1))
    svc._ollama_health = lambda: None

    def refused(prompt, *, schema=None, output_mode="schema",
                max_tokens=320):
        raise LlmSchemaRefused("ollama HTTP 400 com format=schema")
    svc._ollama_complete = refused
    budget = svc._new_llm_budget()
    assert svc._llm_call(budget, "p", schema={}) is None
    summary = svc._llm_summary(budget)
    assert summary["calls"] == 1
    assert summary["status"] == "unavailable"  # não "disabled" gastando


def test_review_valid_empty_results_no_repair():
    store, _ = make_store()
    seed_video(store)
    fake = FakeYouTube(pages={"ZzDRSxx3zgY": [AMBIGUOUS]})
    llm = SequenceLLM(['{"results":[]}', "ANGLES"])
    result = service(store, fake, AudienceConfig(llm_max_calls=3),
                     llm=llm).analyze(now=NOW)
    # JSON válido vazio: sem reparo e sem chamar ângulos no provedor
    # que não classificou nada.
    assert llm.calls == 1
    assert "sem classificações válidas" in (result["error"] or "")
