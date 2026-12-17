"""Vetagem visual Ollama (P0.21): cliente unico, erro por causa.

Causa provavel da falha P0.20: folha de contato grande (1280px)
com format="json" sem schema e parse rigido; qualquer desvio virava
RuntimeError generico engolido como "(RuntimeError)" no relatorio.
Aqui: imagem reduzida, schema estrito com fallback schema->json->
text em HTTP 400 (padrao que ja funciona na visao do Opportunity),
parse tolerante e VisionVettingError com etapa/HTTP/modelo/duracao/
trecho sanitizado/traceback — nunca erro generico sem causa.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, Optional


def _sanitize(text: Any, limit: int = 200) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    clean = re.sub(r"(?i)(api[_-]?key|token|secret|password|bearer)"
                   r"[\s:=]*\S*", "[redigido]", clean)
    clean = re.sub(r"(?i)([?&]key=)[^&\s]+", r"\1[redigido]", clean)
    return clean[:limit]


class VisionVettingError(RuntimeError):
    def __init__(self, kind: str, detail: str, *, stage: str = "",
                 http_status: Optional[int] = None, model: str = "",
                 duration_seconds: Optional[float] = None,
                 snippet: str = "", cause: Optional[BaseException] = None):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.diagnostic: Dict[str, Any] = {
            "kind": kind, "detail": _sanitize(detail, 300),
            "stage": stage or kind, "http_status": http_status,
            "model": model,
            "duration_seconds": (round(duration_seconds, 2)
                                 if duration_seconds is not None else None),
            "response_snippet": _sanitize(snippet),
            "traceback": "".join(traceback.format_exception(
                type(cause), cause, cause.__traceback__))
            if cause is not None else "".join(
                traceback.format_stack(limit=8)),
        }


def parse_json_object(text: Any) -> Dict[str, Any]:
    raw = str(text or "")
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", raw):
        try:
            parsed, _ = decoder.raw_decode(raw[match.start():])
        except ValueError:
            continue
        if isinstance(parsed, dict) and parsed:
            return parsed
    raise VisionVettingError(
        "invalid_json", "resposta de vetagem sem JSON valido",
        stage="parse", snippet=raw)


def contact_sheet_schema() -> Dict[str, Any]:
    """P0.22: avaliacao individual por candidato da folha.

    Lista so de numeros aprovados nao e evidencia semantica: cada
    thumbnail julgada volta com descricao do que foi visto,
    correspondencia com a intencao da batida e decisao.
    """
    return {"type": "object",
            "properties": {"evaluations": {
                "type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "index": {"type": "integer"},
                        "description": {"type": "string",
                                        "maxLength": 160},
                        "correspondence": {"type": "string",
                                           "maxLength": 160},
                        "relevance_score": {"type": "number",
                                            "minimum": 0,
                                            "maximum": 100},
                        "decision": {"type": "string",
                                     "enum": ["APPROVE", "REJECT"]}},
                    "required": ["index", "description",
                                 "correspondence",
                                 "relevance_score", "decision"],
                    "additionalProperties": False}}},
            "required": ["evaluations"],
            "additionalProperties": False}


def single_image_schema() -> Dict[str, Any]:
    return {"type": "object", "properties": {
        "description": {"type": "string", "maxLength": 300},
        "correspondence": {"type": "string", "maxLength": 300},
        "incompatible_elements": {"type": "array",
                                  "items": {"type": "string"}},
        "relevance_score": {"type": "number", "minimum": 0,
                            "maximum": 100},
        "decision": {"type": "string", "enum": ["APPROVE", "REJECT"]},
        "justification": {"type": "string", "maxLength": 300}},
        "required": ["description", "correspondence",
                     "incompatible_elements", "relevance_score",
                     "decision", "justification"],
        "additionalProperties": False}


def reduce_image(image_bytes: bytes, max_side: int = 896) -> bytes:
    from PIL import Image
    with Image.open(io.BytesIO(image_bytes)) as im:
        rgb = im.convert("RGB")
        rgb.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=82)
        return buf.getvalue()


class OllamaVisionClient:
    """POST /api/generate com imagem; http_post injetavel p/ teste:
    http_post(url, payload, timeout) -> (status, dict)."""

    def __init__(self, base_url: str, model: str, timeout: int = 180,
                 http_post: Optional[Callable] = None,
                 monotonic: Callable[[], float] = time.monotonic):
        self.base_url = str(base_url or "http://localhost:11434").rstrip("/")
        self.model = model or "llava"
        self.timeout = int(timeout)
        self._http_post = http_post
        self._monotonic = monotonic

    def _post(self, payload: Dict[str, Any]):
        if self._http_post is not None:
            return self._http_post(
                f"{self.base_url}/api/generate", payload, self.timeout)
        import requests
        try:
            resp = requests.post(f"{self.base_url}/api/generate",
                                 json=payload, timeout=self.timeout)
        except requests.Timeout as exc:
            raise VisionVettingError(
                "timeout", f"timeout de vetagem apos {self.timeout}s",
                stage="http_post", model=self.model, cause=exc) from exc
        except requests.ConnectionError as exc:
            raise VisionVettingError(
                "connection", "Ollama inacessivel (connection error)",
                stage="http_post", model=self.model, cause=exc) from exc
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data

    def generate(self, prompt: str, image_bytes: bytes,
                 schema: Dict[str, Any]) -> Dict[str, Any]:
        started = self._monotonic()
        try:
            reduced = reduce_image(image_bytes)
        except Exception as exc:
            raise VisionVettingError(
                "image_encode", f"imagem invalida p/ vetagem: {exc}",
                stage="image_encode", model=self.model,
                cause=exc) from exc
        modes = [("schema", schema), ("json", "json"), ("text", None)]
        last_error = ""
        http_calls = 0
        for mode, fmt in modes:
            payload: Dict[str, Any] = {
                "model": self.model, "prompt": prompt, "stream": False,
                "keep_alive": "10m",
                "options": {"temperature": 0, "num_predict": 1024},
                "images": [base64.b64encode(reduced).decode()]}
            if fmt is not None:
                payload["format"] = fmt
            http_calls += 1
            try:
                status, data = self._post(payload)
            except VisionVettingError as exc:
                exc.diagnostic["duration_seconds"] = round(
                    self._monotonic() - started, 2)
                exc.diagnostic["output_mode"] = mode
                exc.diagnostic["http_calls"] = http_calls
                raise
            duration = self._monotonic() - started
            if status == 200:
                text = data.get("response") if isinstance(data, dict) else None
                try:
                    parsed = parse_json_object(text)
                except VisionVettingError as exc:
                    exc.diagnostic.update(
                        model=self.model, duration_seconds=round(duration, 2),
                        output_mode=mode, http_status=status)
                    raise
                parsed["_vetting_meta"] = {
                    "model": self.model, "output_mode": mode,
                    "duration_seconds": round(duration, 2),
                    "image_bytes_sent": len(reduced),
                    "image_sha256_sent": hashlib.sha256(
                        reduced).hexdigest(),
                    "http_calls": http_calls,
                    # Metadado de ENVIO apenas: nao prova que o
                    # modelo interpretou os pixels; a prova
                    # semantica e a descricao/correspondencia
                    # devolvida por candidato (P0.22).
                    "pixels_sent": True,
                    "semantic_proof": "model_response_only"}
                return parsed
            server_error = _sanitize(
                (data or {}).get("error") if isinstance(data, dict) else "")
            last_error = server_error
            if status == 400 and mode != "text":
                continue  # schema/json recusado: tenta proximo modo
            kind = "model_missing" if status == 404 else "http"
            raise VisionVettingError(
                kind, f"Ollama vetagem HTTP {status}"
                + (f": {server_error}" if server_error else ""),
                stage="http_post", http_status=status, model=self.model,
                duration_seconds=duration, snippet=server_error)
        raise VisionVettingError(
            "schema_refused", "Ollama recusou schema/json/text (HTTP 400)"
            + (f": {last_error}" if last_error else ""),
            stage="http_post", http_status=400, model=self.model,
            duration_seconds=self._monotonic() - started,
            snippet=last_error)


def vet_single_image(image_path: str, narration: str, intent: str,
                     client: OllamaVisionClient) -> Dict[str, Any]:
    """Teste isolado P0.21: 1 imagem real + narracao -> estruturado."""
    data = Path(image_path).read_bytes()
    prompt = (
        "You are vetting one stock-video frame for a YouTube video. "
        f"Narration: {_sanitize(narration, 300)}\n"
        f"Visual intent: {_sanitize(intent, 300)}\n"
        "Describe ONLY what is actually visible in the image. Reply "
        "JSON only with description, correspondence, "
        "incompatible_elements (list), relevance_score 0-100, "
        "decision APPROVE or REJECT, justification. Reject unreadable "
        "code, glitch artifacts, subscribe/social animations, green "
        "screen, watermarks and scenes unrelated to the narration.")
    parsed = client.generate(prompt, data, single_image_schema())
    meta = parsed.pop("_vetting_meta", {})
    decision = str(parsed.get("decision") or "").upper()
    score = parsed.get("relevance_score")
    if decision not in ("APPROVE", "REJECT") or isinstance(score, bool) \
            or not isinstance(score, (int, float)) \
            or not 0 <= float(score) <= 100 \
            or not str(parsed.get("description") or "").strip() \
            or (decision == "APPROVE" and float(score) < 50):
        raise VisionVettingError(
            "invalid_response", "vetagem isolada sem decision/score valido",
            stage="validate", model=client.model,
            snippet=json.dumps(parsed)[:200])
    return {"status": "vetted", "decision": decision,
            "relevance_score": float(score),
            "description": _sanitize(parsed.get("description"), 300),
            "correspondence": _sanitize(parsed.get("correspondence"), 300),
            "incompatible_elements": [
                _sanitize(x, 120) for x in
                (parsed.get("incompatible_elements") or [])
                if isinstance(x, str)],
            "justification": _sanitize(parsed.get("justification"), 300),
            "evidence": {
                "model": meta.get("model") or client.model,
                "decision": decision,
                "description": _sanitize(
                    parsed.get("description"), 300),
                "correspondence": _sanitize(
                    parsed.get("correspondence"), 300),
                "relevance_score": float(score),
                "image_sha256_sent": meta.get("image_sha256_sent"),
                "intent": _sanitize(intent, 300),
                "narration": _sanitize(narration, 300)},
            "meta": meta}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Teste isolado de vetagem visual Ollama (P0.21)")
    parser.add_argument("--image", required=True)
    parser.add_argument("--narration", required=True)
    parser.add_argument("--intent", default="")
    parser.add_argument("--model", default="llava")
    parser.add_argument("--base-url", default="http://localhost:11434")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--output-file", default=None)
    args = parser.parse_args(argv)
    client = OllamaVisionClient(args.base_url, args.model, args.timeout)
    try:
        result = vet_single_image(args.image, args.narration,
                                  args.intent, client)
        code = 0
    except VisionVettingError as exc:
        result = {"status": "NOT_VETTED", "error": exc.detail,
                  "diagnostic": exc.diagnostic}
        code = 2
    except OSError as exc:
        result = {"status": "NOT_VETTED",
                  "error": f"imagem ilegivel: {exc}",
                  "diagnostic": {"kind": "image_read",
                                 "stage": "read_image",
                                 "detail": _sanitize(str(exc), 300)}}
        code = 2
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output_file:
        Path(args.output_file).write_text(text, encoding="utf-8")
    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
