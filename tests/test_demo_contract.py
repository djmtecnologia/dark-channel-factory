import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from cloud_hub.demo_contract import (
    demo_request_payload,
    is_tool_scene,
)
from cloud_hub.demo_contract import (
    validate_demo_assets as _validate_demo_assets,
)

# Arquivo de demo real sob asset_root: o sha256 válido é o dos bytes.
ASSET_ROOT = Path(tempfile.mkdtemp(prefix="demo_contract_"))
(ASSET_ROOT / "assets").mkdir()
DEMO_BYTES = b"demo real da ferramenta: antes/depois verificavel"
(ASSET_ROOT / "assets" / "make_demo.mp4").write_bytes(DEMO_BYTES)
SHA = hashlib.sha256(DEMO_BYTES).hexdigest()
SHOT = {"scene_id": "way_1_demo", "kind": "tool_demo", "tool": "Make"}


def validate_demo_assets(shots, assets, **kwargs):
    kwargs.setdefault("asset_root", ASSET_ROOT)
    return _validate_demo_assets(shots, assets, **kwargs)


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


class FailClosedBypassTest(unittest.TestCase):
    def test_declared_hash_without_file_verification_rejected(self):
        # Sem asset_root, hash só declarado (mesmo o verdadeiro)
        # nunca satisfaz: a conferência dos bytes é obrigatória.
        report = _validate_demo_assets([SHOT], [valid_asset()])
        self.assertFalse(report["ok"])
        self.assertIn("asset_root_required_for_file_verification",
                      reasons(report))
        self.assertFalse(report["file_verified"])

    def test_fake_hash_and_missing_or_empty_file_rejected(self):
        fake = valid_asset(sha256=hashlib.sha256(
            b"outro conteudo").hexdigest())
        report = validate_demo_assets([SHOT], [fake])
        self.assertIn("demo_file_sha256_mismatch", reasons(report))

        missing = valid_asset(path="assets/nao_existe.mp4")
        report = validate_demo_assets([SHOT], [missing])
        self.assertIn("demo_file_missing", reasons(report))

        empty_path = ASSET_ROOT / "assets" / "vazio.mp4"
        empty_path.write_bytes(b"")
        empty = valid_asset(
            path="assets/vazio.mp4",
            sha256=hashlib.sha256(b"").hexdigest())
        report = validate_demo_assets([SHOT], [empty])
        self.assertFalse(report["ok"])
        self.assertIn("placeholder_sha256_not_allowed",
                      reasons(report))

        bad_root = validate_demo_assets(
            [SHOT], [valid_asset()],
            asset_root=ASSET_ROOT / "sem_pasta")
        self.assertIn("invalid_asset_root", reasons(bad_root))

    def test_placeholder_and_malformed_sha_rejected(self):
        for sha in ("a" * 64, "0" * 64, int("1" * 64),
                    " " + SHA + " ", SHA[:-1] + "g"):
            report = validate_demo_assets(
                [SHOT], [valid_asset(sha256=sha)])
            self.assertFalse(report["ok"], sha)

    def test_path_traversal_absolute_and_schemes_rejected(self):
        cases = [
            ("../../secret.mp4", "path_traversal_not_allowed"),
            ("assets/../../secret.mp4",
             "path_traversal_not_allowed"),
            ("assets\\..\\..\\secret.mp4",
             "path_traversal_not_allowed"),
            ("assets/%2e%2e/%2e%2e/secret.mp4",
             "path_traversal_not_allowed"),
            ("/etc/secret.mp4", "path_must_be_local_file"),
            ("C:\\secret\\demo.mp4", "path_must_be_local_file"),
            ("\\\\server\\share\\demo.mp4",
             "path_must_be_local_file"),
            ("//evil/share/demo.mp4", "path_must_be_local_file"),
            ("~/demo.mp4", "path_must_be_local_file"),
            ("file:assets/demo.mp4", "invalid_path"),
            (" assets/make_demo.mp4 ", "invalid_path"),
            ("assets//make_demo.mp4", "invalid_path"),
            ("assets/./make_demo.mp4", "invalid_path"),
            ("assets/make_demo.mp4?x=1", "invalid_path"),
        ]
        for path, code in cases:
            report = validate_demo_assets(
                [SHOT], [valid_asset(path=path)])
            self.assertFalse(report["ok"], path)
            self.assertIn(code, reasons(report), path)

    def test_symlink_escaping_asset_root_rejected(self):
        outside = Path(tempfile.mkdtemp(prefix="demo_outside_"))
        secret = outside / "secret.mp4"
        secret.write_bytes(DEMO_BYTES)
        link = ASSET_ROOT / "assets" / "link_demo.mp4"
        try:
            os.symlink(secret, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink indisponível")
        report = validate_demo_assets(
            [SHOT], [valid_asset(path="assets/link_demo.mp4")])
        self.assertFalse(report["ok"])
        self.assertIn("path_escapes_asset_root", reasons(report))

    def test_malformed_types_do_not_satisfy(self):
        cases = [
            valid_asset(rights_declared=False,
                        rights_declaration=True),
            valid_asset(before=True, after=1),
            valid_asset(before="a", after="b"),
            valid_asset(demo_kind="workflow",
                        workflow_steps=[1, 2]),
            valid_asset(demo_kind="workflow",
                        workflow_steps="passo um, passo dois"),
            valid_asset(provenance="pipa_request",
                        request_status="fulfilled",
                        request_id=True),
            valid_asset(tool=True),
            valid_asset(scene_ids=[True], scene_id=None),
        ]
        for asset in cases:
            report = validate_demo_assets([SHOT], [asset])
            self.assertFalse(report["ok"], asset)

    def test_malformed_scene_fields_do_not_opt_out(self):
        scenes = [
            {"scene_id": "s", "requires_demo": "true"},
            {"scene_id": "s", "requires_demo": 1},
            {"scene_id": "s", "type": "tool_demo", "tool": "Make",
             "requires_demo": False},
            {"scene_id": "s", "scene_type": "demo", "tool": "Make",
             "requires_demo": False},
            {"scene_id": "s", "kind": ["tool_demo"], "tool": "Make",
             "requires_demo": False},
            {"scene_id": "s", "tool": ["Make"]},
            {"scene_id": True, "kind": "tool_demo", "tool": "Make"},
        ]
        for scene in scenes:
            self.assertTrue(is_tool_scene(scene), scene)
            self.assertFalse(
                validate_demo_assets([scene], [])["ok"], scene)

    def test_substitutes_in_alternate_fields_and_flags_rejected(self):
        cases = [
            valid_asset(source="stock"),
            valid_asset(media_source="licensed_stock"),
            valid_asset(source="ai_generated"),
            valid_asset(visual_kind="b_roll"),
            valid_asset(asset_type="narration"),
            valid_asset(is_stock=True),
            valid_asset(ai_generated=True),
            valid_asset(fake_ui=True),
            valid_asset(narration_only=True),
            valid_asset(b_roll="true"),
        ]
        for asset in cases:
            report = validate_demo_assets([SHOT], [asset])
            self.assertFalse(report["ok"], asset)
            self.assertIn("generic_broll_not_demo",
                          reasons(report), asset)

    def test_capture_in_alternate_fields_rejected(self):
        cases = [
            valid_asset(acquisition_method="screen_capture"),
            valid_asset(fulfillment="login"),
            valid_asset(requires_login="true"),
            valid_asset(login_required=True),
        ]
        for asset in cases:
            report = validate_demo_assets([SHOT], [asset])
            self.assertFalse(report["ok"], asset)
            self.assertIn("screen_or_login_capture_forbidden",
                          reasons(report), asset)

    def test_conflicting_aliases_rejected(self):
        cases = [
            (valid_asset(file_path="../../secret.mp4"),
             "conflicting_path_aliases"),
            (valid_asset(hash="0" * 64),
             "conflicting_sha256_aliases"),
            (valid_asset(origin="stock"),
             "conflicting_provenance_fields"),
            (valid_asset(provenance="pipa_request",
                         request_id="req-1",
                         provenance_status="fulfilled",
                         request_status="pending"),
             "conflicting_provenance_fields"),
            (valid_asset(rights={"declared": False}),
             "rights_declaration_conflict"),
            (valid_asset(tool_name="Semrush"),
             "conflicting_tool_aliases"),
        ]
        for asset, code in cases:
            report = validate_demo_assets([SHOT], [asset])
            self.assertFalse(report["ok"], asset)
            self.assertIn(code, reasons(report), asset)

    def test_satisfied_report_marks_file_verified(self):
        report = validate_demo_assets([SHOT], [valid_asset()])
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["file_verified"])
        self.assertTrue(report["satisfied"][0]["file_verified"])
        self.assertEqual(report["satisfied"][0]["size_bytes"],
                         len(DEMO_BYTES))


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
        self.assertEqual(
            payload["verification_required"],
            "file_bytes_sha256_under_asset_root")

    def test_payload_reasons_string_is_not_split_into_chars(self):
        payload = demo_request_payload("cena_9", "Semrush",
                                       "rights_not_declared")
        self.assertEqual(payload["reasons"], ["rights_not_declared"])


if __name__ == "__main__":
    unittest.main()
