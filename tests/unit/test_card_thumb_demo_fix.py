import pathlib
ROOT = pathlib.Path(__file__).resolve().parents[2]

def test_graphic_overlay_skips_hook_burned_base():
    s = (ROOT/"cloud_hub/opportunity_production.py").read_text()
    assert 'not _prev.get("hook_overlay_burned")' in s

def test_thumb_fulfilled_sha_preserved():
    s = (ROOT/"cloud_hub/opportunity_production.py").read_text()
    assert "fulfilled_sha256" in s
    assert '_sha256_file(path) == req["fulfilled_sha256"]' in s

def test_demo_crop_above_burned_caption():
    s = (ROOT/"desktop_node.py").read_text()
    assert "crop=iw:ih*0.74:0:0" in s
    assert "crop=iw:ih*0.86" not in s
