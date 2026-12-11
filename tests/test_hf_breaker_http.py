"""Regressão: breaker HF só armava em exceção de conexão.

Erro HTTP (401 sem token / 503) repetia a chamada REST em cada
variante/short (15x no log 12 en-US), demorando o fallback gradiente.
Agora status != 200 também arma o circuit breaker neste processo.
"""
import ast
import io
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]


def _load_fetch_hf():
    """Extrai _fetch_hf_image sem importar o módulo (PIL/hf_hub/shared)."""
    src = (ROOT / "agents/designer/thumbnail_generator.py").read_text(
        encoding="utf-8")
    tree = ast.parse(src)
    nodes = [n for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name == "_fetch_hf_image"]
    assert nodes, "_fetch_hf_image não encontrada"
    ns = {"io": io, "logger": MagicMock(), "_HF_UNAVAILABLE": False}
    exec(compile(ast.Module(body=nodes, type_ignores=[]),
                 "thumbnail_generator.py", "exec"), ns)
    return ns


def _ns_with_rest(status_code=None, content=b"", exc=None):
    ns = _load_fetch_hf()
    # InferenceClient sempre falha -> cai no REST, como no log.
    client = MagicMock()
    client.text_to_image.side_effect = RuntimeError("client down")
    ns["InferenceClient"] = MagicMock(return_value=client)
    requests = MagicMock()
    if exc is not None:
        requests.post.side_effect = exc
    else:
        resp = MagicMock()
        resp.status_code = status_code
        resp.content = content
        requests.post.return_value = resp
    ns["requests"] = requests
    return ns


class TestHfBreakerHttp(unittest.TestCase):
    def test_http_401_arms_breaker_15_calls_1_attempt(self):
        ns = _ns_with_rest(status_code=401)
        results = [ns["_fetch_hf_image"]("prompt") for _ in range(15)]
        self.assertEqual(results, [None] * 15)
        self.assertTrue(ns["_HF_UNAVAILABLE"])
        self.assertEqual(ns["requests"].post.call_count, 1)
        self.assertEqual(ns["InferenceClient"].call_count, 1)

    def test_http_503_arms_breaker(self):
        ns = _ns_with_rest(status_code=503)
        for _ in range(15):
            self.assertIsNone(ns["_fetch_hf_image"]("prompt"))
        self.assertTrue(ns["_HF_UNAVAILABLE"])
        self.assertEqual(ns["requests"].post.call_count, 1)

    def test_connection_error_still_arms_breaker(self):
        ns = _ns_with_rest(exc=ConnectionError("dns fail"))
        for _ in range(15):
            self.assertIsNone(ns["_fetch_hf_image"]("prompt"))
        self.assertTrue(ns["_HF_UNAVAILABLE"])
        self.assertEqual(ns["requests"].post.call_count, 1)

    def test_http_200_success_does_not_arm_breaker(self):
        ns = _ns_with_rest(status_code=200, content=b"img-bytes")
        self.assertEqual(ns["_fetch_hf_image"]("prompt"), b"img-bytes")
        self.assertFalse(ns["_HF_UNAVAILABLE"])
        # Próxima variante tenta de novo normalmente.
        self.assertEqual(ns["_fetch_hf_image"]("prompt"), b"img-bytes")
        self.assertEqual(ns["requests"].post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
