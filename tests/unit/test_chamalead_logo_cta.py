import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
# desktop_node importa deps pesadas; testa asset + composicao via fonte
from PIL import Image
ROOT = os.path.join(os.path.dirname(__file__), "..", "..")

def test_logo_asset_transparente_e_aparada():
    import base64, io
    raw = base64.b64decode(open(os.path.join(ROOT, "assets", "chamalead-logo.png.b64")).read())
    im = Image.open(io.BytesIO(raw))
    assert im.mode == "RGBA"
    assert im.getchannel("A").getextrema()[0] == 0
    assert im.getbbox() == (0, 0, im.width, im.height)

def test_label_compoe_logo_sem_cobrir_texto():
    src = open(os.path.join(ROOT, "desktop_node.py"), encoding="utf-8").read()
    assert "CHAMALEAD_LOGO_PATH" in src and "alpha_composite" in src
    assert "x=12+_logo_w" in src  # texto deslocado, logo nao cobre
    assert "QR_LABEL_WIDTH-24-_logo_w" in src
