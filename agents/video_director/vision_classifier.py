"""Classificador de visão real (Gemini/OpenAI) — P0.19.6 fechamento.

Contrato consumido por asset_validator_p0193 / quality_gate_p019:
    classifier(frame_path, context) -> {"labels": [...],
        "periodo_estimado": str, "confianca": float 0..1}

- Sem SDK: REST via urllib (stdlib), chave só de variável de ambiente
  (GEMINI_API_KEY/GOOGLE_API_KEY ou OPENAI_API_KEY). Nunca loga a chave.
- Fail-closed: qualquer erro/sem chave -> labels vazios e confianca 0,
  o que faz o validador rejeitar (nunca aprova por omissão).
- Transporte injetável (http_post) para testes sem rede.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional

PROMPT = """Analise este frame de vídeo e responda SOMENTE com JSON válido:
{{"labels": ["elementos visuais concretos, incluindo a AÇÃO que acontece na cena, em português e inglês quando útil"],
 "periodo_estimado": "época visual estimada, ex.: anos 1930, contemporâneo",
 "confianca": 0.0}}
Contexto da cena narrada: {narration}
Período histórico narrado: {period}
Liste anacronismos visíveis (turbina eólica moderna, smartphone, carro moderno, tela LED, drone, QR code) como labels explícitas se presentes. Não invente elementos que não estejam no frame."""

FAIL_CLOSED = {"labels": [], "periodo_estimado": None, "confianca": 0.0}


def _http_post_json(url: str, payload: Dict[str, Any],
                    headers: Dict[str, str], timeout: float = 60.0) -> Dict[str, Any]:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def parse_vision_json(text: str) -> Dict[str, Any]:
    """Extrai o JSON da resposta do modelo; inválido -> fail-closed."""
    if not text:
        return dict(FAIL_CLOSED)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return dict(FAIL_CLOSED)
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return dict(FAIL_CLOSED)
    labels = [str(l) for l in data.get("labels", []) if str(l).strip()]
    try:
        confianca = float(data.get("confianca", data.get("confidence", 0.0)) or 0.0)
    except (TypeError, ValueError):
        confianca = 0.0
    return {"labels": labels,
            "periodo_estimado": data.get("periodo_estimado"),
            "confianca": max(0.0, min(1.0, confianca))}


def _frame_b64(frame_path: Path) -> tuple[str, str]:
    mime = mimetypes.guess_type(str(frame_path))[0] or "image/jpeg"
    return mime, base64.b64encode(Path(frame_path).read_bytes()).decode("ascii")


class GeminiVisionClassifier:
    def __init__(self, api_key: Optional[str] = None,
                 model: Optional[str] = None,
                 http_post: Callable = _http_post_json):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY") \
            or os.environ.get("GOOGLE_API_KEY") or ""
        self.model = model or os.environ.get("DCF_VISION_MODEL", "gemini-2.0-flash")
        self.http_post = http_post

    def __call__(self, frame_path: Path, context: Dict[str, Any]) -> Dict[str, Any]:
        if not self.api_key or not Path(frame_path).exists():
            return dict(FAIL_CLOSED)
        try:
            mime, b64 = _frame_b64(Path(frame_path))
            prompt = PROMPT.format(
                narration=context.get("narration_excerpt", ""),
                period=context.get("historical_period", ""))
            url = ("https://generativelanguage.googleapis.com/v1beta/models/"
                   f"{self.model}:generateContent")
            data = self.http_post(url, {"contents": [{"parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime, "data": b64}}]}]},
                {"x-goog-api-key": self.api_key})
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return parse_vision_json(text)
        except Exception:
            return dict(FAIL_CLOSED)


class OpenAIVisionClassifier:
    def __init__(self, api_key: Optional[str] = None,
                 model: Optional[str] = None,
                 http_post: Callable = _http_post_json):
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY") or ""
        self.model = model or os.environ.get("DCF_VISION_MODEL", "gpt-4o-mini")
        self.http_post = http_post

    def __call__(self, frame_path: Path, context: Dict[str, Any]) -> Dict[str, Any]:
        if not self.api_key or not Path(frame_path).exists():
            return dict(FAIL_CLOSED)
        try:
            mime, b64 = _frame_b64(Path(frame_path))
            prompt = PROMPT.format(
                narration=context.get("narration_excerpt", ""),
                period=context.get("historical_period", ""))
            data = self.http_post(
                "https://api.openai.com/v1/chat/completions",
                {"model": self.model, "response_format": {"type": "json_object"},
                 "messages": [{"role": "user", "content": [
                     {"type": "text", "text": prompt},
                     {"type": "image_url", "image_url": {
                         "url": f"data:{mime};base64,{b64}"}}]}]},
                {"Authorization": f"Bearer {self.api_key}"})
            return parse_vision_json(data["choices"][0]["message"]["content"])
        except Exception:
            return dict(FAIL_CLOSED)


def get_default_frame_classifier() -> Optional[Callable]:
    """DCF_VISION_PROVIDER=gemini|openai; sem chave retorna None
    (validador segue fail-closed, nunca aprova sem visão)."""
    provider = os.environ.get("DCF_VISION_PROVIDER", "").lower()
    if provider == "openai":
        clf = OpenAIVisionClassifier()
        return clf if clf.api_key else None
    if provider == "gemini":
        clf = GeminiVisionClassifier()
        return clf if clf.api_key else None
    gemini = GeminiVisionClassifier()
    if gemini.api_key:
        return gemini
    openai = OpenAIVisionClassifier()
    return openai if openai.api_key else None
