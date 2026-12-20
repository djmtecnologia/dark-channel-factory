"""Fail-fast OPP_THUMBNAIL_APPROVED_FILE: invalido bloqueia
antes de carregar oportunidade/buscar/vetar/renderizar."""
import pytest
from PIL import Image

from cloud_hub.opportunity_engine import OpportunityBlocked
from cloud_hub.opportunity_production import OpportunityProduction


def _producer():
    producer = OpportunityProduction.__new__(OpportunityProduction)
    producer._monotonic = lambda: 0.0
    producer._started = 0.0

    def _never(*args, **kwargs):
        raise AssertionError(
            "nao deveria carregar oportunidade/buscar/vetar")
    producer._load_opportunity = _never
    return producer


def test_missing_override_blocks_before_any_work(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "OPP_THUMBNAIL_APPROVED_FILE", "thumb-aprovada.jpg")
    with pytest.raises(OpportunityBlocked) as exc:
        _producer().produce(rank=1, proof_seconds=60)
    msg = str(exc.value)
    assert "nao encontrado" in msg
    assert str(tmp_path / "thumb-aprovada.jpg") in msg
    assert "nada foi buscado" in msg


def test_invalid_format_blocks_before_any_work(
        tmp_path, monkeypatch):
    bad = tmp_path / "thumb-aprovada.jpg"
    bad.write_text("not an image")
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(bad))
    with pytest.raises(OpportunityBlocked) as exc:
        _producer().produce(rank=1, proof_seconds=60)
    assert str(bad) in str(exc.value)


def test_small_image_blocks_before_any_work(
        tmp_path, monkeypatch):
    small = tmp_path / "thumb-aprovada.jpg"
    Image.new("RGB", (100, 100)).save(small)
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(small))
    with pytest.raises(OpportunityBlocked) as exc:
        _producer().produce(rank=1, proof_seconds=60)
    assert "320x180" in str(exc.value)


def test_valid_override_passes_fail_fast(tmp_path, monkeypatch):
    thumb = tmp_path / "thumb-aprovada.jpg"
    Image.new("RGB", (1280, 720), (20, 20, 60)).save(thumb)
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(thumb))
    producer = _producer()
    # Valido: passa do fail-fast e chega no carregamento
    # (sentinela), provando que nao bloqueou a toa.
    with pytest.raises(AssertionError):
        producer.produce(rank=1, proof_seconds=60)


def test_no_override_passes_fail_fast(monkeypatch):
    monkeypatch.delenv(
        "OPP_THUMBNAIL_APPROVED_FILE", raising=False)
    with pytest.raises(AssertionError):
        _producer().produce(rank=1, proof_seconds=60)
