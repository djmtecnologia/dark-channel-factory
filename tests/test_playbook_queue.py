"""Testes isolados de playbook_queue (pontos 6, 7, 9). Sem rede."""
import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cloud_hub"))

from playbook_queue import (bofu_checklist, prioritize_queue,  # noqa: E402
                            video_metrics_report)

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


def iso(**delta):
    return (NOW + timedelta(**delta)).isoformat()


class PrioritizeQueueTest(unittest.TestCase):
    def test_launch_update_72h_first_evergreen_fills(self):
        items = [
            {"id": "evergreen", "kind": "evergreen"},
            {"id": "velho", "kind": "launch",
             "event_at": iso(hours=-200)},
            {"id": "update-10h", "kind": "update",
             "event_at": iso(hours=-10)},
            {"id": "launch-70h", "kind": "lançamento",
             "event_at": iso(hours=-70)},
            {"id": "sem-data", "kind": "launch"},
        ]
        result = prioritize_queue(items, NOW)
        # Janela: mais antigo primeiro (expira antes); evergreen
        # preenche; datado velho; sem data por último.
        self.assertEqual(
            [i["id"] for i in result],
            ["launch-70h", "update-10h", "evergreen", "velho",
             "sem-data"])
        self.assertEqual([i["queue_tier"] for i in result],
                         [0, 0, 1, 2, 3])

    def test_exactly_72h_inclusive_and_future_not_promoted(self):
        items = [
            {"id": "fora", "kind": "update",
             "event_at": iso(hours=-72, seconds=-1)},
            {"id": "borda", "kind": "update",
             "event_at": iso(hours=-72)},
            {"id": "iminente", "kind": "launch",
             "event_at": iso(hours=5)},
        ]
        result = prioritize_queue(items, NOW)
        # Futuro ainda não lançou: não é urgente, vai p/ tier 2.
        self.assertEqual([i["id"] for i in result],
                         ["borda", "fora", "iminente"])
        self.assertEqual(result[1]["queue_reason"],
                         "update_fora_da_janela_72h")
        self.assertEqual(result[2]["queue_reason"],
                         "launch_futuro_nao_promovido")
        self.assertEqual(result[2]["queue_tier"], 2)

    def test_no_date_never_invented_and_input_not_mutated(self):
        items = [{"id": "x", "kind": "launch"},
                 {"id": "y", "kind": "update",
                  "event_at": "não é data"}]
        original = copy.deepcopy(items)
        result = prioritize_queue(items, NOW)
        self.assertEqual(items, original)
        for item in result:
            self.assertIsNone(item["event_at_normalized"])
            self.assertIsNone(item["event_age_hours"])
            self.assertEqual(item["queue_tier"], 3)
        self.assertEqual(result[1]["queue_reason"],
                         "data_invalida_nao_inventada")

    def test_evergreen_with_old_date_still_fills_before_stale(self):
        items = [
            {"id": "stale", "kind": "launch",
             "event_at": iso(days=-30)},
            {"id": "ev", "kind": "evergreen",
             "event_at": iso(days=-90)},
        ]
        self.assertEqual(
            [i["id"] for i in prioritize_queue(items, NOW)],
            ["ev", "stale"])

    def test_invalid_now_raises(self):
        with self.assertRaises(ValueError):
            prioritize_queue([], "ontem")

    def test_naive_dateonly_and_bad_time_never_invent_timezone(self):
        items = [
            {"id": "naive", "kind": "launch",
             "event_at": "2026-12-26T11:00:00"},
            {"id": "so-data", "kind": "launch",
             "event_at": "2026-12-26"},
            {"id": "hora-ruim", "kind": "launch",
             "event_at": "2026-12-26T99:99:99+00:00"},
            {"id": "ok", "kind": "launch",
             "event_at": "2026-12-26T08:00:00-03:00"},
        ]
        result = prioritize_queue(items, NOW)
        self.assertEqual(result[0]["id"], "ok")
        self.assertEqual(result[0]["event_age_hours"], 1.0)
        for item in result[1:]:
            self.assertEqual(item["queue_tier"], 3)
            self.assertIsNone(item["event_at_normalized"])
            self.assertEqual(item["queue_reason"],
                             "data_invalida_nao_inventada")
        with self.assertRaises(ValueError):
            prioritize_queue([], "2026-12-26T12:00:00")


def valid_plan():
    return {
        "format": "comparison",
        "region": "de-DE",
        "criteria": ["funcao", "custo", "limites"],
        "products": [
            {"key": "make", "shown": True,
             "criteria": {"funcao": "automacao", "custo": "baixo",
                          "limites": "ops/mes"},
             "worth_if": "automatiza tarefas repetidas",
             "skip_if": "precisa de logica muito complexa",
             "cost": {"amount": 9, "source": "pagina oficial",
                      "checked_at": "2026-12-20"}},
            {"key": "semrush", "shown": True,
             "criteria": {"funcao": "seo", "custo": "alto",
                          "limites": "relatorios"},
             "worth_if": "faz seo toda semana",
             "skip_if": "uso ocasional",
             "price_evidence": {"amount": "139.95",
                                "source": "pagina oficial",
                                "checked_at": "2026-12-20"}},
        ],
        "affiliate": {"product_key": "make",
                      "url": "https://www.make.com/en/register"},
        "disclosure": {"de-DE": "Transparenzhinweis: Affiliate-Links, "
                                "keine Zusatzkosten."},
        "beats": [{"beat": "hook", "qr_on_screen": False},
                  {"beat": "cta_affiliate", "qr_on_screen": True}],
    }


class BofuChecklistTest(unittest.TestCase):
    def test_valid_plan_passes(self):
        result = bofu_checklist(valid_plan())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["errors"], [])
        self.assertTrue(all(result["checks"].values()))

    def test_unequal_criteria_and_missing_worth_skip(self):
        plan = valid_plan()
        del plan["products"][1]["criteria"]["limites"]
        plan["products"][0]["skip_if"] = ""
        result = bofu_checklist(plan)
        self.assertFalse(result["ok"])
        self.assertFalse(result["checks"]["same_criteria"])
        self.assertFalse(result["checks"]["worth_and_skip"])

    def test_cost_without_source_or_date_fails(self):
        for mutate in (
                lambda p: p["products"][0]["cost"].pop("source"),
                lambda p: p["products"][0]["cost"].update(
                    checked_at="semana passada")):
            plan = valid_plan()
            mutate(plan)
            result = bofu_checklist(plan)
            self.assertFalse(
                result["checks"]["cost_source_and_date"], result)

    def test_link_only_shown_tool_and_no_placeholder(self):
        plan = valid_plan()
        plan["affiliate"]["product_key"] = "outra-ferramenta"
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["affiliate_link_only_shown"])
        plan = valid_plan()
        plan["affiliate"]["url"] = "https://SEU_LINK_MAKE"
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["affiliate_link_only_shown"])
        plan = valid_plan()
        plan["products"][0]["shown"] = False
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["affiliate_link_only_shown"])

    def test_disclosure_must_be_localized(self):
        plan = valid_plan()
        plan["disclosure"] = "Affiliate disclosure: commission."
        result = bofu_checklist(plan)  # região de-DE, texto en
        self.assertFalse(result["checks"]["localized_disclosure"])

    def test_qr_only_in_cta(self):
        plan = valid_plan()
        plan["beats"][0]["qr_on_screen"] = True
        result = bofu_checklist(plan)
        self.assertFalse(result["checks"]["qr_only_in_cta"])

    def test_no_guaranteed_income_anywhere(self):
        plan = valid_plan()
        plan["products"][0]["worth_if"] = "renda garantida todo mes"
        result = bofu_checklist(plan)
        self.assertFalse(result["checks"]["no_guaranteed_income"])

    def test_non_dict_and_missing_link_is_warning_not_abuse(self):
        self.assertFalse(bofu_checklist("plano")["ok"])
        plan = valid_plan()
        del plan["affiliate"]
        result = bofu_checklist(plan)
        self.assertTrue(result["checks"]
                        ["affiliate_link_only_shown"])
        self.assertIn("sem_link_de_afiliado_pending",
                      result["warnings"])


    def test_shown_must_be_explicit_and_placeholder_anywhere(self):
        plan = valid_plan()
        del plan["products"][0]["shown"]
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["affiliate_link_only_shown"])
        plan = valid_plan()
        plan["description"] = "link: https://SEU_LINK_MAKE"
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["affiliate_link_only_shown"])
        plan = valid_plan()
        plan["affiliate_links"] = [
            {"product_key": "outra", "url": "https://x.com/a"}]
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["affiliate_link_only_shown"])

    def test_cost_amount_date_and_future_with_now(self):
        for amount, checked in ((-5, "2026-12-20"),
                                ("gratis", "2026-12-20"),
                                (9, "2026-12-20T99:99"),
                                (9, "2026-02-30")):
            plan = valid_plan()
            plan["products"][0]["cost"].update(
                amount=amount, checked_at=checked)
            self.assertFalse(
                bofu_checklist(plan, now=NOW)["checks"]
                ["cost_source_and_date"], (amount, checked))
        plan = valid_plan()
        plan["products"][0]["cost"]["checked_at"] = "2999-01-01"
        self.assertFalse(bofu_checklist(plan, now=NOW)["checks"]
                         ["cost_source_and_date"])
        plan = valid_plan()  # custo zero evidenciado (plano grátis)
        plan["products"][0]["cost"]["amount"] = 0
        self.assertTrue(bofu_checklist(plan, now=NOW)["ok"])

    def test_qr_global_string_and_negated_label_fail(self):
        for mutate in (
                lambda p: p.update(qr_on_screen=True),
                lambda p: p["beats"][0].update(qr_on_screen="true"),
                lambda p: p["beats"][0].update(
                    beat="not_cta_hook", qr_on_screen=True)):
            plan = valid_plan()
            mutate(plan)
            self.assertFalse(bofu_checklist(plan)["checks"]
                             ["qr_only_in_cta"])

    def test_disclosure_shared_word_is_not_localized(self):
        plan = valid_plan()  # de-DE com texto inglês compartilhado
        plan["disclosure"] = "affiliate-links, commission"
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["localized_disclosure"])
        plan = valid_plan()
        plan["products"][0]["worth_if"] = "ganhos garantidos"
        self.assertFalse(bofu_checklist(plan)["checks"]
                         ["no_guaranteed_income"])


class VideoMetricsTest(unittest.TestCase):
    def test_retention_estimate_labeled_from_segments(self):
        report = video_metrics_report({
            "segments": [
                {"name": "hook", "retention": 0.8,
                 "duration_seconds": 10},
                {"name": "corpo", "retention": 50,
                 "duration_seconds": 30},
            ],
            "sales": 2,
        })
        retention = report["expected_retention"]
        self.assertAlmostEqual(retention["value"], 0.575)
        self.assertTrue(retention["is_estimate"])
        self.assertEqual(retention["label"], "estimativa")

    def test_retention_none_without_declared_data(self):
        for data in ({}, {"segments": [{"name": "hook"}]},
                     {"segments": [{"name": "hook",
                                    "retention": 999}]}):
            report = video_metrics_report(data)
            self.assertIsNone(report["expected_retention"], data)

    def test_ctr_only_with_declared_calibrated_inputs(self):
        # Score de título/thumb sozinho não vira CTR inventado.
        report = video_metrics_report(
            {"title_score": 9, "thumbnail_score": 8})
        self.assertIsNone(report["estimated_ctr"])
        # Sem base de calibração declarada também é None.
        report = video_metrics_report(
            {"ctr_estimate": 0.05})
        self.assertIsNone(report["estimated_ctr"])
        report = video_metrics_report({
            "base_ctr": 0.04, "title_factor": 1.25,
            "thumbnail_factor": 1.2,
            "ctr_basis": "media do canal, 30 videos"})
        self.assertAlmostEqual(report["estimated_ctr"]["value"],
                               0.06)
        self.assertTrue(report["estimated_ctr"]["is_estimate"])
        report = video_metrics_report(
            {"ctr_estimate": 0.05,
             "ctr_estimate_basis": "media do canal, 30 videos"})
        self.assertAlmostEqual(report["estimated_ctr"]["value"],
                               0.05)

    def test_observed_ctr_is_separate_from_estimate(self):
        report = video_metrics_report(
            {"clicks": 30, "impressions": 1000})
        self.assertAlmostEqual(report["observed_ctr"], 0.03)
        self.assertIsNone(report["estimated_ctr"])

    def test_sales_per_video_is_final_metric(self):
        report = video_metrics_report(
            {"sales": 6, "videos_count": 4})
        self.assertEqual(report["sales_per_video"], 1.5)
        self.assertEqual(report["final_metric"]["name"],
                         "venda_por_video")
        self.assertEqual(report["final_metric"]["value"], 1.5)
        self.assertTrue(report["success"])

    def test_technical_success_is_not_success(self):
        # Render/vetagem ok, zero venda: sucesso técnico, não sucesso.
        report = video_metrics_report(
            {"technical_success": True, "sales": 0})
        self.assertTrue(report["technical_success"])
        self.assertFalse(report["success"])
        # Sem dado de venda: sucesso desconhecido (None), nunca True.
        report = video_metrics_report({"technical_success": True})
        self.assertIsNone(report["sales_per_video"])
        self.assertIsNone(report["success"])
        # Abaixo da meta declarada também não é sucesso.
        report = video_metrics_report(
            {"sales": 1, "videos_count": 4,
             "sales_target_per_video": 1})
        self.assertFalse(report["success"])


    def test_non_finite_and_invalid_denominator_are_none(self):
        for data in ({"segments": [{"retention": float("nan")}]},
                     {"sales": float("inf")},
                     {"sales": 5, "videos_count": 0},
                     {"sales": 5, "videos_count": -2},
                     {"sales": 0.5}):
            report = video_metrics_report(data)
            self.assertIsNone(report["sales_per_video"], data) \
                if "sales" in data else self.assertIsNone(
                    report["expected_retention"], data)
            self.assertIsNone(report["success"], data)
        report = video_metrics_report(
            {"sales": 0, "sales_target_per_video": 0})
        self.assertIsNone(report["success"])

    def test_partial_segment_retention_is_none_not_subset(self):
        report = video_metrics_report({"segments": [
            {"name": "hook", "retention": 0.9},
            {"name": "corpo"}]})
        self.assertIsNone(report["expected_retention"])

    def test_ctr_product_above_one_is_none_not_capped(self):
        report = video_metrics_report({
            "base_ctr": 0.5, "title_factor": 100,
            "thumbnail_factor": 100, "ctr_basis": "canal"})
        self.assertIsNone(report["estimated_ctr"])


if __name__ == "__main__":
    unittest.main()
