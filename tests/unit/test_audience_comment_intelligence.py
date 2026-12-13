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
    AudienceBlocked, AudienceCommentIntelligence, AudienceConfig,
    aci_comments, aci_demands, aci_runs, build_demands, classify_comment,
    demand_score, downgrade, main, mark_duplicates, spam_reason,
    top_demand_for_video, upgrade,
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
        "recency", "author_diversity", "spam_duplicate_penalty"}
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
    assert cfg.llm_max_calls == 5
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
    model = "qwen2.5:14b"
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
    svc._ollama_complete = lambda p: (_ for _ in ()).throw(
        RuntimeError("down"))
    called = []
    svc._openrouter_complete = lambda p: called.append(1) or json.dumps(
        {"tutorial_request:claude": "Original Claude setup angle"})
    demands = [{"cluster_key": "tutorial_request:claude",
                "intent": "tutorial_request", "theme": "claude",
                "comment_count": 5, "examples": ["how?"],
                "suggested_angle": "x", "angle_source": "deterministic"}]
    result = svc._llm_angles(demands, "AI business")
    assert called and result["status"] == "ok"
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
