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
import math
import os
import re
import threading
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
                                        "maxLength": 80},
                        "correspondence": {"type": "string",
                                           "maxLength": 80},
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
        "description": {"type": "string", "maxLength": 160},
        "correspondence": {"type": "string", "maxLength": 160},
        "incompatible_elements": {"type": "array", "maxItems": 3,
                                  "items": {"type": "string",
                                            "maxLength": 60}},
        "relevance_score": {"type": "number", "minimum": 0,
                            "maximum": 100},
        "decision": {"type": "string", "enum": ["APPROVE", "REJECT"]},
        "justification": {"type": "string", "maxLength": 160}},
        "required": ["description", "correspondence",
                     "incompatible_elements", "relevance_score",
                     "decision", "justification"],
        "additionalProperties": False}


DEFAULT_MAX_SIDE = 512
DEFAULT_TIMEOUT_SECONDS = 420
# Pos-#43: cache hit reaproveitou aprovacoes anteriores a
# blocklist v3/v4 (CAD/codigo voltaram). Versao entra na chave
# e no meta: bump invalida todo cache antigo e re-veta.
VETTING_CACHE_VERSION = 6  # blocklist v10 kanban/aluguel: re-veta tudo


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except ValueError:
        return default
    return max(lo, min(hi, value))


def configured_max_side() -> int:
    """512px: visao antiga aprovou em 188s/353s nesse tamanho;
    896px estourou 180s numa imagem so (teste real 2026-12-17)."""
    return _env_int("OPP_VISION_MAX_SIDE", DEFAULT_MAX_SIDE, 256, 896)


def configured_timeout() -> int:
    return _env_int("OPP_DYNAMIC_VISION_TIMEOUT_SECONDS",
                    DEFAULT_TIMEOUT_SECONDS, 10, 900)


def reduce_image(image_bytes: bytes, max_side: int = DEFAULT_MAX_SIDE) -> bytes:
    from PIL import Image
    with Image.open(io.BytesIO(image_bytes)) as im:
        rgb = im.convert("RGB")
        rgb.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=70)
        return buf.getvalue()


def _valid_score(value: Any, minimum: Any = None,
                 maximum: Any = None) -> bool:
    """Numero finito dentro da faixa do schema.

    Auditoria adversarial: NaN/inf/fora da faixa passava no
    isinstance e era cacheado (json aceita NaN/Infinity) -
    hit posterior reaproveitava score invalido p/ sempre.
    """
    if isinstance(value, bool) or not isinstance(
            value, (int, float)) or not math.isfinite(value):
        return False
    if isinstance(minimum, (int, float)) and value < minimum:
        return False
    if isinstance(maximum, (int, float)) and value > maximum:
        return False
    return True


def normalize_evaluations(parsed, schema):
    """llava as vezes devolve 1 avaliacao solta (way_1 24/12:
    objeto unico sem evaluations, 272s jogados fora) ou lista
    no topo. Normaliza p/ {"evaluations": [...]} sem inventar
    evidencia: campos continuam validados depois."""
    if not isinstance(schema, dict) or "evaluations" not in \
            (schema.get("required") or []):
        return parsed
    if isinstance(parsed, list):
        return {"evaluations": parsed}
    if isinstance(parsed, dict) and "evaluations" not in parsed \
            and {"index", "description", "correspondence",
                 "relevance_score", "decision"} <= set(parsed):
        return {"evaluations": [parsed]}
    return parsed


class OllamaVisionClient:
    """POST /api/generate com imagem; http_post injetavel p/ teste:
    http_post(url, payload, timeout) -> (status, dict)."""

    def __init__(self, base_url: str, model: str,
                 timeout: Optional[int] = None,
                 http_post: Optional[Callable] = None,
                 monotonic: Callable[[], float] = time.monotonic,
                 max_side: Optional[int] = None,
                 num_predict: int = 384,
                 cache_dir: Optional[str] = None,
                 progress: Optional[Callable[[str], None]] = None):
        self.base_url = str(base_url or "http://localhost:11434").rstrip("/")
        self.model = model or "llava"
        # Clamp tambem p/ valor explicito (CLI/chamador): timeout
        # negativo/zero quebrava requests fora do VisionVettingError
        # e max_side gigante anulava o ganho de performance.
        self.timeout = (max(1, min(900, int(timeout))) if timeout
                        else configured_timeout())
        self._http_post = http_post
        self._monotonic = monotonic
        self.max_side = (max(256, min(896, int(max_side))) if max_side
                         else configured_max_side())
        self.num_predict = max(64, min(1024, int(num_predict)))
        if cache_dir is None:
            cache_dir = os.getenv("OPP_VETTING_CACHE_DIR",
                                  "opportunities/.vetting-cache")
        self.cache_dir = (None if str(cache_dir).strip().lower()
                          in ("", "0", "off", "none") else str(cache_dir))
        self._progress = progress

    def _emit(self, message: str) -> None:
        if self._progress is not None:
            try:
                self._progress(message)
            except Exception:
                pass

    def _post(self, payload: Dict[str, Any]):
        if self._http_post is not None:
            return self._http_post(
                f"{self.base_url}/api/generate", payload, self.timeout)
        import requests
        try:
            resp = requests.post(f"{self.base_url}/api/generate",
                                 json=payload, timeout=self.timeout)
        except requests.Timeout as exc:
            err = VisionVettingError(
                "timeout", f"timeout de vetagem apos {self.timeout}s",
                stage="http_post", model=self.model, cause=exc)
            err.diagnostic["next_step"] = (
                "llava em CPU e lento: aqueça o modelo "
                "(ollama run llava), reduza OPP_VISION_MAX_SIDE "
                "(padrao 512) ou suba "
                "OPP_DYNAMIC_VISION_TIMEOUT_SECONDS; timeout NAO "
                "e aprovacao (NOT_VETTED)")
            raise err from exc
        except requests.ConnectionError as exc:
            raise VisionVettingError(
                "connection", "Ollama inacessivel (connection error)",
                stage="http_post", model=self.model, cause=exc) from exc
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data

    def _cache_path(self, key: str) -> Optional[Path]:
        return Path(self.cache_dir) / f"{key}.json" if self.cache_dir else None

    @staticmethod
    def _payload_matches_schema(parsed: Any,
                                schema: Dict[str, Any]) -> bool:
        """Estrutura minima do schema: cache/resposta fora disso
        nunca vira aprovacao nem envenena o cache p/ sempre."""
        if not isinstance(parsed, dict):
            return False
        props = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in parsed:
                return False
            kind = (props.get(key) or {}).get("type")
            value = parsed[key]
            if kind == "string" and not isinstance(value, str):
                return False
            if kind == "array" and not isinstance(value, list):
                return False
            if kind == "number" and not _valid_score(
                    value, (props.get(key) or {}).get("minimum"),
                    (props.get(key) or {}).get("maximum")):
                return False
        evaluations = parsed.get("evaluations")
        if "evaluations" in (schema.get("required") or []):
            if not isinstance(evaluations, list) or not evaluations:
                return False
            for entry in evaluations:
                if not isinstance(entry, dict):
                    return False
                if not isinstance(entry.get("index"), int) \
                        or isinstance(entry.get("index"), bool) \
                        or not str(entry.get("description")
                                   or "").strip() \
                        or not str(entry.get("correspondence")
                                   or "").strip() \
                        or not _valid_score(
                            entry.get("relevance_score"), 0, 100) \
                        or str(entry.get("decision") or "").upper() \
                        not in ("APPROVE", "REJECT"):
                    return False
        return True

    @staticmethod
    def _payload_sha(parsed: Dict[str, Any]) -> str:
        body = {k: v for k, v in parsed.items()
                if k != "_vetting_meta"}
        return hashlib.sha256(json.dumps(
            body, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    def generate(self, prompt: str, image_bytes: bytes,
                 schema: Dict[str, Any],
                 cache_key_parts: str = "") -> Dict[str, Any]:
        started = self._monotonic()
        try:
            reduced = reduce_image(image_bytes, self.max_side)
        except Exception as exc:
            raise VisionVettingError(
                "image_encode", f"imagem invalida p/ vetagem: {exc}",
                stage="image_encode", model=self.model,
                cause=exc) from exc
        image_sha = hashlib.sha256(reduced).hexdigest()
        prompt_sha = hashlib.sha256(prompt.encode()).hexdigest()
        schema_sha = hashlib.sha256(json.dumps(
            schema, sort_keys=True).encode()).hexdigest()
        parts_sha = hashlib.sha256(
            cache_key_parts.encode()).hexdigest()
        cache_key = hashlib.sha256(json.dumps({
            "image_sha256": image_sha, "model": self.model,
            "base_url": self.base_url,
            "prompt_sha256": prompt_sha,
            "cache_version": VETTING_CACHE_VERSION,
            "schema_sha256": schema_sha,
            "parts_sha256": parts_sha}, sort_keys=True).encode()
            ).hexdigest()
        cache_path = self._cache_path(cache_key)
        if cache_path is not None and cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(
                    encoding="utf-8"))
                meta = cached.get("_vetting_meta") or {}
                # Hit so com integridade completa: mesma imagem/
                # modelo/prompt/schema/intencao, payload integro
                # (hash confere) e estrutura do schema valida.
                # Qualquer desvio = cache ignorado e rechama;
                # cache adulterado/ilegivel nunca aprova.
                if meta.get("image_sha256_sent") == image_sha \
                        and meta.get("model") == self.model \
                        and meta.get("prompt_sha256") == prompt_sha \
                        and meta.get("cache_version") \
                        == VETTING_CACHE_VERSION \
                        and meta.get("schema_sha256") == schema_sha \
                        and meta.get("parts_sha256") == parts_sha \
                        and meta.get("payload_sha256") \
                        == self._payload_sha(cached) \
                        and self._payload_matches_schema(
                            cached, schema):
                    meta.update(cache_hit=True, http_calls=0,
                                duration_seconds=0.0)
                    cached["_vetting_meta"] = meta
                    self._emit("vetagem visual: cache hit "
                               "(0 chamadas, 0s)")
                    return cached
            except Exception:
                pass  # cache ilegivel nunca aprova: chama de novo
        self._emit(
            f"vetagem visual Ollama ({self.model}, imagem "
            f"{self.max_side}px, timeout {self.timeout}s): "
            "llava em CPU pode levar minutos; aguardando...")
        stop_heartbeat = threading.Event()

        def _heartbeat() -> None:
            while not stop_heartbeat.wait(30):
                self._emit("vetagem visual aguardando llava... "
                           f"{self._monotonic() - started:.0f}s "
                           f"decorridos (timeout {self.timeout}s)")

        heartbeat = threading.Thread(target=_heartbeat, daemon=True)
        heartbeat.start()
        try:
            return self._generate_uncached(
                prompt, reduced, schema, started, cache_path,
                prompt_sha, schema_sha, parts_sha)
        finally:
            stop_heartbeat.set()

    def _generate_uncached(self, prompt, reduced, schema, started,
                           cache_path, prompt_sha="", schema_sha="",
                           parts_sha="") -> Dict[str, Any]:
        modes = [("schema", schema), ("json", "json"), ("text", None)]
        last_error = ""
        http_calls = 0
        for mode, fmt in modes:
            payload: Dict[str, Any] = {
                "model": self.model, "prompt": prompt, "stream": False,
                "keep_alive": "10m",
                "options": {"temperature": 0,
                            "num_predict": self.num_predict,
                            "num_ctx": 2048},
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
                    parsed = normalize_evaluations(parsed, schema)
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
                    "pixels_sent": True, "cache_hit": False,
                    "max_side": self.max_side,
                    "prompt_sha256": prompt_sha,
                    "cache_version": VETTING_CACHE_VERSION,
                    "schema_sha256": schema_sha,
                    "parts_sha256": parts_sha,
                    "payload_sha256": self._payload_sha(parsed),
                    "semantic_proof": "model_response_only"}
                # So cacheia resposta estruturalmente valida:
                # formato antigo/invalido cacheado bloquearia a
                # vetagem p/ sempre via hit (envenenamento).
                if cache_path is not None and \
                        self._payload_matches_schema(parsed, schema):
                    tmp = None
                    try:
                        cache_path.parent.mkdir(parents=True,
                                                exist_ok=True)
                        tmp = cache_path.with_name(
                            f".{cache_path.stem}.{os.getpid()}."
                            f"{threading.get_ident()}.tmp")
                        tmp.write_text(json.dumps(
                            parsed, ensure_ascii=False),
                            encoding="utf-8")
                        tmp.replace(cache_path)
                    except Exception:
                        if tmp is not None:
                            try:
                                tmp.unlink(missing_ok=True)
                            except Exception:
                                pass
                self._emit(
                    f"vetagem visual concluida em {duration:.0f}s")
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
        "Vet one video frame. Describe ONLY what is visible. "
        f"Narration: {_sanitize(narration, 200)} "
        f"Intent: {_sanitize(intent, 200)} "
        "JSON only: description, correspondence, "
        "incompatible_elements, relevance_score 0-100, decision "
        "APPROVE/REJECT, justification. REJECT code/glitch/"
        "subscribe/green-screen/watermark/unrelated. REJECT "
        "kanban/task-board/Trello-like columns of cards and "
        "papers showing rent/lease/fictional money amounts.")
    parsed = client.generate(prompt, data, single_image_schema(),
                             cache_key_parts=f"single|{intent}")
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
    parser.add_argument("--timeout", type=int, default=None,
                        help="padrao 420s ou "
                        "OPP_DYNAMIC_VISION_TIMEOUT_SECONDS")
    parser.add_argument("--max-side", type=int, default=None)
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--output-file", default=None)
    args = parser.parse_args(argv)
    client = OllamaVisionClient(
        args.base_url, args.model, args.timeout,
        max_side=args.max_side, num_predict=320,
        cache_dir="" if args.no_cache else None,
        progress=lambda m: print(m, flush=True))
    print(f"teste isolado llava: timeout {client.timeout}s, "
          f"imagem {client.max_side}px; pode levar minutos em CPU",
          flush=True)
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
