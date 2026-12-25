"""Motor BoFu (fundo de funil) + monetização multi-região.

Comparação / review direto / melhor alternativa para os 4 canais
(en-US, es-ES, fr-FR, de-DE), integrado ao pipeline existente sem
duplicá-lo: este módulo só planeja roteiro, CTA, descrição/comentário
fixado e o plano de publicação. Render, mix, thumb, trilha e vetagem
continuam nos módulos atuais; prova de 60s antes do render cheio e
vetagem fail-closed não mudam.

Regras duras:
- link de afiliado SÓ da ferramenta apresentada no vídeo;
- placeholder (``SEU_LINK_*``) é inválido/pending: nunca publicado,
  nunca substituído por link inventado;
- preço/claim só com evidência (fonte + data); sem evidência, a
  linguagem é condicional ("confira o preço atual");
- sem promessa de renda garantida;
- publicação/fixar comentário: NENHUMA execução real aqui. Só plano
  dry-run atrás de autorização explícita; upload desligado padrão.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

BOFU_FORMATS = ("comparison", "review", "alternative")
REGIONS: Dict[str, Dict[str, str]] = {
    "en-US": {"language": "en", "currency": "USD",
              "tone": "direct, ROI and fast decision"},
    "es-ES": {"language": "es", "currency": "EUR",
              "tone": "español europeo natural"},
    "fr-FR": {"language": "fr", "currency": "EUR",
              "tone": "français naturel"},
    "de-DE": {"language": "de", "currency": "EUR",
              "tone": "direkt und sachlich"},
}
DEFAULT_CONFIG_PATH = Path("config/affiliates.json")

_CTA_DEFAULT = {
    "en-US": "If you want to try the tool shown in this video, the "
             "official link is in the pinned comment and in the "
             "description below.",
    "es-ES": "Si quieres probar la herramienta mostrada en este "
             "vídeo, el enlace oficial está en el primer comentario "
             "fijado y en la descripción.",
    "fr-FR": "Si vous voulez tester l'outil présenté dans cette "
             "vidéo, le lien officiel est dans le premier commentaire "
             "épinglé et dans la description.",
    "de-DE": "Wenn du das im Video gezeigte Tool testen möchtest, "
             "findest du den offiziellen Link im angepinnten ersten "
             "Kommentar und in der Videobeschreibung.",
}
_DISCLOSURE_DEFAULT = {
    "en-US": "Affiliate disclosure: some links are affiliate links. "
             "I may earn a commission at no extra cost to you.",
    "es-ES": "Aviso de afiliados: algunos enlaces son de afiliado y "
             "pueden generar una comisión sin coste adicional.",
    "fr-FR": "Transparence affiliation : certains liens sont des "
             "liens d'affiliation, sans coût supplémentaire pour vous.",
    "de-DE": "Transparenzhinweis: Einige Links sind Affiliate-Links. "
             "Für dich entstehen keine zusätzlichen Kosten.",
}
# Frases por idioma: (hook, critérios, vale, não vale, preço condicional,
# veredito, próximo vídeo)
_PHRASES = {
    "en-US": (
        "By the end you will know which option fits your case, what "
        "it really costs you in time and money, and when to skip both.",
        "We compare on the same criteria: what it does, ease of use, "
        "real cost, limits, and who it is for.",
        "Worth it if", "Skip it if",
        "Check the current price in your currency before deciding; "
        "plans and limits change.",
        "Verdict: choose by your bottleneck, not by hype.",
        "Next video on this channel goes deeper on the winner."),
    "es-ES": (
        "Al final sabrás qué opción encaja en tu caso, cuánto te "
        "cuesta de verdad en tiempo y dinero, y cuándo evitar ambas.",
        "Comparamos con los mismos criterios: qué hace, facilidad de "
        "uso, coste real, límites y para quién es.",
        "Merece la pena si", "Evítalo si",
        "Comprueba el precio actual en tu moneda antes de decidir; "
        "los planes y límites cambian.",
        "Veredicto: elige por tu cuello de botella, no por el hype.",
        "El próximo vídeo del canal profundiza en la ganadora."),
    "fr-FR": (
        "À la fin, vous saurez quelle option convient à votre cas, "
        "ce qu'elle vous coûte vraiment en temps et en argent, et "
        "quand éviter les deux.",
        "Nous comparons avec les mêmes critères : ce qu'il fait, "
        "facilité d'usage, coût réel, limites et pour qui il est fait.",
        "Ça vaut le coup si", "À éviter si",
        "Vérifiez le prix actuel dans votre devise avant de décider ; "
        "les offres et limites changent.",
        "Verdict : choisissez selon votre goulot d'étranglement, "
        "pas selon le battage.",
        "La prochaine vidéo de la chaîne approfondit le gagnant."),
    "de-DE": (
        "Am Ende weißt du, welche Option zu deinem Fall passt, was "
        "sie dich wirklich an Zeit und Geld kostet und wann du beide "
        "überspringen solltest.",
        "Wir vergleichen mit denselben Kriterien: Funktion, "
        "Bedienung, echte Kosten, Grenzen und Zielgruppe.",
        "Lohnt sich, wenn", "Überspringen, wenn",
        "Prüfe den aktuellen Preis in deiner Währung vor der "
        "Entscheidung; Pläne und Grenzen ändern sich.",
        "Fazit: Entscheide nach deinem Engpass, nicht nach Hype.",
        "Das nächste Video auf diesem Kanal vertieft den Gewinner."),
}
_FORBIDDEN = re.compile(
    r"(?i)guaranteed income|renda garantida|ingresos garantizados|"
    r"revenu garanti|garantiertes einkommen|get rich|secret trick")
_PLACEHOLDER = re.compile(
    r"(?i)SEU[_-]?LINK|YOUR[_-]?LINK|placeholder|example\.|"
    r"localhost|todo|change[_-]?me|insert[_-]?link")


def _clean(value: Any, limit: int = 300) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = re.sub(r"https?://\S+", "", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def validate_affiliate_link(url: Any) -> Optional[str]:
    """None se válido; motivo se inválido/pending. Nunca inventa link."""
    raw = str(url or "").strip()
    if not raw:
        return "link ausente (pending)"
    if _PLACEHOLDER.search(raw):
        return "placeholder nao configurado (pending)"
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.hostname:
        return "link deve ser https com host"
    if parsed.username or parsed.password:
        return "link com credencial recusado"
    if parsed.port not in (None, 443):
        return "porta nao padrao recusada"
    if "." not in parsed.hostname:
        return "host invalido"
    return None


def load_affiliates_config(path: Any = None,
                           data: Optional[Dict[str, Any]] = None
                           ) -> Dict[str, Any]:
    if data is not None:
        config = data
    else:
        config_path = Path(path or DEFAULT_CONFIG_PATH)
        if not config_path.is_file():
            return {"default_product": None, "products": {},
                    "config_status": "missing",
                    "config_path": str(config_path)}
        config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(
            config.get("products"), dict):
        raise ValueError("config/affiliates.json invalido: "
                         "esperado objeto com 'products'")
    config = dict(config)
    config.setdefault("config_status", "loaded")
    return config


def resolve_affiliate(config: Dict[str, Any], product_key: str,
                      region: str,
                      presented_products: Sequence[str]
                      ) -> Dict[str, Any]:
    """Link só se produto apresentado E link válido na região."""
    if region not in REGIONS:
        return {"status": "invalid_region", "url": None,
                "reason": f"regiao nao suportada: {region}"}
    presented = {str(p).strip().lower() for p in presented_products}
    key = str(product_key or "").strip().lower()
    product = (config.get("products") or {}).get(key) or {}
    base = {"product_key": key,
            "product_name": _clean(product.get("name"), 60) or key,
            "region": region, "currency": REGIONS[region]["currency"],
            "url": None}
    if key not in presented:
        return {**base, "status": "not_presented",
                "reason": "afiliado so da ferramenta apresentada "
                          "no video"}
    if not product:
        return {**base, "status": "pending",
                "reason": "produto nao configurado"}
    url = (product.get("links") or {}).get(region)
    reason = validate_affiliate_link(url)
    if reason:
        return {**base, "status": "pending", "reason": reason}
    return {**base, "status": "configured", "url": str(url).strip(),
            "reason": None}


def _localized(product: Dict[str, Any], field: str, region: str,
               defaults: Dict[str, str]) -> str:
    value = (product.get(field) or {}).get(region)
    return _clean(value, 400) or defaults[region]


def _price_line(product_info: Dict[str, Any], region: str) -> str:
    """Preço só com evidência fonte+data; senão condicional."""
    evidence = product_info.get("price_evidence") or {}
    amount = _clean(evidence.get("amount"), 40)
    source = _clean(evidence.get("source"), 120)
    checked = _clean(evidence.get("checked_at"), 20)
    try:
        checked_date = date.fromisoformat(checked)
    except ValueError:
        checked_date = None
    if (amount and re.fullmatch(r"[0-9][0-9., ]{0,20}", amount)
            and source and checked_date
            and checked_date <= date.today()):
        return (f"{amount} ({REGIONS[region]['currency']}, "
                f"{source}, {checked})")
    return _PHRASES[region][4]


def build_bofu_script(*, format: str, region: str,
                      products: Sequence[Dict[str, Any]],
                      config: Dict[str, Any],
                      affiliate_product: Optional[str] = None,
                      qr_available: bool = False) -> Dict[str, Any]:
    """Roteiro BoFu determinístico honesto + cena CTA dedicada.

    ``products``: [{key, name, does, worth_if, skip_if,
    price_evidence?}] — só estes são apresentados; afiliado fora
    desta lista nunca entra.
    """
    if format not in BOFU_FORMATS:
        raise ValueError(f"formato BoFu invalido: {format}")
    if region not in REGIONS:
        raise ValueError(f"regiao invalida: {region}")
    presented = [str(p.get("key") or "").strip().lower()
                 for p in products if p.get("key")]
    if len(set(presented)) != len(presented):
        raise ValueError("ferramenta apresentada duplicada")
    if format == "comparison" and len(presented) < 2:
        raise ValueError("comparison exige 2+ ferramentas apresentadas")
    if not presented:
        raise ValueError("nenhuma ferramenta apresentada")
    hook, criteria, worth, skip, _price, verdict, next_video = \
        _PHRASES[region]
    names = [_clean(p.get("name"), 60) or p["key"] for p in products]
    title_words = {"en-US": ("vs", "alternative", "review"),
                   "es-ES": ("vs", "alternativa a", "reseña de"),
                   "fr-FR": ("vs", "alternative à", "avis sur"),
                   "de-DE": ("vs", "Alternative zu", "Test:")}[region]
    if format == "comparison":
        title = f"{names[0]} {title_words[0]} {names[1]}"
    elif format == "alternative":
        title = f"{title_words[1]} {names[0]}"
    else:
        title = f"{title_words[2]} {names[0]}"
    beats: List[Dict[str, Any]] = [
        {"beat": "hook", "narration": hook},
        {"beat": "criteria", "narration": criteria}]
    for info in products:
        name = _clean(info.get("name"), 60) or info["key"]
        does = _clean(info.get("does"), 300)
        worth_if = _clean(info.get("worth_if"), 200)
        skip_if = _clean(info.get("skip_if"), 200)
        narration = " ".join(x for x in [
            f"{name}.", does,
            f"{worth} {worth_if}." if worth_if else "",
            f"{skip} {skip_if}." if skip_if else "",
            _price_line(info, region)] if x)
        beats.append({"beat": f"product_{info['key']}",
                      "narration": narration})
    beats.append({"beat": "verdict", "narration": verdict})
    # Cena CTA dedicada narrada — só com afiliado apresentado+válido.
    affiliate = None
    if affiliate_product:
        affiliate = resolve_affiliate(config, affiliate_product,
                                      region, presented)
    product_cfg = (config.get("products") or {}).get(
        str(affiliate_product or "").lower()) or {}
    if affiliate and affiliate["status"] == "configured":
        cta_text = _localized(product_cfg, "cta_hooks", region,
                              _CTA_DEFAULT)
        if qr_available:
            cta_text += " " + {
                "en-US": "QR code on screen.",
                "es-ES": "Código QR en pantalla.",
                "fr-FR": "Code QR à l'écran.",
                "de-DE": "QR-Code auf dem Bildschirm."}[region]
        disclosure = _localized(product_cfg, "disclosure", region,
                                _DISCLOSURE_DEFAULT)
        beats.append({"beat": "cta_affiliate", "scene": "dedicated_cta",
                      "narration": f"{cta_text} {disclosure}",
                      "qr_on_screen": bool(qr_available)})
    else:
        beats.append({"beat": "cta_affiliate", "scene": "dedicated_cta",
                      "narration": next_video,
                      "affiliate_status": (affiliate or {}).get(
                          "status", "not_configured")})
    beats.append({"beat": "retention_next", "narration": next_video})
    script = {"format": format, "region": region,
              "currency": REGIONS[region]["currency"],
              "tone": REGIONS[region]["tone"], "title": title,
              "presented_products": presented, "beats": beats,
              "affiliate": affiliate,
              "proof_seconds_first": 60,
              "upload_enabled": False, "publishes": False}
    errors = validate_bofu_script(script)
    if errors:
        raise ValueError("; ".join(errors))
    return script


def validate_bofu_script(script: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    text = " ".join(b.get("narration", "") for b in script.get("beats", []))
    if _FORBIDDEN.search(text):
        errors.append("promessa proibida no roteiro BoFu")
    affiliate = script.get("affiliate") or {}
    if affiliate.get("url") and affiliate.get("product_key") not in \
            script.get("presented_products", []):
        errors.append("link de produto nao apresentado")
    if affiliate.get("url") and validate_affiliate_link(
            affiliate["url"]):
        errors.append("link placeholder/invalido no roteiro")
    return errors


def build_description_and_pinned(script: Dict[str, Any],
                                 config: Dict[str, Any]
                                 ) -> Dict[str, Any]:
    region = script["region"]
    affiliate = script.get("affiliate") or {}
    product_cfg = (config.get("products") or {}).get(
        affiliate.get("product_key") or "") or {}
    disclosure = _localized(product_cfg, "disclosure", region,
                            _DISCLOSURE_DEFAULT)
    lines = [script["title"], "",
             f"{script['currency']}. "
             f"{_PHRASES[region][4]}"]
    pinned = None
    if affiliate.get("status") == "configured" and affiliate.get("url"):
        lines += ["", f"{affiliate['product_name']}: {affiliate['url']}",
                  disclosure]
        pinned = (f"{affiliate['product_name']}: {affiliate['url']} "
                  f"— {disclosure}")
    # Sem afiliado configurado, sem disclosure de link inexistente.
    return {"description": "\n".join(lines),
            "pinned_comment": pinned,
            "affiliate_status": affiliate.get("status",
                                              "not_configured")}


def publish_plan(script: Dict[str, Any], *,
                 explicit_authorization: bool = False,
                 proof_approved: bool = False,
                 vetting_status: str = "not_vetted") -> Dict[str, Any]:
    """Plano dry-run de publicação + comentário fixado. NÃO executa.

    Execução real exige autorização explícita do Derik, prova de 60s
    aprovada, vetagem ok (fail-closed) e link configurado — e mesmo
    assim fica para entrega separada com OAuth/Playwright auditados.
    """
    blockers: List[str] = ["execucao real fora desta entrega (dry-run)"]
    if not explicit_authorization:
        blockers.append("sem autorizacao explicita de publicacao")
    if not proof_approved:
        blockers.append("prova de 60s nao aprovada")
    if vetting_status != "ok":
        blockers.append("vetagem visual nao ok (fail-closed)")
    affiliate = script.get("affiliate") or {}
    if affiliate.get("status") != "configured":
        blockers.append("link de afiliado pending/invalido")
    return {
        "mode": "dry_run_only", "executes": False,
        "upload_enabled": False, "publishes": False,
        "blockers": blockers,
        "steps": [
            "1. upload via YouTube Data API v3 (OAuth do canal) "
            "somente apos autorizacao explicita",
            "2. descricao localizada com link + disclosure",
            "3. comentario com link via API; fixar: API nao fixa "
            "comentario — fallback Playwright/manual auditado, "
            "nunca conta real sem autorizacao separada",
            "4. conferir link/comentario fixado e registrar evidencia",
        ],
        "region": script["region"],
    }


def build_bofu_plan(*, format: str, region: str,
                    products: Sequence[Dict[str, Any]],
                    config: Dict[str, Any],
                    affiliate_product: Optional[str] = None,
                    qr_available: bool = False) -> Dict[str, Any]:
    script = build_bofu_script(
        format=format, region=region, products=products, config=config,
        affiliate_product=affiliate_product, qr_available=qr_available)
    return {"script": script,
            **build_description_and_pinned(script, config),
            "publish_plan": publish_plan(script)}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="BoFu dry-run (sem publicar, sem render)")
    parser.add_argument("--format", choices=BOFU_FORMATS,
                        default="comparison")
    parser.add_argument("--region", choices=sorted(REGIONS),
                        default="en-US")
    parser.add_argument("--products", default="semrush,make",
                        help="chaves apresentadas, separadas por virgula")
    parser.add_argument("--affiliate", default=None)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--output-file", default=None)
    args = parser.parse_args(argv)
    config = load_affiliates_config(args.config)
    products = []
    for key in [k.strip().lower() for k in args.products.split(",")
                if k.strip()]:
        cfg = (config.get("products") or {}).get(key) or {}
        products.append({"key": key,
                         "name": cfg.get("name") or key.title()})
    plan = build_bofu_plan(
        format=args.format, region=args.region, products=products,
        config=config,
        affiliate_product=args.affiliate or config.get(
            "default_product"))
    text = json.dumps(plan, ensure_ascii=False, indent=2)
    if args.output_file:
        Path(args.output_file).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
