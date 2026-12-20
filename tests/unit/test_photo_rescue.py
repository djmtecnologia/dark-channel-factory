"""Resgate video-primeiro fotos 5/10 (bloqueio 2026-12-19)."""
from __future__ import annotations

import hashlib

from cloud_hub.manual_dynamic import rhythm_gate, select_shot_candidates


def _shot(i, asset_type, **kw):
    shot = {"index": i, "beat": "hook" if i <= 3 else "way_1",
            "kind": "licensed", "duration_seconds": 6.0,
            "start_seconds": (i - 1) * 6.0,
            "query": "subscription bills laptop",
            "selected_asset": {
                "source": "pexels", "source_asset_id": f"a{i}",
                "asset_type": asset_type,
                "sha256": hashlib.sha256(str(i).encode()).hexdigest()}}
    shot.update(kw)
    return shot


def test_hook_motion_stills_nao_sao_foto_parada():
    # Prova real: 3 stills hook overlay + 2 fotos + 5 videos +
    # 1 grafico = gate contava 5/10 e bloqueava.
    shots = [_shot(i, "image", hook_overlay_burned=True,
                   motion="ken_burns_strong",
                   duration_seconds=2.3,
                   start_seconds=(i - 1) * 2.3) for i in (1, 2, 3)]
    shots += [_shot(i, "image") for i in (4, 5)]
    shots += [_shot(i, "video") for i in range(6, 11)]
    shots.append({"index": 11, "beat": "way_1", "kind": "graphic",
                  "duration_seconds": 6.0, "start_seconds": 60.0})
    gate = rhythm_gate(shots)
    assert gate["photos"] == 2
    assert gate["hook_motion_stills"] == 3
    assert gate["videos"] == 5
    assert gate["ok"] is True


def test_foto_real_acima_teto_continua_bloqueando():
    shots = [_shot(i, "image") for i in range(1, 6)]
    shots += [_shot(i, "video") for i in range(6, 11)]
    gate = rhythm_gate(shots)
    assert gate["ok"] is False
    assert any("fotos paradas 5/10" in r for r in gate["reasons"])


def _candidate(i, asset_type):
    return {"source": "pexels", "source_asset_id": f"c{i}",
            "asset_type": asset_type,
            "page_url": f"https://www.pexels.com/video/c{i}/",
            "download_url": f"https://videos.pexels.com/c{i}.mp4",
            "license": "pexels_license", "width": 1920,
            "height": 1080,
            "tags_text": "subscription bills laptop calculator",
            "sha256": hashlib.sha256(f"c{i}".encode()).hexdigest()}


def test_photo_cap_override_forca_video_no_resgate():
    shots = [{"index": i, "beat": "way_1", "kind": "licensed",
              "duration_seconds": 6.0,
              "query": "subscription bills laptop"}
             for i in range(1, 6)]
    pool = {"way_1": [_candidate(1, "image")]
            + [_candidate(i, "video") for i in range(2, 7)]}
    selected, missing = select_shot_candidates(
        shots, pool, photo_cap_override=0)
    assert missing == []
    assert all((s.get("selected_asset") or {}).get("asset_type")
               == "video" for s in selected)


def test_still_fora_do_hook_nao_isenta_gate():
    # hook_overlay_burned fora da batida hook nao vira isencao:
    # foto real continua contando no teto (review #45).
    shots = [_shot(i, "image", hook_overlay_burned=True,
                   motion="ken_burns_strong") for i in range(4, 9)]
    shots += [_shot(i, "video") for i in range(9, 14)]
    gate = rhythm_gate(shots)
    assert gate["hook_motion_stills"] == 0
    assert gate["photos"] == 5
    assert gate["ok"] is False
