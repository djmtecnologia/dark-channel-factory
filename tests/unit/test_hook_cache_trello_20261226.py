"""Hook cacheado + Trello/aluguel (prova 26/12 22:28)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cloud_hub.manual_dynamic import (  # noqa: E402
    BLOCKLIST_VERSION, SCRIPT_CACHE_VERSION, blocked_candidate_reason,
    build_manual_script, script_cache_current, validate_manual_script,
    vetting_description_blocked)
from cloud_hub.vision_vetting import VETTING_CACHE_VERSION  # noqa: E402


def _script():
    return build_manual_script(
        title="7 Ways", brief={}, affiliate_configured=True,
        affiliate_product="Make")


def test_template_carimbado_e_cache_atual():
    s = _script()
    assert s["cache_version"] == SCRIPT_CACHE_VERSION
    assert script_cache_current(s)
    assert not validate_manual_script(
        s, affiliate_configured=True, affiliate_product="Make")


def test_cache_velho_sem_carimbo_nao_reaproveita():
    s = _script()
    del s["cache_version"], s["template_hash"]
    assert not script_cache_current(s)  # regenera no _build_script
    s2 = _script(); s2["template_hash"] = "velho"
    assert not script_cache_current(s2)


def test_hook_quebrado_rejeitado_na_revalidacao():
    s = _script()
    s["scenes"][0]["narration"] = (
        "Watch make Finish 1 repeated task end to end. "
        "But which step saves money first?")
    reasons = validate_manual_script(
        s, affiliate_configured=True, affiliate_product="Make")
    assert any("hook" in r for r in reasons), reasons


def test_kanban_e_aluguel_vetados():
    assert BLOCKLIST_VERSION >= 10 and VETTING_CACHE_VERSION >= 6
    for desc in ("a kanban board with cards in columns",
                 "task board on a laptop screen",
                 "papers showing monthly rent due $2,433",
                 "lease agreement documents on desk"):
        assert vetting_description_blocked(desc), desc
    assert blocked_candidate_reason(
        {"tags_text": "kanban task board laptop"})
    assert blocked_candidate_reason(
        {"tags_text": "monthly rent bill papers"})
    assert not vetting_description_blocked(
        "automation workflow dashboard with green checkmarks, "
        "no kanban board visible")
    # Review: variantes que passavam (sticky/rent/lease/task-cards)
    for desc in ("a board with columns of sticky notes",
                 "rent payment papers on desk",
                 "apartment lease documents"):
        assert vetting_description_blocked(desc), desc
    for meta in ("sticky notes wall planning",
                 "rent-payment papers", "task-cards columns"):
        assert blocked_candidate_reason({"tags_text": meta}), meta


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
