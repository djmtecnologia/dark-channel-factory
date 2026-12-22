"""Cenas ultra realistas + trilha via Pipa Gemini web (sem API paga)."""
import json
from pathlib import Path

from PIL import Image

from cloud_hub.manual_dynamic import rhythm_gate
from cloud_hub.pipa_media import (
    MUSIC_PROVENANCE, SCENE_PROVENANCE, scene_filename,
    validate_music_file, validate_scene_file,
    write_music_request, write_scene_requests)


def _mp4_bytes(width=1920, height=1080, seconds=8, samples=240):
    import struct

    def box(kind, payload):
        return struct.pack(">I", len(payload) + 8) + kind + payload

    mvhd = box(b"mvhd", b"\x00" * 12
               + struct.pack(">II", 1000, seconds * 1000)
               + b"\x00" * 80)
    tkhd = box(b"tkhd", b"\x00" * 52
               + struct.pack(">II", width << 16, height << 16))
    mdhd = box(b"mdhd", b"\x00" * 12
               + struct.pack(">II", 1000, seconds * 1000)
               + b"\x00" * 4)
    hdlr = box(b"hdlr", b"\x00" * 8 + b"vide" + b"\x00" * 12)
    stsz = box(b"stsz", b"\x00" * 8 + struct.pack(">I", samples))
    trak = box(b"trak", tkhd + box(
        b"mdia", mdhd + hdlr + box(b"minf", box(b"stbl", stsz))))
    return (box(b"ftyp", b"mp42\x00\x00\x00\x00mp42isom")
            + box(b"moov", mvhd + trak)
            + box(b"mdat", b"\x00" * 64))


def _shots():
    return [
        {"index": 1, "beat": "hook", "kind": "licensed",
         "narration_excerpt": "You are burning money on AI tools",
         "query": "worried person credit card laptop"},
        {"index": 2, "beat": "way_1", "kind": "licensed",
         "narration_excerpt": "Track every subscription weekly",
         "query": "person reviewing spreadsheet dashboard"},
        {"index": 3, "beat": "way_1", "kind": "graphic",
         "narration_excerpt": "Way 1", "query": ""},
    ]


def test_scene_requests_pending_and_prompt(tmp_path):
    out = write_scene_requests(
        tmp_path, title="7 Ways https://x.com/a?token=abc",
        theme="make_money", shots=_shots(),
        intents={"hook": "shock cost", "way_1": "weekly report"})
    assert out["status"] == "pending_pipa"
    assert out["pending_count"] == 2 and out["fulfilled_count"] == 0
    data = json.loads((tmp_path / "scene-requests.json")
                      .read_text(encoding="utf-8"))
    assert data["provenance"] == SCENE_PROVENANCE
    prompt = data["requests"][0]["prompt"]
    assert "Create a VIDEO, not an image" in prompt
    assert "camera movement" in prompt and "8 seconds" in prompt
    assert "NO text" in prompt
    assert data["contract"] == "scene-requests/v3-mix"
    assert data["requests"][0]["media_type"] == "video"
    assert data["requests"][0]["expected_path"].endswith(".mp4")
    assert "NO logo" in prompt and "token" not in prompt
    assert (tmp_path / "scene-requests.md").is_file()
    assert "scene-hook-1.mp4" in data["requests"][0]["expected_path"]
    assert "scene-hook-1.jpg" in \
        data["requests"][0]["expected_path_static_fallback"]


def test_scene_jpg_is_static_fallback_not_fulfilled(tmp_path):
    # Derik 2026-12-22: jpg estatico NAO cumpre pedido de video.
    scenes = tmp_path / "pipa-scenes"
    scenes.mkdir()
    Image.new("RGB", (1280, 720), (20, 40, 60)).save(
        scenes / scene_filename("hook", 1))
    (scenes / scene_filename("way_1", 2, ".mp4")).write_bytes(
        _mp4_bytes())
    out = write_scene_requests(
        tmp_path, title="T", theme="cost", shots=_shots(),
        intents={})
    assert out["status"] == "pending_pipa"
    assert out["fulfilled_count"] == 1 and out["video_count"] == 1
    assert out["pending_count"] == 1
    assert out["static_fallback_count"] == 1
    assert out["static_fallback"][1]["asset_type"] == "image"
    assert out["fulfilled"][2]["asset_type"] == "video"
    req = {r["index"]: r for r in out["requests"]}
    assert req[1]["status"] == "pending_pipa"
    assert req[1]["static_fallback"]["static_fallback"] is True


def test_scene_invalid_rejected(tmp_path):
    scenes = tmp_path / "pipa-scenes"
    scenes.mkdir()
    Image.new("RGB", (320, 568)).save(
        scenes / scene_filename("hook", 1))
    out = write_scene_requests(
        tmp_path, title="T", theme="cost", shots=_shots()[:1],
        intents={})
    assert out["fulfilled_count"] == 0
    assert out["requests"][0]["invalid_reason"]
    info, reason = validate_scene_file(scenes / "nope.jpg")
    assert info is None and reason is None


def test_music_request_pending_and_fulfilled(tmp_path):
    out = write_music_request(tmp_path, title="T", theme="cost")
    assert out["status"] == "pending_pipa"
    assert out["provenance"] == MUSIC_PROVENANCE
    assert "no vocals" in out["prompt"]
    assert out["mix"]["volume"] >= 0.25
    assert out["mix"]["sidechain_ratio"] <= 3
    (tmp_path / "trilha-gerada.mp3").write_bytes(b"ID3" + b"\x00" * 128)
    out2 = write_music_request(tmp_path, title="T", theme="cost")
    assert out2["status"] == "fulfilled_pipa_gemini_web"
    assert out2["fulfilled"]["path"].endswith("trilha-gerada.mp3")
    bad = tmp_path / "trilha-gerada.wav"
    bad.write_bytes(b"not wav")
    info, reason = validate_music_file(bad)
    assert info is None and reason


def test_rhythm_gate_counts_video_vs_static():
    shots = []
    for i in range(1, 12):
        is_video = i > 1
        shots.append({
            "index": i, "beat": "way_1" if i > 3 else "hook",
            "kind": "licensed", "duration_seconds": 2.3 if i <= 3 else 6.0,
            "start_seconds": (i - 1) * 2.3 if i <= 3 else 6.9 + (i - 4) * 6.0,
            "motion": "ken_burns_strong",
            "provenance": SCENE_PROVENANCE,
            "downloaded_sha256": f"sha{i}",
            "selected_asset": {
                "source": SCENE_PROVENANCE,
                "source_asset_id": f"pipa-{i}",
                "asset_type": "video" if is_video else "image"}})
    gate = rhythm_gate(shots)
    assert gate["video_scenes"] == 10
    assert gate["static_scenes"] == 1
    # jpg Pipa sem hook-overlay conta foto (sem isencao Ken Burns)
    assert gate["photos"] == 1


def test_scene_truncated_and_oversize_rejected(tmp_path):
    scenes = tmp_path / "pipa-scenes"
    scenes.mkdir()
    good = scenes / scene_filename("hook", 1)
    Image.new("RGB", (1280, 720), (10, 20, 30)).save(good)
    data = good.read_bytes()
    good.write_bytes(data[:len(data) // 3])
    info, reason = validate_scene_file(good)
    assert info is None and reason
    big = scenes / scene_filename("way_1", 2)
    Image.new("RGB", (5120, 2880)).save(big)
    info, reason = validate_scene_file(big)
    assert info is None and reason
    fake = scenes / scene_filename("way_2", 3, ".mp4")
    fake.write_bytes(b"xxftypmp42" + b"\x00" * 64)
    info, reason = validate_scene_file(fake)
    assert info is None and reason
    # ftyp no offset certo mas sem moov/track: nao cumpre video
    fake.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    info, reason = validate_scene_file(fake)
    assert info is None and reason
    # slideshow de 1 frame / curto: sem movimento, recusado
    fake.write_bytes(_mp4_bytes(seconds=8, samples=1))
    info, reason = validate_scene_file(fake)
    assert info is None and reason
    fake.write_bytes(_mp4_bytes(width=640, height=360))
    info, reason = validate_scene_file(fake)
    assert info is None and reason
    fake.write_bytes(_mp4_bytes())
    info, reason = validate_scene_file(fake)
    assert info["asset_type"] == "video" and info["width"] == 1920
    assert info["duration_seconds"] == 8 and reason is None


def test_invalid_mp4_jpg_static_fallback_pending(tmp_path):
    scenes = tmp_path / "pipa-scenes"
    scenes.mkdir()
    (scenes / scene_filename("hook", 1, ".mp4")).write_bytes(
        b"not a video at all........")
    Image.new("RGB", (1280, 720)).save(
        scenes / scene_filename("hook", 1))
    out = write_scene_requests(
        tmp_path, title="T", theme="cost", shots=_shots()[:1],
        intents={})
    assert out["fulfilled_count"] == 0
    assert out["pending_count"] == 1
    assert out["static_fallback_count"] == 1


def _shots11():
    shots = []
    for i in range(1, 12):
        beat = "hook" if i <= 5 else "way_1"
        kind = "graphic" if i == 6 else "licensed"
        shots.append({
            "index": i, "beat": beat, "kind": kind,
            "duration_seconds": 2.3 if i <= 3 else 5.7,
            "start_seconds": (i - 1) * 2.3 if i <= 3 else 6.9 + (i - 4) * 5.7,
            "narration_excerpt": f"narration {i}",
            "query": f"visual {i}",
            "visual_theme": f"theme_{i % 4}",
            "selected_asset": {
                "source": "pexels", "source_asset_id": f"a{i}",
                "asset_type": "image" if i in (8, 10) else "video",
                "sha256": f"sha{i}"}})
    return shots


def test_mix_plan_proof60_only_designated_requests(tmp_path):
    from cloud_hub.pipa_media import plan_scene_mix
    plan = plan_scene_mix(_shots11())
    roles = [plan[i]["mix_role"] for i in range(1, 12)]
    assert roles.count("generated_video") == 2
    assert roles.count("generated_image") == 1
    assert roles.count("licensed") == 7
    assert roles.count("graphic") == 1
    assert plan[1]["mix_role"] == "generated_video"  # hook destaque
    assert plan[7]["mix_role"] == "generated_video"  # way destaque
    out = write_scene_requests(
        tmp_path, title="T", theme="cost", shots=_shots11(),
        intents={})
    # pedido so p/ designados: 2 Veo + 1 imagem, nao 10 Veo
    assert len(out["requests"]) == 3
    assert out["pending_count"] == 3
    assert out["mix_counts"]["generated_video"] == 2
    data = json.loads((tmp_path / "scene-requests.json")
                      .read_text(encoding="utf-8"))
    assert data["contract"] == "scene-requests/v3-mix"
    img_req = [r for r in data["requests"]
               if r["mix_role"] == "generated_image"][0]
    assert "Create an IMAGE" in img_req["prompt"]
    assert img_req["expected_path"].endswith(".jpg")
    vid_reqs = [r for r in data["requests"]
                if r["mix_role"] == "generated_video"]
    assert all("Create a VIDEO" in r["prompt"] for r in vid_reqs)


def test_mix_generated_image_jpg_fulfills(tmp_path):
    from cloud_hub.pipa_media import plan_scene_mix
    plan = plan_scene_mix(_shots11())
    img_idx = [i for i, v in plan.items()
               if v["mix_role"] == "generated_image"][0]
    beat = "hook" if img_idx <= 5 else "way_1"
    scenes = tmp_path / "pipa-scenes"
    scenes.mkdir()
    Image.new("RGB", (1280, 720)).save(
        scenes / scene_filename(beat, img_idx))
    out = write_scene_requests(
        tmp_path, title="T", theme="cost", shots=_shots11(),
        intents={})
    assert out["fulfilled_count"] == 1
    assert out["image_count"] == 1 and out["video_count"] == 0
    assert out["pending_count"] == 2  # so os 2 Veo


def test_rhythm_gate_variety_mix_ok_and_monotone_fails():
    from cloud_hub.pipa_media import plan_scene_mix
    shots = _shots11()
    plan = plan_scene_mix(shots)
    for sh in shots:
        sh["mix_role"] = plan[sh["index"]]["mix_role"]
        sh["camera_motion"] = plan[sh["index"]]["camera_motion"]
        sh["downloaded_sha256"] = f"sha{sh['index']}"
    gate = rhythm_gate(shots)
    assert gate["ok"], gate["reasons"]
    assert gate["mix_counts"]["generated_video"] == 2
    assert len(gate["visual_types"]) >= 3
    # monotono: tudo imagem estatica licenciada
    mono = [dict(sh, mix_role="licensed",
                 selected_asset={**sh["selected_asset"],
                                 "asset_type": "image"})
            for sh in _shots11()]
    gate2 = rhythm_gate(mono)
    assert not gate2["ok"]
    assert any("monotono" in r or "sequencia" in r
               for r in gate2["reasons"])


def test_mix_long_video_veo_cap_and_hook_stills_not_static_run():
    from cloud_hub.pipa_media import plan_scene_mix
    shots = []
    for i in range(1, 91):
        shots.append({"index": i, "beat": "hook" if i <= 5 else
                      f"way_{(i // 12) + 1}", "kind": "licensed",
                      "duration_seconds": 6.5,
                      "start_seconds": (i - 1) * 6.5,
                      "selected_asset": {"source": "pexels",
                                         "source_asset_id": f"a{i}",
                                         "asset_type": "video",
                                         "sha256": f"s{i}"},
                      "downloaded_sha256": f"s{i}"})
    plan = plan_scene_mix(shots)
    roles = [v["mix_role"] for v in plan.values()]
    assert roles.count("generated_video") <= 8
    assert roles.count("generated_image") <= 7
    # hook: 3 stills overlay Ken Burns nao reprova sequencia
    hook = [dict(sh, selected_asset={
        **sh["selected_asset"], "asset_type": "image"},
        hook_overlay_burned=True, motion="ken_burns_strong")
        for sh in _shots11()[:3]]
    rest = _shots11()[3:]
    gate = rhythm_gate(hook + rest)
    assert not any("sequencia" in r for r in gate["reasons"]), gate
    # designado pendente nao conta como gerado real
    pend = _shots11()
    plan11 = plan_scene_mix(pend)
    for sh in pend:
        sh["mix_role"] = plan11[sh["index"]]["mix_role"]
        if sh["mix_role"].startswith("generated"):
            sh["scene_request_status"] = "pending_pipa"
        sh["downloaded_sha256"] = f"sha{sh['index']}"
    gate2 = rhythm_gate(pend)
    assert gate2["actual_mix_counts"].get(
        "generated_video", 0) == 0
    assert gate2["mix_counts"]["generated_video"] == 2


def test_rhythm_gate_resultado_prova_mix_hook_overlay_not_photo():
    # Fixture do resultado-prova60 2026-12-22 (blocked fotos
    # 6/10, sequencia 5, hook_motion_stills 0): 5 stills do hook
    # com overlay (asset original video convertido p/ still,
    # motion sobrescrito pelo mix), 1 grafico, 4 videos e 1
    # imagem licenciada intercalada. Veo pendente nao reprova.
    shots = []
    motions = ["dolly_in", "ken_burns_pan_left",
               "ken_burns_zoom_out", "ken_burns_pan_right",
               "ken_burns_zoom_in"]
    for i in range(1, 12):
        pipa = i in (1, 2)
        shots.append({
            "index": i, "beat": "hook" if i <= 5 else "way_1",
            "kind": "graphic" if i == 6 else "licensed",
            "duration_seconds": 2.3 if i <= 3 else 5.7,
            "start_seconds": (i - 1) * 2.3 if i <= 3
            else 6.9 + (i - 4) * 5.7,
            "motion": motions[i - 1] if i <= 5 else "cut",
            "camera_motion": motions[i - 1] if i <= 5 else "cut",
            "hook_overlay_burned": i <= 5,
            "mix_role": ("generated_video" if i in (1, 7) else
                         "generated_image" if i == 2 else
                         "graphic" if i == 6 else "licensed"),
            "scene_request_status": ("pending_pipa"
                                     if i in (1, 7) else None),
            "provenance": SCENE_PROVENANCE if pipa else None,
            "downloaded_sha256": f"s{i}",
            "selected_asset": {
                "source": SCENE_PROVENANCE if pipa else "pexels",
                "source_asset_id": f"a{i}",
                "asset_type": "image" if i <= 5 or i == 9
                else "video"}})
    gate = rhythm_gate(shots)
    assert gate["ok"], gate["reasons"]
    assert gate["hook_motion_stills"] == 5
    assert gate["photos"] == 1 and gate["static_scenes"] == 1
    assert gate["video_scenes"] == 4
    assert gate["max_static_run"] == 1
    assert gate["actual_mix_counts"]["hook_motion_still"] == 5
    assert gate["actual_mix_counts"]["licensed_image"] == 1
    # sem overlay, os mesmos stills do hook voltam a contar foto
    bare = [dict(sh, hook_overlay_burned=False) for sh in shots]
    gate2 = rhythm_gate(bare)
    assert not gate2["ok"]
    assert gate2["hook_motion_stills"] == 0


def test_rhythm_gate_pending_generic_static_not_exempt():
    # Review PR #53: pending_pipa generico (generated_image)
    # nao isenta foto/sequencia; so Veo designado no teto.
    shots = [{
        "index": i, "beat": "hook" if i <= 3 else "way_1",
        "kind": "licensed", "duration_seconds": 2.3 if i <= 3 else 5.7,
        "start_seconds": (i - 1) * 2.3 if i <= 3 else 6.9 + (i - 4) * 5.7,
        "motion": "cut", "mix_role": "generated_image",
        "scene_request_status": "pending_pipa",
        "downloaded_sha256": f"p{i}",
        "selected_asset": {"source": "pexels",
                           "source_asset_id": f"a{i}",
                           "asset_type": "image"}}
        for i in range(1, 12)]
    gate = rhythm_gate(shots)
    assert not gate["ok"], gate
    assert gate["pending_static_fallbacks"] == 0
    assert gate["photos"] == 11
