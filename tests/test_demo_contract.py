import unittest

from cloud_hub.demo_contract import (
    demo_request_payload,
    is_tool_scene,
    validate_demo_assets,
)

SHA = "a" * 64
SHOT = {"scene_id": "way_1_demo", "kind": "tool_demo", "tool": "Make"}


def valid_asset(**overrides):
    asset = {
        "scene_id": "way_1_demo",
        "tool": "Make",
        "provenance": "provided",
        "demo_kind": "before_after",
        "before": "dados copiados à mão toda semana",
        "after": "saída pronta só para revisão humana",
        "rights_declared": True,
        "path": "assets/make_demo.mp4",
        "sha256": SHA,
    }
    asset.update(overrides)
    return asset


def reasons(report):
    return report["missing_demo"][0]["reasons"]


class ValidateDemoAssetsTest(unittest.TestCase):
    def test_provided_before_after_ok(self):
        report = validate_demo_assets([SHOT], [valid_asset()])
        self.assertTrue(report["ok"])
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["checked_tool_scenes"], 1)
        self.assertEqual(report["satisfied"][0]["provenance"],
                         "provided")
        self.assertEqual(report["satisfied"][0]["demo_kind"],
                         "before_after")

    def test_pipa_request_fulfilled_workflow_ok(self):
        asset = valid_asset(
            provenance={"type": "pipa_request",
                        "status": "fulfilled",
                        "request_id": "req-123"},
            demo_kind="workflow",
            workflow_steps=["conectar os apps", "mapear campos",
                            "revisar a saída"])
        del asset["before"], asset["after"]
        report = validate_demo_assets([SHOT], [asset])
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["satisfied"][0]["request_id"],
                         "req-123")

    def test_one_asset_can_cover_declared_scenes(self):
        shots = [SHOT, {"scene_id": "way_2_demo", "tool": "Make"}]
        asset = valid_asset(scene_ids=["way_1_demo", "way_2_demo"])
        del asset["scene_id"]
        report = validate_demo_assets(shots, [asset])
        self.assertTrue(report["ok"], report)
        self.assertEqual(len(report["satisfied"]), 2)

    def test_missing_demo_fail_closed_per_scene_and_tool(self):
        shots = [SHOT, {"scene_id": "cta", "kind": "graphic"},
                 {"scene_id": "way_2_demo", "tool": "Semrush"}]
        report = validate_demo_assets(shots, [])
        self.assertFalse(report["ok"])
        self.assertEqual(report["status"], "missing_demo")
        self.assertEqual(
            [(m["scene_id"], m["tool"]) for m in report["missing"]],
            [("way_1_demo", "Make"), ("way_2_demo", "Semrush")])
        self.assertEqual(report["missing"], report["missing_demo"])
        for item in report["missing_demo"]:
            self.assertEqual(item["reasons"], ["missing_demo_asset"])
            self.assertEqual(item["request"]["status"],
                             "missing_demo")
            self.assertEqual(item["request"]["scene_id"],
                             item["scene_id"])

    def test_non_tool_and_declared_mention_scenes_ignored(self):
        shots = [{"scene_id": "intro", "kind": "licensed",
                  "query": "office desk"},
                 {"scene_id": "cta", "tool": "Make",
                  "requires_demo": False}]
        report = validate_demo_assets(shots, [])
        self.assertTrue(report["ok"])
        self.assertEqual(report["checked_tool_scenes"], 0)

    def test_demo_scene_has_no_opt_out(self):
        shot = {"scene_id": "d", "kind": "tool_demo", "tool": "Make",
                "requires_demo": False}
        self.assertTrue(is_tool_scene(shot))
        self.assertFalse(validate_demo_assets([shot], [])["ok"])

    def test_generic_broll_hands_keyboard_office_rejected(self):
        asset = valid_asset(
            provenance="licensed_stock", demo_kind="workflow",
            category="generic_broll",
            tags=["hands", "keyboard", "office"],
            query="hands typing keyboard office desk")
        del asset["before"], asset["after"]
        report = validate_demo_assets([SHOT], [asset])
        self.assertFalse(report["ok"])
        self.assertIn("generic_broll_not_demo", reasons(report))
        self.assertIn("provenance_not_allowed", reasons(report))
        self.assertIn("missing_workflow_steps", reasons(report))

    def test_explicit_broll_rejected_even_with_steps(self):
        asset = valid_asset(
            demo_kind="workflow", b_roll=True,
            workflow_steps=["abrir notebook", "digitar no teclado"])
        del asset["before"], asset["after"]
        report = validate_demo_assets([SHOT], [asset])
        self.assertIn("generic_broll_not_demo", reasons(report))

    def test_narration_or_query_only_rejected(self):
        asset = {"scene_id": "way_1_demo", "tool": "Make",
                 "kind": "narration",
                 "query": "software screen demonstration",
                 "narration": "Demonstration with Make. Before..."}
        report = validate_demo_assets([SHOT], [asset])
        self.assertFalse(report["ok"])
        self.assertIn("generic_broll_not_demo", reasons(report))
        self.assertIn("missing_path", reasons(report))
        self.assertIn("missing_or_invalid_sha256", reasons(report))
        self.assertIn("rights_not_declared", reasons(report))

    def test_pipa_request_pending_or_untraced_rejected(self):
        pending = valid_asset(provenance="pipa_request",
                              request_status="pending",
                              request_id="req-1")
        report = validate_demo_assets([SHOT], [pending])
        self.assertIn("pipa_request_not_fulfilled", reasons(report))

        untraced = valid_asset(provenance="pipa_request",
                               request_status="fulfilled")
        report = validate_demo_assets([SHOT], [untraced])
        self.assertIn("missing_pipa_request_id", reasons(report))

    def test_rights_must_be_declared(self):
        for value in (False, None, "sim"):
            asset = valid_asset(rights_declared=value)
            report = validate_demo_assets([SHOT], [asset])
            self.assertFalse(report["ok"], value)
            self.assertIn("rights_not_declared", reasons(report))
        asset = valid_asset(
            rights={"declared": True,
                    "declaration": "uso autorizado pelo fornecedor"})
        del asset["rights_declared"]
        self.assertTrue(validate_demo_assets([SHOT], [asset])["ok"])

    def test_hash_and_local_media_path_required(self):
        cases = [
            ({"sha256": "xyz"}, "missing_or_invalid_sha256"),
            ({"sha256": ""}, "missing_or_invalid_sha256"),
            ({"path": ""}, "missing_path"),
            ({"path": "https://example.com/demo.mp4"},
             "path_must_be_local_file"),
            ({"path": "assets/roteiro.txt"}, "path_not_media_file"),
        ]
        for overrides, code in cases:
            report = validate_demo_assets(
                [SHOT], [valid_asset(**overrides)])
            self.assertFalse(report["ok"], overrides)
            self.assertIn(code, reasons(report), overrides)

    def test_before_after_and_workflow_evidence_required(self):
        same = valid_asset(after="dados copiados à mão toda semana")
        report = validate_demo_assets([SHOT], [same])
        self.assertIn("missing_before_after_evidence",
                      reasons(report))

        one_step = valid_asset(demo_kind="workflow",
                               workflow_steps=["abrir a ferramenta"])
        del one_step["before"], one_step["after"]
        report = validate_demo_assets([SHOT], [one_step])
        self.assertIn("missing_workflow_steps", reasons(report))

        labelled = valid_asset(demo_kind="demonstration")
        report = validate_demo_assets([SHOT], [labelled])
        self.assertIn("demo_kind_not_before_after_or_workflow",
                      reasons(report))

    def test_scene_and_tool_mismatch_do_not_cover(self):
        other_scene = valid_asset(scene_id="outra_cena")
        report = validate_demo_assets([SHOT], [other_scene])
        self.assertEqual(reasons(report), ["missing_demo_asset"])

        other_tool = valid_asset(tool="Semrush")
        report = validate_demo_assets([SHOT], [other_tool])
        self.assertIn("tool_mismatch", reasons(report))

    def test_screen_or_login_capture_forbidden(self):
        for overrides in ({"capture_method": "screen_capture"},
                          {"capture_method": "login_capture"},
                          {"requires_login": True},
                          {"contains_credentials": True}):
            report = validate_demo_assets(
                [SHOT], [valid_asset(**overrides)])
            self.assertFalse(report["ok"], overrides)
            self.assertIn("screen_or_login_capture_forbidden",
                          reasons(report), overrides)

    def test_malformed_inputs_fail_closed(self):
        self.assertFalse(validate_demo_assets(None, [])["ok"])
        self.assertFalse(validate_demo_assets([SHOT], "nope")["ok"])
        self.assertFalse(validate_demo_assets(["nope"], [])["ok"])
        self.assertFalse(
            validate_demo_assets([{"scene_id": "d",
                                   "kind": "tool_demo"}], [])["ok"])


class DemoRequestPayloadTest(unittest.TestCase):
    def test_payload_from_shot(self):
        payload = demo_request_payload(SHOT)
        self.assertEqual(payload["type"], "demo_asset_request")
        self.assertEqual(payload["status"], "missing_demo")
        self.assertEqual(payload["scene_id"], "way_1_demo")
        self.assertEqual(payload["tool"], "Make")
        self.assertEqual(payload["requested_provenance"],
                         ["provided", "pipa_request"])
        self.assertEqual(payload["accepted_demo_kinds"],
                         ["before_after", "workflow"])
        self.assertFalse(payload["capture_screen_or_login"])
        for forbidden in ("generic_b_roll_hands_keyboard_office",
                          "licensed_stock_query", "narration_only",
                          "generated_fake_ui", "screen_capture",
                          "login_capture"):
            self.assertIn(forbidden, payload["forbidden_substitutes"])
        for field in ("scene_id", "tool", "provenance", "demo_kind",
                      "rights_declared", "path", "sha256"):
            self.assertIn(field, payload["required_fields"])

    def test_payload_from_scene_id_and_tool(self):
        payload = demo_request_payload("cena_9", "Semrush",
                                       ["rights_not_declared"])
        self.assertEqual(payload["scene_id"], "cena_9")
        self.assertEqual(payload["tool"], "Semrush")
        self.assertEqual(payload["reasons"], ["rights_not_declared"])


if __name__ == "__main__":
    unittest.main()
