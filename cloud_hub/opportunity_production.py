"""Produção piloto a partir de oportunidade APROVADA — sprint pós-Sprint 4.

Liga a oportunidade aprovada por Derik (brief + 7 cenas licenciadas) ao
pipeline de render existente (``desktop_node.render_video``), SEM publicar:

- só oportunidade ``approved`` produz; ``pending_derik``/``rejected``/
  ``adjust_requested`` recusam sem exceção e sem flag de override;
  cenas parciais só com ``allow_partial`` explícito (renderiza só as
  cenas licenciadas resolvidas, parcial declarado no relatório QC);
- idempotente por ``VideoJob.idempotency_key = opp-pilot:<id>``:
  repetir o comando não duplica job, não regasta roteiro (cache no
  ``script_data``), não rebaixa asset já materializado (cache em disco
  com SHA256) e, se já estiver ``AWAITING_APPROVAL``, é no-op;
- ``--dry-run`` é plano somente-leitura: não cria job, não baixa asset,
  não chama LLM/render, não gasta quota/custo;
- roteiro hook/desenvolvimento/prova/CTA a partir do brief/demanda:
  LLM local estruturado (Ollama, teto próprio do comando explícito) ou
  template honesto determinístico se o LLM estiver indisponível/falhar
  na validação — sem promessa garantida, com transparência de custo e
  declaração de uso de IA; nenhum número/resultado inventado;
- cenas: somente os assets licenciados selecionados na oportunidade
  (proveniência/licença/SHA256 registrados); o render piloto usa o
  arquivo local materializado e NÃO busca b-roll novo, não gera hook
  por IA externa e não injeta cena de CTA/inscrição de terceiro;
- thumbnail: variante A/B/C aprovada por Derik no pacote VCI é usada
  (zero chamada paga); pendente, gera A/B/C 1280x720 via OpenRouter
  Images API a partir da estratégia remodelada do pacote VCI (sem
  anexar/copiar referência, rosto, logo ou texto original), com teto
  DURO de US$ 1.00/vídeo aprovado por Derik (configurável só p/ baixo;
  reserva antes de cada tentativa, retries e reexecuções contam,
  custo real de ``usage.cost`` registrado quando a API devolve) e
  gate de legibilidade 320x180 + 168x94; sem chave/teto/modelo sem
  custo estimado ou falha, cai p/ variantes locais originais
  (Pillow) com parcial honesto declarado, marcadas ``pending_derik``
  sem bloquear o render — aprovação final continua de Derik;
- afiliado: sem produto configurado em ``OPP_AFFILIATE_JSON`` fica
  ``affiliate_pending`` e a descrição não contém link algum; com
  produto, injeta link na descrição/comentário fixado e QR local se a
  lib estiver instalada (senão ``qr_pending`` declarado);
- upload/publicação desligados POR CONSTRUÇÃO neste caminho: não há
  flag que ligue, nenhuma chamada de publish/upload é feita e o job
  termina em ``AWAITING_APPROVAL`` (status existente do lifecycle) com
  ``review_status=pending_derik_review`` no relatório; QC reprovado
  termina ``FAILED_QC`` (nunca sucesso).

Reaproveitamento do pipeline real (auditado em desktop_node.py):
narração TTS (``generate_voice_master``), legendas Whisper amarelas
burn-in (``generate_subtitles_locally`` + ``assemble_production``),
montagem FFmpeg 30fps com loudnorm true-peak TP=-1.5, Quality Gate
cena-preta/legenda duplicada + ValidatorAgent (``FAILED_QC``) e
metadata .txt para revisão humana. O piloto pede 1920x1080 ao
``assemble_production`` (default legado continua 1280x720) e pula os
Shorts derivados (piloto é só o vídeo longo aprovado).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlparse
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from cloud_hub.global_viral_scout import MonitoringProfile, ScoutStore, _aware
from cloud_hub.professional_video_critic import (
    card_keywords, evaluate_pvc, thumbnail_alignment,
    build_metadata_text)
from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, MANUAL_FORMAT, affiliate_qr_windows, landing_qr_windows,
    MIN_RELEVANCE_SCORE,
    ARCHITECT_FORMAT, PHOTO_MAX_RATIO, WAYS,
    architect_proof_report, build_architect_script,
    build_manual_script, validate_architect_script, vetting_description_blocked,
    blocked_candidate_reason, build_shot_list,
    candidate_rank_score, candidate_relevance, contact_sheet_vetting,
    merge_rescue_vetting,
    beat_visual_intent, graphic_fallback_budget, manual_title,
    proof_slice, valid_vetting_evidence,
    affiliate_qr_label, audit_manual_script, graphic_subtitle,
    hook_overlay_allowed, motion_graphic_text, render_graphic_card,
    render_graphic_overlay, render_hook_overlay,
    rhythm_gate, rescue_deficit, select_shot_candidates,
    script_cache_current, stamp_script_cache,
    validate_manual_script,
)
from cloud_hub.pipa_media import (
    MUSIC_MIX, MUSIC_PROVENANCE, SCENE_PROVENANCE,
    plan_scene_mix, write_music_request, write_scene_requests)
from cloud_hub.retention_engine import allocate_demo_first, retention_report
from cloud_hub.bofu_engine import build_bofu_plan, load_affiliates_config
from cloud_hub.playbook_integration import (
    apply_demo_assets, derive_demo_tool, playbook_report,
    queue_order)
from cloud_hub.opportunity_engine import (
    PREVIEW_ALLOWED_HOSTS, STATUS_APPROVED, THEME_LABELS, OpportunityBlocked,
    OpportunityConfig, _clean, _guarantee_reason, _loads, affiliate_fit_for,
    default_search_transport, opp_opportunities, validate_candidate,
)

PILOT_VERSION = "opp-production-pilot-v1"
REVIEW_STATUS = "pending_derik_review"
DB_STATUS_AWAITING = "AWAITING_APPROVAL"
DB_STATUS_FAILED_QC = "FAILED_QC"
SECTIONS = ("hook", "development", "proof", "cta_affiliate")
# Calibração real 2026-12-14: roteiro de ~1.207 palavras narrado por
# Edge en-US-GuyNeural a +10% rendeu 384,34s (~3,14 palavras/s), não
# os 525s planejados a 2,3 palavras/s; o Validator STANDARD_10MIN
# reprovou abaixo de 480s. Miramos 570s com margem, sem baixar o QC.
NARRATION_WORDS_PER_SECOND = 3.15
QC_MIN_DURATION_SECONDS = 480.0
SCRIPT_TARGET_DURATION_SECONDS = 570.0
# Review PR #29: 5% de margem (504s) é fino p/ variação de
# TTS/voz/idioma fora da calibração en-US; 540s = QC + 12,5%,
# ainda abaixo do alvo de 570s e do template (~590s).
SCRIPT_MIN_ESTIMATED_SECONDS = 540.0

_LANGUAGE_CODES = {"en": "en-US", "de": "de-DE", "es": "es-ES",
                   "fr": "fr-FR", "pt": "pt-BR"}
_PROFILE_TIMEZONES = {"us_aibusinessus": "America/New_York",
                      "de_kibusiness": "Europe/Berlin",
                      "es_negociosconia": "Europe/Madrid",
                      "fr_secretsargentia": "Europe/Paris"}

# Tetos do comando explícito de produção (opt-in, como --retitle-top):
# roteiro é Ollama local (custo/quota 0). Thumbnail OpenRouter tem
# teto próprio aprovado por Derik em 2026-12-14: US$ 1.00/vídeo
# (correção dele: não US$ 5). É teto DURO no código: config/env/CLI
# só reduzem ou desligam (0), nunca sobem acima de US$ 1.00.
SCRIPT_LLM_DEFAULT_MAX_CALLS = 2
MAX_ASSET_BYTES = {"image": 25 * 1024 * 1024, "video": 250 * 1024 * 1024}
THUMBNAIL_HARD_CAP_USD = 1.00
THUMBNAIL_DEFAULT_CAP_USD = 1.00
# Modelo default custo-benefício (fonte oficial OpenRouter consultada
# 2026-12-14): Seedream 4.5, US$ 0.04/imagem flat independente do
# tamanho, 16:9 suportado, via Images API dedicada
# (POST https://openrouter.ai/api/v1/images). 3 variantes = US$ 0.12
# esperados; com 1 retry/variante, pior caso reservado US$ 0.24.
THUMBNAIL_DEFAULT_MODEL = "bytedance-seed/seedream-4.5"
THUMBNAIL_KNOWN_COST_USD_PER_CALL = {
    "bytedance-seed/seedream-4.5": 0.04,
}
THUMBNAIL_OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/images"
THUMBNAIL_W, THUMBNAIL_H = 1280, 720
THUMB_TEXT_ZONE_W = 620  # zona livre do texto; still a direita

def vetting_picks(candidates, beat, allowed, limit=6):
    """6 previews mais relevantes p/ folha de vetagem.

    Candidatos do pool NAO carregam relevance_score (a relevancia e
    calculada na selecao contra o plano); ordenar pelo campo ausente
    mantinha os 6 primeiros da busca. Calcula candidate_relevance
    contra a batida (way_N -> way_number)."""
    way = None
    text = str(beat or "")
    if text.startswith("way_"):
        try:
            way = int(text.split("_", 1)[1])
        except ValueError:
            way = None
    shot = {"beat": text, "way_number": way, "query": ""}
    pool = []
    for c in candidates:
        preview = (c.get("preview_url") or c.get("thumbnail_url")
                   or c.get("image_url"))
        if preview and not blocked_candidate_reason(c) \
                and allowed(str(preview)):
            pool.append({**c, "preview_url": preview})
    return sorted(
        pool,
        key=lambda c: -candidate_rank_score(c, shot))[:limit]
THUMBNAIL_MAX_IMAGE_BYTES = 15 * 1024 * 1024
THUMBNAIL_MAX_PIXELS = 3840 * 2160
_MODEL_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/"
                            r"[A-Za-z0-9][A-Za-z0-9._:-]*$")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _clamp(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, number))


def _money(value: Any) -> Optional[float]:
    """Float monetário finito >= 0, ou None (inválido = fail-closed)."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return round(number, 6)


# Queries de resgate licenciadas p/ dor de leads (prova 29/12:
# queries antigas de assinatura/cartao nao casavam com o tema).
LEAD_RESCUE_QUERIES = {
    "hook": ["phone ringing unanswered small business",
             "missed call customer waiting phone",
             "business owner unanswered phone messages"],
    "way_1": ["small business owner answering customer phone",
              "owner replying customer message phone",
              "customer message answered quickly phone"],
    "way_2": ["business owner calling customer back phone",
              "owner checking phone messages reminder",
              "follow up customer phone call small business"],
    "way_4": ["worker answering phone on the job",
              "small business owner phone customer message",
              "technician answering customer call work"]}
LEAD_GENERIC_QUERIES = ["small business owner phone customer",
                        "customer waiting message phone",
                        "missed call phone ringing"]


class ProductionConfig:
    """Config do piloto (envs OPP_PRODUCTION_*/OPP_SCRIPT_*; clampadas)."""

    def __init__(self, *, script_llm_max_calls: Optional[int] = None,
                 time_budget_seconds: Optional[int] = None,
                 thumbnail_max_cost_usd: Optional[float] = None,
                 thumbnail_model: Optional[str] = None,
                 thumbnail_max_attempts_per_variant: Optional[int]
                 = None,
                 dynamic_vision_max_calls: Optional[int] = None):
        self.script_llm_max_calls = _clamp(
            script_llm_max_calls if script_llm_max_calls is not None
            else _env_int("OPP_SCRIPT_LLM_MAX_CALLS_PER_RUN",
                          SCRIPT_LLM_DEFAULT_MAX_CALLS), 0, 6,
            SCRIPT_LLM_DEFAULT_MAX_CALLS)
        self.script_model = _clean(
            os.getenv("OPP_SCRIPT_MODEL")
            or os.getenv("OLLAMA_MODEL_TITLE", "qwen2.5:3b"), 80) \
            or "qwen2.5:3b"
        self.script_timeout = _clamp(
            _env_int("OPP_SCRIPT_OLLAMA_TIMEOUT_SECONDS", 300), 10, 900, 300)
        self.script_structured_output = os.getenv(
            "OPP_SCRIPT_STRUCTURED_OUTPUT", "schema").strip().lower()
        if self.script_structured_output not in ("schema", "json", "text"):
            self.script_structured_output = "schema"
        # Orçamento de tempo total do comando (s; 0 = sem limite).
        # Checado entre estágios; render em andamento não é morto aqui
        # (watchdog do desktop_node cuida do FFmpeg) — ao estourar antes
        # do render, para com job retomável sem regastar roteiro/cena.
        self.time_budget_seconds = _clamp(
            time_budget_seconds if time_budget_seconds is not None
            else _env_int("OPP_PRODUCTION_TIME_BUDGET_SECONDS", 5400),
            0, 14400, 5400)
        self.ollama_base_url = os.getenv(
            "OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
        # --- thumbnail OpenRouter (teto duro US$ 1.00/vídeo) ---
        # Valor inválido desliga (0) em vez de voltar ao default:
        # dinheiro é fail-closed. Acima de 1.00 é clampado p/ 1.00.
        raw_cap = thumbnail_max_cost_usd if \
            thumbnail_max_cost_usd is not None else os.getenv(
                "OPP_THUMBNAIL_MAX_COST_USD",
                str(THUMBNAIL_DEFAULT_CAP_USD))
        cap = _money(raw_cap)
        self.thumbnail_max_cost_usd = min(
            cap if cap is not None else 0.0, THUMBNAIL_HARD_CAP_USD)
        model = _clean(thumbnail_model
                       or os.getenv("OPP_THUMBNAIL_MODEL")
                       or THUMBNAIL_DEFAULT_MODEL, 120)
        self.thumbnail_model = model
        self.thumbnail_model_valid = bool(_MODEL_SLUG_RE.match(model))
        # Custo estimado/chamada p/ RESERVA antes de gastar: tabela
        # conhecida (preço oficial) ou env do operador. Modelo
        # desconhecido sem estimativa = nenhuma chamada paga (não
        # chutamos preço). Env abaixo do preço conhecido não reduz
        # a reserva (anti sub-reserva furando o teto).
        known = THUMBNAIL_KNOWN_COST_USD_PER_CALL.get(model)
        env_estimate = _money(os.getenv(
            "OPP_THUMBNAIL_ESTIMATED_COST_USD_PER_CALL"))
        if env_estimate is not None and env_estimate > 0:
            self.thumbnail_estimated_cost_usd_per_call: \
                Optional[float] = max(env_estimate, known or 0.0)
        else:
            self.thumbnail_estimated_cost_usd_per_call = known
        # Thumb principal: Pipa gera no Gemini/ChatGPT WEB
        # (assinatura ja paga por Derik) via contrato
        # thumb-request; API paga so com opt-in explicito.
        self.thumbnail_paid_api_enabled = os.getenv(
            "OPP_THUMBNAIL_PAID_API", "").strip().lower() in (
                "1", "true", "yes")
        self.thumbnail_max_attempts_per_variant = _clamp(
            thumbnail_max_attempts_per_variant
            if thumbnail_max_attempts_per_variant is not None
            else _env_int("OPP_THUMBNAIL_MAX_ATTEMPTS_PER_VARIANT", 2),
            1, 3, 2)
        self.thumbnail_timeout_seconds = _clamp(
            _env_int("OPP_THUMBNAIL_OPENROUTER_TIMEOUT_SECONDS", 300),
            10, 900, 300)
        # Retomada após erro HTTP anterior (ex.: 402 sem crédito na
        # execução real): por padrão NÃO faz nova chamada paga — a
        # reserva anterior já conta no teto e o fallback local é
        # preservado. Só volta a chamar com opt-in explícito do
        # operador (ex.: depois de adicionar crédito).
        # Cenas dinâmicas: busca licenciada em lote por batida e
        # vetagem Ollama em folha de contato, tetos próprios.
        self.dynamic_search_max_calls = _clamp(
            _env_int("OPP_DYNAMIC_SEARCH_MAX_CALLS", 40), 0, 80, 40)
        # Prova 29/12: teto 12 esgotou em rodadas (hook/way_2/way_4)
        # antes de cobrir os planos; 24 cobre rodadas de resgate
        # sem baixar piso. Cache hit tambem consome folha.
        self.dynamic_vision_max_calls = _clamp(
            dynamic_vision_max_calls
            if dynamic_vision_max_calls is not None
            else _env_int("OPP_DYNAMIC_VISION_MAX_CALLS", 24),
            0, 60, 24)
        # Vetagem visual Ollama folha de contato: LIGADA por padrao
        # (P0.20, auditoria 2026-12-16) dentro de teto pequeno e
        # timeout honesto; llava em CPU pode levar minutos/batida
        # (aviso emitido antes). Desligar so explicitamente:
        # OPP_DYNAMIC_VISION_VETTING=0.
        self.dynamic_vision_vetting_enabled = os.getenv(
            "OPP_DYNAMIC_VISION_VETTING", "").strip().lower() \
            not in ("0", "false", "no", "off")
        self.dynamic_vision_model = _clean(
            os.getenv("OPP_DYNAMIC_VISION_MODEL")
            or os.getenv("OLLAMA_MODEL_VISION", "llava"), 80) or "llava"
        # 420s: 180s estourou numa imagem so no teste real
        # 2026-12-17 (llava CPU); configuravel ate 900s.
        self.dynamic_vision_timeout = _clamp(
            _env_int("OPP_DYNAMIC_VISION_TIMEOUT_SECONDS", 420),
            10, 900, 420)
        self.thumbnail_retry_after_http_error = os.getenv(
            "OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR", "").strip() \
            .lower() in ("1", "true", "yes")

    def thumbnail_openrouter_blocker(self) -> Optional[str]:
        """Motivo p/ NÃO chamar OpenRouter, ou None se pode chamar.

        Só presença da chave é checada; o valor nunca é lido p/
        relatório/log (só o provider usa, no header)."""
        if self.thumbnail_max_cost_usd <= 0:
            return ("teto de thumbnail US$ 0 (desligado por "
                    "config); variantes locais")
        if not self.thumbnail_model_valid:
            return (f"modelo de thumbnail inválido "
                    f"({self.thumbnail_model!r}); variantes locais")
        if not self.thumbnail_estimated_cost_usd_per_call:
            return (f"sem custo estimado conhecido p/ o modelo "
                    f"{self.thumbnail_model} (defina "
                    "OPP_THUMBNAIL_ESTIMATED_COST_USD_PER_CALL); "
                    "nenhuma chamada paga sem reserva, variantes "
                    "locais")
        if self.thumbnail_estimated_cost_usd_per_call > \
                self.thumbnail_max_cost_usd:
            return ("custo estimado/chamada acima do teto do vídeo; "
                    "variantes locais")
        if not os.getenv("OPENROUTER_API_KEY", "").strip():
            return ("OPENROUTER_API_KEY ausente; variantes locais "
                    "(parcial honesto, sem gasto)")
        return None

    def thumbnail_provider_blocker(self, provider: str):
        return self.thumbnail_openrouter_blocker()

    def thumbnail_provider_estimate(self, provider: str):
        return self.thumbnail_estimated_cost_usd_per_call

    def thumbnail_max_calls_planned(self, variants_missing: int = 3,
                                    prior_committed_usd: float = 0.0
                                    ) -> int:
        estimate = self.thumbnail_estimated_cost_usd_per_call
        if not estimate or self.thumbnail_max_cost_usd <= 0:
            return 0
        remaining = self.thumbnail_max_cost_usd - max(
            0.0, prior_committed_usd)
        by_budget = int((remaining + 1e-9) // estimate)
        return max(0, min(
            variants_missing
            * self.thumbnail_max_attempts_per_variant, by_budget))

    def public_dict(self) -> Dict[str, Any]:
        return {"script_llm_max_calls": self.script_llm_max_calls,
                "script_model": self.script_model,
                "script_timeout_seconds": self.script_timeout,
                "time_budget_seconds": self.time_budget_seconds,
                "thumbnail_model": self.thumbnail_model,
                "thumbnail_max_cost_usd":
                    self.thumbnail_max_cost_usd,
                "thumbnail_hard_cap_usd": THUMBNAIL_HARD_CAP_USD,
                "thumbnail_estimated_cost_usd_per_call":
                    self.thumbnail_estimated_cost_usd_per_call,
                "thumbnail_max_attempts_per_variant":
                    self.thumbnail_max_attempts_per_variant,
                "openrouter_thumbnail_max_calls":
                    self.thumbnail_max_calls_planned(),
                "thumbnail_paid_api_enabled":
                    self.thumbnail_paid_api_enabled,
                "dynamic_search_max_calls":
                    self.dynamic_search_max_calls,
                "dynamic_vision_max_calls":
                    self.dynamic_vision_max_calls,
                "dynamic_vision_vetting_enabled":
                    self.dynamic_vision_vetting_enabled,
                "dynamic_vision_model": self.dynamic_vision_model,
                "dynamic_vision_timeout_seconds":
                    self.dynamic_vision_timeout,
                "editorial_format": MANUAL_FORMAT,
                "youtube_quota_units": 0,
                "upload_enabled": False}


# --------------------------------------------------------------------------
# Roteiro: template honesto + LLM local estruturado validado
# --------------------------------------------------------------------------

def _words(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def script_word_count(script: Any) -> int:
    if not isinstance(script, dict):
        return 0
    return sum(_words(str(item.get("narration") or ""))
               for item in script.get("scenes") or []
               if isinstance(item, dict))


def estimate_script_duration_seconds(script: Any) -> float:
    """Duração estimada pela calibração real da narração do piloto."""
    return script_word_count(script) / NARRATION_WORDS_PER_SECOND


def script_target_words() -> int:
    return int(round(SCRIPT_TARGET_DURATION_SECONDS
                     * NARRATION_WORDS_PER_SECOND))


def _section_sentences(section: str, label: str, angle: str,
                       affiliate_configured: bool) -> List[str]:
    """Frases originais do template. Sem resultado/número inventado:
    a 'prova' é o método de verificação e a conta de custos, não um
    antes/depois fabricado."""
    hook = [
        f"Everyone talks about {label}, but almost nobody shows the full bill.",
        "So in this video we slow down and count what it actually costs to start, to run, and to keep going when the first attempt does not work.",
        "No hype, no income promise, and no hidden sponsor pitch disguised as advice.",
        f"The angle here is simple: {angle}.",
        "By the end you will know which costs are fixed, which ones grow with usage, and which ones only appear after you are already committed.",
        "We will also separate tools you truly need on day one from tools that can wait until you have proof the idea deserves more spending.",
        "If you are a beginner, this order matters more than any single tool choice.",
        "Spending in the wrong order is how small experiments turn into expensive subscriptions you forget to cancel.",
        "Keep a notebook open, because the useful part is the checklist, not a secret trick.",
        "We will itemize the bill line by line, run one clearly hypothetical numeric example, and finish with a checklist you can reuse before any renewal.",
        "That structure matters because a single monthly price hides at least four different costs that behave in completely different ways.",
        "Some costs are predictable, some scale with every attempt, and some only show up as lost evenings fixing output that looked finished.",
        "If you track only the subscription, you are budgeting for the smallest and friendliest part of the experiment.",
        "And a quick disclosure before we start: this video was produced with AI assistance, and every claim here should be checked against your own numbers before you spend anything.",
    ]
    development = [
        "Step one is defining the job before buying the tool.",
        "Write down the exact task you want help with, how often it happens, and what a good result looks like in plain words.",
        "If you cannot describe the output, no subscription will fix that, and you will pay to generate confusion faster.",
        "Step two is the starter stack, and the honest version is shorter than most videos suggest.",
        "You need one main assistant, one place to store your files and notes, and one way to publish or deliver the result.",
        "Everything else is optional until the workflow survives a full week of real use.",
        "Notice what is not on that list: five overlapping subscriptions that all promise the same automation.",
        "Step three is pricing the real usage, not the advertised entry price.",
        "Many tools look cheap at the first tier and get expensive exactly when you start using them seriously.",
        "Check the limits that matter: credits, generations, seats, storage, and what happens when you hit the ceiling mid-month.",
        "A plan that blocks you at the busiest moment costs more than a slightly pricier plan that never interrupts the work.",
        "Also check renewal pricing, because introductory discounts quietly expire.",
        "Step four is time, which is the cost nobody puts in the thumbnail.",
        "Learning a workflow, fixing bad outputs, and redoing work that looked fine at first glance all consume hours.",
        "If your time has any value, a free tool that needs constant babysitting can be the most expensive option on the table.",
        "Track your hours for the first two weeks, even roughly, so the comparison stays honest.",
        "Step five is quality control.",
        "AI output still needs a human check for facts, tone, and anything you would be embarrassed to publish under your name.",
        "Budget that review time into the workflow instead of pretending the first draft is the final product.",
        "Step six is the exit cost.",
        "Before committing, ask how you would leave: can you export your data, keep your files, and cancel without losing the work you already paid to create?",
        "Tools that make leaving painful are charging you rent on your own business.",
        "Now let us put the categories side by side.",
        "Fixed costs are the subscriptions you pay whether you work or not.",
        "Variable costs grow with every generation, every minute of processing, and every extra seat.",
        "Hidden costs are the renewals, the add-ons, the storage upgrades, and the hours of rework.",
        "Most beginners only budget the first category, which is exactly why the total surprises them later.",
        "A safer rule is to cap the experiment before it starts.",
        "Decide the maximum you are willing to spend to learn whether this works for you, and decide the date when you will judge the result.",
        "Without that deadline, experiments drift, and drifting experiments keep billing you.",
        "Another rule: change one variable at a time.",
        "If you swap the tool, the prompt, and the audience in the same week, you learn nothing about what actually helped.",
        "Small, boring, measurable steps beat dramatic reinventions.",
        "Also be careful with advice from people who earn money when you sign up.",
        "That does not make every recommendation wrong, but it does mean you should ask what the person gains from your click.",
        "In this video, that disclosure matters too, and we will repeat it before any link is mentioned.",
        "Finally, keep the workflow documented as you go.",
        "A simple page with your steps, your costs, and your mistakes becomes the asset that survives any single tool.",
        "Tools change prices and features every few months; your documented process is what compounds.",
        "Let us itemize a realistic starter bill without pretending these are universal prices, because plans and regions change.",
        "Line one is the main AI assistant subscription, the tool you open every day to draft, summarize, code, or plan.",
        "Line two is usage-based charges: credits, generations, minutes, or operations that grow every time the workflow runs.",
        "Line three is production tooling, such as editing, voice, captions, storage, or a scheduler, and each one wants its own monthly fee.",
        "Line four is the boring infrastructure people forget: a domain, hosting, backups, and the storage where finished work actually lives.",
        "Line five is payment and platform friction, including transaction fees, taxes, and currency conversion if you pay in another currency.",
        "Line six is your time, priced honestly, including learning, prompting, reviewing, fixing, publishing, and answering comments.",
        "Line seven is the cost of mistakes: a wrong claim you must correct, a video you must re-render, or a month paid for a tool you never opened.",
        "Write those seven lines down before you buy anything, even if some of them start at zero, because zero is a decision you should make on purpose.",
        "Now a numeric example, and I will label it clearly: this is hypothetical arithmetic, not a result, not a testimonial, and not a promise.",
        "Imagine your fixed subscriptions add up to forty units of currency per month and usage adds another fifteen in a normal month.",
        "Imagine you publish four finished pieces that month and spend ten hours total producing and reviewing them.",
        "Your cash cost per finished piece is fifty-five divided by four, which is thirteen seventy-five, before counting your time at all.",
        "If you value your hour at even a modest rate, the time line can quietly become larger than every subscription combined.",
        "That is why a tool that saves money but doubles review time can make the real cost per result worse, not better.",
        "Run the same arithmetic with your own prices, your own hours, and your own output count; the method transfers even when the numbers do not.",
        "Notice what this example deliberately leaves out: revenue, because revenue is the variable nobody can honestly promise you in a video like this.",
        "Costs can be measured this week; income depends on audience, offer, timing, and work that has not happened yet.",
        "Anyone who merges those two columns into certain profit is selling certainty they do not own.",
        "Next, the common mistakes that inflate the bill fastest.",
        "Mistake one is buying the annual plan before the workflow has survived a single month of real use.",
        "The discount feels smart, but it converts a cheap experiment into a year-long commitment to an unproven process.",
        "Mistake two is stacking tools that overlap: three assistants, two editors, and four schedulers cannot all be the bottleneck.",
        "Mistake three is automating before the manual version works, which only produces the wrong output at higher speed.",
        "Mistake four is ignoring usage ceilings until a deadline, then paying rush upgrades under pressure.",
        "Mistake five is counting drafts as output, because unfinished work still consumed credits and hours while producing nothing anyone can use.",
        "Mistake six is copying another creator's stack without copying their audience, budget, or years of practice, which are the parts that made it work.",
        "Mistake seven is never cancelling, letting small renewals accumulate into a second rent payment for software you barely remember choosing.",
        "Each mistake has the same cure: a written cap, a review date, and one finished output before the next purchase.",
        "Here is the checklist in the order I would actually run it.",
        "First, name the job and the finished output in one sentence each.",
        "Second, list the seven cost lines and fill in real prices from the official pricing pages, not from a video description.",
        "Third, check the usage ceiling and the renewal price, because the second month is the honest price.",
        "Fourth, set a total experiment cap and a calendar date to judge it, and put both where you will see them.",
        "Fifth, run the workflow manually once, end to end, timing yourself, before automating any step.",
        "Sixth, count only finished outputs and divide the full cost, including hours, by that number.",
        "Seventh, cancel or downgrade anything that did not earn its place, and write down what you learned while it is still fresh.",
        "That checklist is deliberately unglamorous, and that is exactly why it protects beginners better than a new tool announcement.",
        "Let us talk about the free tiers for a moment, because free is a price too.",
        "A free plan usually trades money for limits, watermarks, slower processing, or your data being used to improve someone else's product.",
        "That trade can be perfectly fine for a first test, as long as you know you are making it.",
        "The mistake is building your whole workflow on a free tier and then discovering the ceiling on the day a deadline matters.",
        "Test the ceiling early, while switching is still cheap.",
        "Next, count the integrations you actually use.",
        "Every connection between tools is a small promise that can break when one side updates its interface.",
        "Fewer moving parts means fewer surprise repairs on a Sunday night.",
        "If a step can be done with a file you control, that boring option is often the reliable one.",
        "Now think about where your audience actually is.",
        "A workflow that produces content nobody asked for is just an expensive hobby with good branding.",
        "Read the comments and questions in your niche and let real demand choose your topics, instead of copying whatever format is loudest this week.",
        "That is also how you avoid building the same video everyone else already published.",
        "Originality is not only an ethics rule here; it is the only durable advantage a small channel has.",
        "Another cost that hides in plain sight is decision fatigue.",
        "Every new tool brings settings, templates, and opinions about how you should work.",
        "Limiting your stack protects your attention for the part viewers actually notice: clear thinking and honest delivery.",
        "Set a review rhythm as well.",
        "Once a month, look at every subscription and ask a blunt question: did this earn its place in finished work?",
        "Cancel first and resubscribe later if you truly miss it; that order saves real money over a year.",
        "Keep receipts and renewal dates in one place so nothing renews by surprise.",
        "And when a tool raises its price, treat that as a prompt to re-run the comparison, not as a bill you must silently accept.",
        "Prices move in both directions, and loyalty discounts rarely beat a fresh comparison.",
        "Finally, remember that the cheapest workflow is the one you finish.",
        "An unfinished project with perfect tools costs everything and returns nothing.",
        "A finished, imperfect piece of work teaches you what to improve next, and that lesson is the real return on the experiment.",
    ]
    proof = [
        "So how do you prove to yourself whether this is working?",
        "Use three numbers you can verify without trusting anyone, including me.",
        "First, total monthly cost, including renewals and usage charges, not just the headline price.",
        "Second, hours spent, including review and rework, because time is part of the bill.",
        "Third, finished outputs that you actually used, not drafts sitting in a folder.",
        "Divide the real cost by the real outputs and you get a cost per result you can compare month to month.",
        "If that number improves while quality holds, the workflow is earning its place.",
        "If it gets worse, the honest move is to cut a tool, not to buy another one hoping it fixes the math.",
        "Watch for vanity metrics while you do this.",
        "Views, likes, and generated drafts feel like progress, but they do not pay the subscription bill.",
        "Only finished work that someone values counts as evidence.",
        "And be skeptical of screenshots in other videos, including dramatic before-and-after claims without dates or context.",
        "A screenshot is not an audit, and a good month is not a business model.",
        "Your own tracked numbers, even imperfect ones, are worth more than someone else's highlight reel.",
        "That is the real cost picture: money, time, attention, and the discipline to stop when the numbers say stop.",
        "One more check before you scale anything: repeat the measurement in a normal week, not your best week.",
        "Best weeks flatter every workflow, and decisions made on flattery are the ones that bill you later.",
        "If the numbers still hold on an ordinary, tired Tuesday, you have something real.",
        "Share the method, not just the result, when you talk about it.",
        "People trust a process they can inspect far more than a claim they have to take on faith.",
        "That trust is slow to build and very hard to buy back once spent.",
        "Let us make the verification concrete enough that you could audit your own month in fifteen minutes.",
        "Open your bank or card statement and highlight every charge connected to the workflow, including the small ones you meant to cancel.",
        "Open your calendar or time tracker and add the production hours, including the evening spent fixing captions or re-rendering.",
        "Open the folder where finished work lives and count only pieces that were actually published, delivered, or used.",
        "Those three sources, statement, calendar, and output folder, are harder to fool than memory, and memory is where budgets go to be flattered.",
        "If a tool does not appear in any finished piece, it is not part of the workflow yet; it is a subscription looking for a justification.",
        "Compare two months only when the output type is similar, because a month of experiments and a month of production are different activities.",
        "And keep the raw notes, not just the conclusion, so future you can see which assumption changed when prices or tools change.",
        "This is also where a part two becomes honest instead of decorative.",
        "A useful follow-up is not a victory lap; it is the same measurement repeated after more time, including what got cancelled and what broke.",
        "If the numbers improve, show the method that improved them; if they get worse, say so plainly and show what you cut.",
        "Viewers can smell a follow-up that only reports the good month, and that smell costs more trust than a disappointing number ever will.",
        "So the commitment here is simple: measure again, publish the comparison, and let the checklist, not the hype, decide the next purchase.",
        "That is the difference between content about costs and content that merely uses costs as a hook.",
    ]
    if affiliate_configured:
        cta = [
            "If you want the exact tool mentioned in the description, the link is below, and here is the disclosure again: it is an affiliate link, which means the channel may earn a commission at no extra cost to you.",
            "Use it only if the tool fits the checklist from this video, not because a video told you to hurry.",
            "Compare the current price and limits yourself before deciding, because plans change.",
            "Before you click anything, run the seven-line checklist with your own numbers and your own renewal dates.",
            "If the tool still earns its place after that arithmetic, the link will still be there; urgency is a sales tactic, not a budgeting method.",
            "And in the next video we repeat this measurement with real tracked numbers, including what gets cancelled, so bring your cost-per-result to the comments.",
            "And tell me in the comments which cost surprised you most: the subscription, the usage charges, or the hours.",
            "Your answer decides what the next cost breakdown covers.",
            "If this slower, honest format helps you, subscribe so the next breakdown finds you before your next renewal date does.",
        ]
    else:
        cta = [
            "There is no product link in this description, on purpose: the recommendation is the checklist, not a checkout page.",
            "Run the numbers for your own situation first, and only then decide whether any tool deserves your money.",
            "Before buying anything, run the seven-line checklist with your own numbers and your own renewal dates.",
            "If a tool still earns its place after that arithmetic, buy it then; urgency is a sales tactic, not a budgeting method.",
            "And in the next video we repeat this measurement with real tracked numbers, including what gets cancelled, so bring your cost-per-result to the comments.",
            "Tell me in the comments which cost surprised you most: the subscription, the usage charges, or the hours.",
            "Your answer decides what the next cost breakdown covers, and the next video goes deeper on the step beginners usually skip.",
            "If this slower, honest format helps you, subscribe so the next breakdown finds you before your next renewal date does.",
            "Bring your own numbers to the comments and we will compare methods, not hype.",
        ]
    return {"hook": hook, "development": development, "proof": proof,
            "cta_affiliate": cta}[section]


def build_template_script(*, title: str, brief: Dict[str, Any],
                          scenes: Sequence[Dict[str, Any]],
                          affiliate_configured: bool,
                          language_code: str = "en-US"
                          ) -> Dict[str, Any]:
    """Roteiro determinístico por cena (template honesto).

    Só inglês: outro idioma sem LLM é recusado pelo chamador em vez de
    narrar inglês num canal de outro idioma fingindo que está certo."""
    label = THEME_LABELS.get(brief.get("theme") or "general",
                             "AI business")
    angle = _clean(brief.get("angle"), 200) or \
        f"an honest, cost-first look at {label}"
    pools = {section: list(_section_sentences(
        section, label, angle, affiliate_configured))
        for section in SECTIONS}
    planned_total = sum(float(scene.get("duration_seconds") or 60)
                        for scene in scenes) or 1.0
    scale = SCRIPT_TARGET_DURATION_SECONDS / planned_total
    scene_scripts = []
    for scene in scenes:
        section = scene.get("section") or "development"
        if section not in pools:
            section = "development"
        target = max(35, int(round(
            float(scene.get("duration_seconds") or 60) * scale
            * NARRATION_WORDS_PER_SECOND)))
        picked: List[str] = []
        while pools[section] and _words(" ".join(picked)) < target:
            picked.append(pools[section].pop(0))
        if not picked:  # pool esgotado: fecha a seção sem inventar fato
            picked = ["Let us recap the point of this section before "
                      "moving on, and keep checking every cost against "
                      "your own tracked numbers."]
        scene_scripts.append({
            "index": scene.get("index"), "section": section,
            "narration": " ".join(picked)})
    return {"source": "template_honest", "language": language_code,
            "title": title, "scenes": scene_scripts,
            "disclosure": "AI-assisted production; no income promise; "
                          "costs must be verified by the viewer."}


def script_schema() -> Dict[str, Any]:
    return {"type": "object", "properties": {"scenes": {
        "type": "array", "items": {"type": "object", "properties": {
            "index": {"type": "integer"},
            "section": {"type": "string"},
            "narration": {"type": "string"}},
            "required": ["index", "section", "narration"]}}},
        "required": ["scenes"]}


def validate_script(script: Any, scenes: Sequence[Dict[str, Any]], *,
                    affiliate_configured: bool) -> List[str]:
    """Motivos de rejeição do roteiro (LLM ou template)."""
    reasons: List[str] = []
    if not isinstance(script, dict):
        return ["roteiro não é objeto"]
    items = script.get("scenes")
    if not isinstance(items, list) or len(items) != len(scenes):
        return [f"roteiro precisa de {len(scenes)} cenas narradas"]
    total_words = 0
    full = []
    for expected, item in zip(scenes, items):
        if not isinstance(item, dict):
            reasons.append("cena do roteiro inválida")
            continue
        narration = str(item.get("narration") or "").strip()
        if item.get("index") != expected.get("index"):
            reasons.append(
                f"cena {expected.get('index')}: índice divergente "
                f"({item.get('index')!r}); narração não casa com a cena")
        if item.get("section") != expected.get("section"):
            reasons.append(
                f"cena {expected.get('index')}: seção divergente")
        if _words(narration) < 25:
            reasons.append(
                f"cena {expected.get('index')}: narração curta demais")
        if "http://" in narration or "https://" in narration \
                or "<" in narration or re.search(
                    r"(?i)\b(www\.|[a-z0-9-]+\.(com|net|org|io|co|"
                    r"shop|link|ly)/)", narration):
            reasons.append(
                f"cena {expected.get('index')}: link/HTML na narração")
        total_words += _words(narration)
        full.append(narration)
    text = " ".join(full)
    # Promessa garantida: reusa o detector dos títulos; negação
    # explícita ("no income promise") não é promessa.
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        # Disclaimer só isenta sem valor/verbo de ganho na frase:
        # "No, you are guaranteed $5000" e "not only guaranteed..."
        # são promessa disfarçada, não negação.
        disclaimer = re.search(
            r"(?i)\b(no|not|never|nothing|without)\b[^.]{0,30}"
            r"\b(guarantee[ds]?|promise[ds]?)\b", sentence) and not \
            re.search(r"(?i)not only|\$|\b(earn|make|get)\b[^.]{0,30}"
                      r"(money|income|rich|\d)", sentence)
        if _guarantee_reason(sentence) and not disclaimer:
            reasons.append("promessa garantida de renda/resultado")
            break
    if not re.search(r"(?i)\bAI\b|artificial intelligence", text):
        reasons.append("sem declaração de uso de IA")
    if not re.search(r"(?i)cost|price|subscription|bill", text):
        reasons.append("sem transparência de custo")
    if affiliate_configured and not re.search(
            r"(?i)affiliate|commission", text):
        reasons.append("afiliado configurado sem disclosure no roteiro")
    if not affiliate_configured and re.search(
            r"(?i)link (is )?below|link in the description", text):
        reasons.append("roteiro promete link sem produto configurado")
    estimated = total_words / NARRATION_WORDS_PER_SECOND
    if estimated < SCRIPT_MIN_ESTIMATED_SECONDS:
        reasons.append(
            f"roteiro curto demais: {total_words} palavras ≈ "
            f"{estimated:.0f}s estimados a "
            f"{NARRATION_WORDS_PER_SECOND} palavras/s, abaixo do "
            f"mínimo de {SCRIPT_MIN_ESTIMATED_SECONDS:.0f}s "
            f"(QC STANDARD_10MIN exige "
            f"{QC_MIN_DURATION_SECONDS:.0f}s); alvo "
            f"~{script_target_words()} palavras/"
            f"{SCRIPT_TARGET_DURATION_SECONDS:.0f}s")
    if estimated > SCRIPT_TARGET_DURATION_SECONDS * 1.5:
        reasons.append(
            f"roteiro longo demais ({total_words} palavras ≈ "
            f"{estimated:.0f}s estimados)")
    return reasons


class ScriptLLMError(RuntimeError):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


class OllamaScriptProvider:
    """Roteiro via Ollama local estruturado (mesmo padrão do título:
    health-check antes do teto, schema->json->text só em HTTP 400,
    cada tentativa conta no teto do chamador)."""

    def __init__(self, config: ProductionConfig, http_post=None,
                 http_get=None):
        self.config = config
        self._http_post = http_post
        self._http_get = http_get
        self._health: Optional[Tuple[bool, str]] = None
        self.output_mode = config.script_structured_output

    def health(self) -> Tuple[bool, str]:
        if self._health is not None:
            return self._health
        try:
            if self._http_get:
                status, data = self._http_get(
                    f"{self.config.ollama_base_url}/api/tags", 10)
            else:
                import requests
                resp = requests.get(
                    f"{self.config.ollama_base_url}/api/tags", timeout=10)
                status = resp.status_code
                data = resp.json() if status == 200 else {}
            if status != 200:
                self._health = (False, "ollama http != 200")
                return self._health
            names = [str(m.get("name") or "") for m in
                     (data or {}).get("models") or []
                     if isinstance(m, dict)]
            wanted = self.config.script_model
            ok = any(n == wanted or (
                n.split(":")[0] == wanted.split(":")[0]
                and n.split(":")[-1] == wanted.split(":")[-1])
                for n in names) if names else False
            self._health = (ok, "ollama ok" if ok else
                            f"modelo de roteiro {wanted} ausente no "
                            f"Ollama (ollama pull {wanted})")
        except Exception as exc:
            self._health = (False, "ollama indisponível "
                                   f"({type(exc).__name__})")
        return self._health

    def __call__(self, context: Dict[str, Any]) -> Dict[str, Any]:
        scenes = context["scenes"]
        scene_lines = "\n".join(
            f"- scene {s.get('index')} section={s.get('section')} "
            f"seconds={s.get('duration_seconds')} "
            f"visual={_clean(s.get('visual_description'), 120)}"
            for s in scenes)
        product = _clean(context.get("affiliate_product"), 40) \
            or "the configured tool"
        affiliate_rule = (
            f"An affiliate product is configured ({product}): "
            "demonstrate it honestly inside way_4 as ONE natural "
            "way (problem, before, after, how it works, who it is "
            "worth it for, who should skip it, cost compared with "
            "manual hours, the obvious objection), and close with "
            "a clear CTA: link in the description and pinned "
            "comment"
            + (", QR code on screen" if context.get("qr_available")
               else " (no QR code exists: never mention one)")
            + ", affiliate/commission "
            "disclosure at no extra cost. Persuade with the "
            "demonstrated trade-off, never with hype or income "
            "promises."
            if context.get("affiliate_configured") else
            "No affiliate product is configured: never mention a link "
            "below or in the description; CTA invites comments.")
        prompt = (
            "Write an original YouTube narration script. Reply with "
            "JSON only: {\"scenes\":[{\"index\":1,\"section\":\"hook\","
            "\"narration\":\"...\"}]} with exactly "
            f"{len(scenes)} scenes in the given order/sections.\n"
            f"Language: {context.get('language_code')}. Narration "
            f"runs at {NARRATION_WORDS_PER_SECOND} words per second; "
            f"write about {script_target_words()} words total "
            f"(~{SCRIPT_TARGET_DURATION_SECONDS:.0f} seconds), "
            "scaling each scene proportionally to its seconds. "
            "MANUAL format: hook, then way_1..way_7 numbered ways "
            "to solve the problem, each with steps, a concrete "
            "example, the cost side and the mistake to avoid; then "
            "an applicable checklist and the CTA. Content must add "
            "practical value to the viewer's life, transforming the "
            "viral topic into a manual, never copying it. Hook "
            "promises concrete value by the end (steps, formula, "
            "checklist). Each way ends with an action to do today "
            "and a retention loop opening the next way (way seven "
            "opens the checklist). Final scene: actionable recap, "
            "a comment question, and the next video topic on this "
            "channel (never invent a video URL).\n"
            "Rules: honest cost transparency; declare AI assistance; "
            "never promise guaranteed income/results; never invent "
            "numbers, results, testimonials or before/after proof; "
            "no links, HTML or markdown; do not copy any reference "
            f"video. {affiliate_rule}\n"
            f"Title: {_clean(context.get('title'), 120)}\n"
            f"Angle: {_clean(context.get('angle'), 240)}\n"
            f"Audience demand/intent: {_clean(context.get('intent'), 60)}\n"
            f"Scenes:\n{scene_lines}")
        payload: Dict[str, Any] = {
            "model": self.config.script_model, "prompt": prompt,
            "stream": False, "keep_alive": "10m",
            "options": {"temperature": 0.6, "num_predict": 4200}}
        if self.output_mode == "schema":
            payload["format"] = script_schema()
        elif self.output_mode == "json":
            payload["format"] = "json"
        if self._http_post:
            status, data = self._http_post(
                f"{self.config.ollama_base_url}/api/generate", payload,
                {}, self.config.script_timeout)
        else:
            import requests
            try:
                resp = requests.post(
                    f"{self.config.ollama_base_url}/api/generate",
                    json=payload, timeout=self.config.script_timeout)
            except requests.Timeout:
                raise ScriptLLMError(
                    "timeout", "timeout do LLM local de roteiro após "
                    f"{self.config.script_timeout}s") from None
            except requests.ConnectionError:
                raise ScriptLLMError(
                    "connection",
                    "Ollama inacessível (connection error)") from None
            status = resp.status_code
            try:
                data = resp.json()
            except ValueError:
                data = {}
        if status != 200:
            if status == 400 and self.output_mode in ("schema", "json"):
                raise ScriptLLMError(
                    "schema_refused",
                    f"Ollama recusou format={self.output_mode} (HTTP 400)")
            if status == 404:
                raise ScriptLLMError(
                    "model_missing",
                    f"modelo de roteiro {self.config.script_model} "
                    "ausente no Ollama (HTTP 404)")
            raise ScriptLLMError("http", f"Ollama HTTP {status}")
        text = data.get("response") if isinstance(data, dict) else None
        if isinstance(text, dict):
            parsed = text
        else:
            try:
                parsed = json.loads(str(text or ""))
            except ValueError:
                raise ScriptLLMError(
                    "invalid_json",
                    "LLM local de roteiro devolveu JSON inválido") \
                    from None
        if not isinstance(parsed, dict):
            raise ScriptLLMError("invalid_json",
                                 "roteiro LLM não é objeto JSON")
        parsed.setdefault("source", "llm_local")
        return parsed


# --------------------------------------------------------------------------
# Serviço de produção piloto
# --------------------------------------------------------------------------

def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _timestamp(seconds: float) -> str:
    # Capítulos do YouTube em MM:SS com zero à esquerda (00:00,
    # não 0:00); minutos acima de 59 seguem contando (75:00).
    total = int(round(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


# --------------------------------------------------------------------------
# Thumbnail OpenRouter: teto, prompt remodelado, provider, legibilidade
# --------------------------------------------------------------------------

class ThumbnailBudget:
    """Ledger do teto US$/vídeo: reserva ANTES de cada tentativa.

    - reserva = custo estimado/chamada; só reserva se
      comprometido + reserva <= teto (retries contam igual);
    - tentativa que falha/ilegível NÃO devolve a reserva (cobrança
      desconhecida é tratada como gasta — teto infurável);
    - se a API devolve ``usage.cost``, o comprometido é ajustado p/
      o custo real daquela tentativa e o real fica registrado;
    - ``prior_committed_usd`` (manifest de execução anterior do
      mesmo vídeo) entra no comprometido: reexecutar não regasta
      acima do teto nem duplica variantes já geradas (cache).
    """

    def __init__(self, cap_usd: float, estimate_usd: float,
                 prior_committed_usd: float = 0.0):
        self.cap_usd = round(float(cap_usd), 6)
        self.estimate_usd = round(float(estimate_usd), 6)
        self.prior_committed_usd = round(
            max(0.0, float(prior_committed_usd)), 6)
        self.committed_usd = self.prior_committed_usd
        self.actual_usd_total = 0.0
        self.actual_known_attempts = 0
        self.calls_made = 0
        self.attempts: List[Dict[str, Any]] = []

    def reserve(self, variant: str, attempt: int,
                estimate_usd: Optional[float] = None,
                provider: str = "openrouter") -> Optional[Dict]:
        estimate = round(float(
            self.estimate_usd if estimate_usd is None
            else estimate_usd), 6)
        if estimate <= 0 or self.committed_usd + estimate > \
                self.cap_usd + 1e-9:
            return None
        self.committed_usd = round(
            self.committed_usd + estimate, 6)
        self.calls_made += 1
        record = {"variant": variant, "attempt": attempt,
                  "provider": provider,
                  "reserved_usd": estimate,
                  "actual_cost_usd": None,
                  "cost_source": "reserved_estimate",
                  "outcome": "reserved"}
        self.attempts.append(record)
        return record

    def settle(self, record: Dict[str, Any], outcome: str,
               actual_cost_usd: Optional[float] = None) -> None:
        record["outcome"] = outcome
        actual = _money(actual_cost_usd)
        if actual is None:
            return  # reserva segue comprometida (cobrança incerta)
        self.committed_usd = round(
            self.committed_usd - record["reserved_usd"] + actual, 6)
        self.actual_usd_total = round(
            self.actual_usd_total + actual, 6)
        self.actual_known_attempts += 1
        record["actual_cost_usd"] = actual
        record["cost_source"] = "api_usage_cost"

    @property
    def cap_reached(self) -> bool:
        return self.committed_usd + self.estimate_usd > \
            self.cap_usd + 1e-9

    def summary(self) -> Dict[str, Any]:
        return {
            "cap_usd": self.cap_usd,
            "hard_cap_usd": THUMBNAIL_HARD_CAP_USD,
            "estimated_cost_usd_per_call": self.estimate_usd,
            "prior_committed_usd": self.prior_committed_usd,
            "cost_committed_usd": round(self.committed_usd, 6),
            "cost_actual_usd": (round(self.actual_usd_total, 6)
                                if self.actual_known_attempts
                                else None),
            "actual_cost_known_attempts":
                self.actual_known_attempts,
            "actual_cost_unknown_attempts":
                self.calls_made - self.actual_known_attempts,
            "calls_made": self.calls_made,
            "cap_reached": self.cap_reached,
            "cap_exceeded_by_provider":
                self.committed_usd > self.cap_usd + 1e-9,
            "attempts": self.attempts,
        }


def thumbnail_exact_text(brief: Dict[str, Any]) -> str:
    """Texto exato curto da thumbnail (<=4 palavras, sem promessa/link)."""
    text = _clean(brief.get("thumbnail_text"), 40).upper()
    if not text or _guarantee_reason(text) \
            or "http" in text.lower() or "www." in text.lower():
        return "REAL COST"
    words = re.findall(r"[A-Z0-9$%?!']+", text)[:4]
    return " ".join(words)[:32] or "REAL COST"


_THUMBNAIL_PUNCHY = {
    "en": ("STOP WASTING $$$", "REAL COST?", "7 WAYS", "WATCH THIS"),
    "pt": ("PARE DE DESPERDIÇAR $$$", "CUSTO REAL?", "7 MANEIRAS",
           "VEJA ISSO"),
    "es": ("¡DEJA DE DESPERDICIAR $$$", "¿COSTO REAL?", "7 MANERAS",
           "MIRA ESTO"),
    "de": ("STOPP VERSCHWENDEN $$$", "ECHTE KOSTEN?", "7 WEGE",
           "SCHAU DIR DAS AN"),
    "fr": ("ARRÊTE DE GASPILLER $$$", "COÛT RÉEL ?", "7 FAÇONS",
           "REGARDE ÇA"),
}
_THUMBNAIL_COST_WORDS = {
    "COST", "MONEY", "PAY", "PAYING", "CUSTO", "DINHEIRO", "PAGAR",
    "COSTO", "DINERO", "KOSTEN", "GELD", "ZAHLEN", "COÛT",
    "ARGENT", "PAYER"}


def thumbnail_variant_texts(text: str, title: str = "",
                            language_code: str = "en") -> Dict[str, str]:
    """Texto de curiosidade curtíssimo por variante (<=3 palavras).

    Derik (2026-12-16): "MAKING MONEY REAL COST" ficou genérico.
    A interrompe, B questiona, C promete estrutura — no idioma do
    perfil (canais DE/ES/FR não recebem texto em inglês), sem
    promessa de renda/resultado e sem variantes duplicadas.
    """
    lang = str(language_code or "en")[:2].lower()
    stop, cost_q, seven_ways, watch = _THUMBNAIL_PUNCHY.get(
        lang, _THUMBNAIL_PUNCHY["en"])
    upper = (text or "").upper()
    words_all = re.findall(r"[^\W\d_]+", upper, flags=re.UNICODE)
    if _THUMBNAIL_COST_WORDS.intersection(words_all):
        return {"A": stop, "B": cost_q, "C": seven_ways}
    words = re.findall(r"[^\s]+", upper)[:3]
    base = " ".join(words) or cost_q.rstrip("?")
    seven = str(title or "").strip().startswith("7")
    return {"A": base, "B": base.rstrip("!?") + "?",
            "C": seven_ways if seven else watch}


_THUMBNAIL_COMPOSITIONS = {
    "A": ("original fictional presenter character on the right third, "
          "face fully uncovered, shocked expression looking at "
          "camera, one credit card in hand, clean uncluttered "
          "background, NO prices, NO amounts, NO banknotes, "
          "NO decorative panels; exact text huge stacked on the "
          "left, first line red, last line green"),
    "B": ("original fictional presenter character on the right third, "
          "face fully uncovered, frustrated expression holding a "
          "credit card and a long paper receipt, clean background, "
          "NO prices or amounts anywhere; "
          "exact text large on the left"),
    "C": ("right third: a tall stack of paper receipts beside a laptop "
          "and a giant number-7 badge, dramatic spotlight; "
          "exact text large across the top"),
}
_THUMBNAIL_ACCENTS = {"A": "bright yellow", "B": "electric cyan",
                      "C": "hot pink"}


def build_thumbnail_prompts(*, title: str, brief: Dict[str, Any],
                            text: str, language_code: str = "en",
                            strategy: Optional[Dict[str, Any]] = None
                            ) -> Dict[str, str]:
    """Prompts A/B/C remodelados da estratégia VCI, anti-cópia.

    Nenhuma imagem de referência é anexada (sem input_references):
    só a estratégia abstrata (contraste/foco/paleta) inspira. Texto
    exato único, sem rosto/logo/texto de terceiro."""
    strategy = strategy or {}
    summary = _clean(strategy.get("strategy_summary"), 240)
    summary = re.sub(r"https?://\S+", "", summary).strip()
    colors = [c for c in (strategy.get("dominant_colors") or [])
              if re.match(r"^#[0-9a-fA-F]{6}$", str(c))][:4]
    label = THEME_LABELS.get(brief.get("theme") or "general",
                             "AI business")
    prompts = {}
    variant_texts = thumbnail_variant_texts(
        text, title, language_code)
    for letter in "ABC":
        prompts[letter] = (
            "Create a completely ORIGINAL 16:9 YouTube thumbnail "
            f"(1280x720) for a new video titled \"{_clean(title, 120)}\""
            f" about {_clean(label, 60)}. "
            + (f"Abstract creative strategy to remodel (contrast, "
               f"single focal point, curiosity only): {summary}. "
               if summary else
               "High contrast, single focal point, curiosity. ")
            + (f"Palette inspiration: {', '.join(colors)} with "
               f"{_THUMBNAIL_ACCENTS[letter]} accent. "
               if colors else
               f"Dark uncluttered background with "
               f"{_THUMBNAIL_ACCENTS[letter]} accent. ")
            + f"Composition: {_THUMBNAIL_COMPOSITIONS[letter]}. "
            "Photorealistic close-up of a fictional person with "
            "strong shocked/frustrated emotion looking at the "
            "camera, cinematic rim light, "
            "bold saturated colors, safe "
            "margins on all edges, nothing cropped at the border. "
            f"The ONLY text in the image is exactly "
            f"\"{variant_texts[letter]}\", "
            "spelled exactly like that, shown once, very large bold "
            "condensed sans-serif, white fill with thick black "
            "outline, perfectly legible even at 168x94 pixels. "
            "Do NOT copy or recreate any existing thumbnail: no "
            "reference image is attached, do not depict any real "
            "person or creator, no face likeness, no logos, no brand "
            "marks, no watermark, no other words, letters or numbers "
            "anywhere, no blurry or misspelled text, no clutter, no "
            "distorted hands or faces, no icon, no cartoon, no "
            "line art, no flat illustration, no vector art.")
    return prompts


class ThumbnailProviderError(RuntimeError):
    def __init__(self, kind: str, detail: str, *,
                 retryable: bool = False,
                 cost_usd: Optional[float] = None):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.retryable = retryable
        self.cost_usd = cost_usd


def _openrouter_url_allowed(url: str) -> bool:
    """polling/urls assinadas: só https em host openrouter.ai."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return False
    return (parsed.scheme == "https"
            and (host == "openrouter.ai"
                 or host.endswith(".openrouter.ai"))
            and not parsed.username and not parsed.password
            and port in (None, 443))


class OpenRouterThumbnailProvider:
    """Images API dedicada (doc oficial OpenRouter, 2026-12-14).

    POST /api/v1/images {model, prompt, aspect_ratio 16:9,
    resolution 1K, n 1, output_format jpeg, response_format
    b64_json}; resposta síncrona com data[].b64_json ou job
    assíncrono (status pending/in_progress + polling_url) que é
    consultado até completed/failed; ``usage.cost`` é o custo real.
    Sem input_references: nenhuma referência é enviada."""

    def __init__(self, config: ProductionConfig, *,
                 http_post: Optional[Callable] = None,
                 http_get: Optional[Callable] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic,
                 poll_interval_seconds: float = 3.0):
        self.config = config
        self._http_post = http_post
        self._http_get = http_get
        self._sleep = sleep
        self._monotonic = monotonic
        self.poll_interval_seconds = poll_interval_seconds

    def _headers(self) -> Dict[str, str]:
        key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not key:
            raise ThumbnailProviderError(
                "no_key", "OPENROUTER_API_KEY ausente")
        return {"Authorization": f"Bearer {key}",
                "Content-Type": "application/json"}

    def _post(self, url: str, payload: Dict[str, Any]):
        if self._http_post:
            return self._http_post(url, payload, self._headers(),
                                   self.config.thumbnail_timeout_seconds)
        import requests
        try:
            resp = requests.post(
                url, json=payload, headers=self._headers(),
                timeout=self.config.thumbnail_timeout_seconds,
                allow_redirects=False)
        except requests.Timeout:
            raise ThumbnailProviderError(
                "timeout", "timeout OpenRouter (cobrança incerta)",
                retryable=True) from None
        except requests.RequestException as exc:
            raise ThumbnailProviderError(
                "network",
                f"rede OpenRouter ({type(exc).__name__})",
                retryable=True) from None
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data if isinstance(data, dict) else {}

    def _get_json(self, url: str):
        if self._http_get:
            return self._http_get(url, self._headers(),
                                  self.config.thumbnail_timeout_seconds)
        import requests
        try:
            resp = requests.get(
                url, headers=self._headers(),
                timeout=self.config.thumbnail_timeout_seconds,
                allow_redirects=False)
        except requests.RequestException as exc:
            raise ThumbnailProviderError(
                "network",
                f"poll OpenRouter ({type(exc).__name__})",
                retryable=True) from None
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data if isinstance(data, dict) else {}

    def _download(self, url: str) -> bytes:
        if not _openrouter_url_allowed(url):
            raise ThumbnailProviderError(
                "bad_url", "URL de imagem fora de openrouter.ai; "
                           "download recusado")
        if self._http_get:
            status, data = self._http_get(
                url, {}, self.config.thumbnail_timeout_seconds)
            raw = data.get("_bytes") if isinstance(data, dict) else None
            if status != 200 or not isinstance(raw, (bytes, bytearray)):
                raise ThumbnailProviderError(
                    "download", f"download da imagem HTTP {status}",
                    retryable=status >= 500)
            raw = bytes(raw)
        else:
            import requests
            try:
                resp = requests.get(
                    url, timeout=self.config.thumbnail_timeout_seconds,
                    allow_redirects=False, stream=True)
            except requests.RequestException as exc:
                raise ThumbnailProviderError(
                    "network",
                    f"download da imagem ({type(exc).__name__})",
                    retryable=True) from None
            if resp.status_code != 200:
                raise ThumbnailProviderError(
                    "download",
                    f"download da imagem HTTP {resp.status_code}",
                    retryable=resp.status_code >= 500)
            chunks, total = [], 0
            for chunk in resp.iter_content(256 * 1024):
                total += len(chunk)
                if total > THUMBNAIL_MAX_IMAGE_BYTES:
                    raise ThumbnailProviderError(
                        "too_large", "imagem acima do teto de bytes")
                chunks.append(chunk)
            raw = b"".join(chunks)
        if not raw or len(raw) > THUMBNAIL_MAX_IMAGE_BYTES:
            raise ThumbnailProviderError(
                "too_large", "imagem vazia ou acima do teto de bytes")
        return raw

    @staticmethod
    def _usage_cost(data: Dict[str, Any]) -> Optional[float]:
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return None
        costs = [_money(usage.get("cost"))]
        details = usage.get("cost_details")
        if isinstance(details, dict):
            # BYOK: usage.cost pode vir 0 e a cobrança real estar
            # no upstream; contar o maior p/ não liberar reserva.
            costs.append(_money(
                details.get("upstream_inference_cost")))
        known = [c for c in costs if c is not None]
        return max(known) if known else None

    def _extract_image(self, data: Dict[str, Any]) -> Optional[bytes]:
        items = data.get("data") if isinstance(data, dict) else None
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                encoded = item.get("b64_json")
                if isinstance(encoded, str) and encoded:
                    if encoded.startswith("data:") and "," in encoded:
                        encoded = encoded.split(",", 1)[1]
                    if len(encoded) > THUMBNAIL_MAX_IMAGE_BYTES * 2:
                        raise ThumbnailProviderError(
                            "too_large",
                            "imagem base64 acima do teto de bytes")
                    try:
                        raw = base64.b64decode(encoded, validate=True)
                    except (ValueError, TypeError):
                        raise ThumbnailProviderError(
                            "bad_image",
                            "base64 da imagem inválido") from None
                    if len(raw) > THUMBNAIL_MAX_IMAGE_BYTES:
                        raise ThumbnailProviderError(
                            "too_large",
                            "imagem acima do teto de bytes")
                    return raw
                url = item.get("url")
                if isinstance(url, str) and url:
                    return self._download(url)
        urls = data.get("urls") if isinstance(data, dict) else None
        if isinstance(urls, list) and urls:
            return self._download(str(urls[0]))
        return None

    def __call__(self, prompt: str, variant: str) -> Dict[str, Any]:
        payload = {
            "model": self.config.thumbnail_model,
            "prompt": prompt,
            "aspect_ratio": "16:9",
            "resolution": "1K",
            "n": 1,
            "output_format": "jpeg",
            "response_format": "b64_json",
        }
        status, data = self._post(THUMBNAIL_OPENROUTER_ENDPOINT,
                                  payload)
        if status not in (200, 201, 202):
            if status == 402:
                raise ThumbnailProviderError(
                    "no_credit",
                    "OpenRouter HTTP 402: sem credito na conta "
                    "p/ gerar a thumbnail pela factory (chave "
                    "nao e credito). Adicione credito no "
                    "OpenRouter (esperado ~US$ 0,12 p/ 3 "
                    "variantes, teto duro US$ 1/video) e rode "
                    "com OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR=1; "
                    "sem credito so resta fallback local ou "
                    "override manual explicito",
                    retryable=False,
                    cost_usd=self._usage_cost(data))
            raise ThumbnailProviderError(
                "http", f"OpenRouter Images HTTP {status}",
                retryable=status == 429 or status >= 500,
                cost_usd=self._usage_cost(data))
        deadline = self._monotonic() + \
            self.config.thumbnail_timeout_seconds
        while True:
            try:
                image = self._extract_image(data)
            except ThumbnailProviderError as exc:
                # Geração já cobrada: erro de download/base64 não
                # pode perder o usage.cost (subcontaria o teto).
                if exc.cost_usd is None:
                    exc.cost_usd = self._usage_cost(data)
                raise
            if image is not None:
                return {"image_bytes": image,
                        "cost_usd": self._usage_cost(data),
                        "model": self.config.thumbnail_model,
                        "generation_id": _clean(
                            data.get("generation_id")
                            or data.get("id"), 80) or None}
            state = str(data.get("status") or "").lower()
            if state == "failed":
                raise ThumbnailProviderError(
                    "job_failed",
                    "job de imagem OpenRouter falhou: "
                    + _clean(data.get("error"), 160),
                    retryable=True, cost_usd=self._usage_cost(data))
            if state not in ("pending", "in_progress", ""):
                raise ThumbnailProviderError(
                    "no_image",
                    f"resposta OpenRouter sem imagem "
                    f"(status={state or 'ausente'})",
                    cost_usd=self._usage_cost(data))
            polling_url = str(data.get("polling_url") or "")
            if not polling_url and data.get("id"):
                polling_url = (THUMBNAIL_OPENROUTER_ENDPOINT
                               + "/jobs/" + str(data["id"]))
            if not _openrouter_url_allowed(polling_url):
                raise ThumbnailProviderError(
                    "no_image",
                    "job OpenRouter sem polling_url válido",
                    cost_usd=self._usage_cost(data))
            if self._monotonic() >= deadline:
                raise ThumbnailProviderError(
                    "timeout",
                    "timeout aguardando job de imagem OpenRouter "
                    "(cobrança incerta)", retryable=True)
            self._sleep(self.poll_interval_seconds)
            status, data = self._get_json(polling_url)
            if status != 200:
                raise ThumbnailProviderError(
                    "http", f"poll OpenRouter HTTP {status}",
                    retryable=status == 429 or status >= 500)




def normalize_thumbnail_image(raw: bytes) -> bytes:
    """Valida e normaliza p/ JPEG 1280x720 (crop central 16:9)."""
    from PIL import Image
    if not raw or len(raw) > THUMBNAIL_MAX_IMAGE_BYTES:
        raise ThumbnailProviderError(
            "bad_image", "imagem vazia ou acima do teto de bytes")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            if img.format not in ("JPEG", "PNG", "WEBP"):
                raise ThumbnailProviderError(
                    "bad_image",
                    f"formato de imagem não aceito: {img.format}")
            if img.width * img.height > THUMBNAIL_MAX_PIXELS \
                    or img.width < 320 or img.height < 180:
                raise ThumbnailProviderError(
                    "bad_image",
                    f"dimensões fora do aceitável: "
                    f"{img.width}x{img.height}")
            image = img.convert("RGB")
    except ThumbnailProviderError:
        raise
    except Exception as exc:
        raise ThumbnailProviderError(
            "bad_image",
            f"imagem ilegível ({type(exc).__name__})") from None
    target_ratio = THUMBNAIL_W / THUMBNAIL_H
    ratio = image.width / image.height
    if ratio > target_ratio:
        width = int(image.height * target_ratio)
        left = (image.width - width) // 2
        image = image.crop((left, 0, left + width, image.height))
    elif ratio < target_ratio:
        height = int(image.width / target_ratio)
        top = (image.height - height) // 2
        image = image.crop((0, top, image.width, top + height))
    image = image.resize((THUMBNAIL_W, THUMBNAIL_H))
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def thumbnail_legibility(image_bytes: bytes) -> Dict[str, Any]:
    """Gate 320x180 + 168x94 (métrica VCI: contraste + bordas)."""
    from cloud_hub.viral_content_intelligence import legibility_report
    return legibility_report(image_bytes)


# Descrição/capítulos/disclosure no idioma do perfil: canal DE/ES/FR
# não recebe descrição em inglês (falha real da bateria). EN preserva
# os textos originais; idioma desconhecido cai p/ EN. way_titles vazio
# = usa os títulos de WAYS (fonte única em inglês).
_DESCRIPTION_TEXTS = {
    "en": {
        "intro": "{title}. A practical manual for {label}: seven ways "
                 "in order, each with steps, an example, the real cost "
                 "side and the mistake to avoid, plus a checklist you "
                 "can apply today.",
        "no_income": "No income promise. Check every price and limit "
                     "against your own numbers before spending anything.",
        "ai_disclosure": "Disclosure: this video was produced with "
                         "AI assistance.",
        "chapters": "Chapters:", "way": "Way", "way_titles": [],
        "sections": {
            "hook": "The problem and the manual",
            "checklist": "Checklist: apply it today",
            "cta_affiliate": "Your move and disclosure",
            "development": "Step by step",
            "proof": "How to verify"},
        "tool": "Tool demonstrated in Way 4: {product} — start "
                "here if it replaces your manual hours or another "
                "tool (check current pricing and limits first):",
        "affiliate": "Affiliate disclosure: the link above is an "
                     "affiliate link; the channel may earn a "
                     "commission at no extra cost to you. Compare "
                     "current pricing yourself before deciding.",
        "pinned": "Way 4 tool, demonstrated in the video: start here if it replaces your manual hours (affiliate link — the channel may earn a commission at no extra cost to you; compare current pricing yourself before deciding): {url} — Which of the 7 ways will you run first?",
        "comment": "Which of the 7 ways will you run first, and "
                   "what is your cost per finished result? Tell me "
                   "in the comments.",
        "themes": {}},
    "de": {
        "intro": "{title}. Ein praktisches Handbuch zum Thema {label}: "
                 "sieben Wege der Reihe nach, jeder mit Schritten, "
                 "einem Beispiel, der echten Kostenseite und dem "
                 "Fehler, den du vermeiden solltest, plus einer "
                 "Checkliste, die du heute anwenden kannst.",
        "no_income": "Kein Einkommensversprechen. Prüfe jeden Preis "
                     "und jedes Limit anhand deiner eigenen Zahlen, "
                     "bevor du irgendetwas ausgibst.",
        "ai_disclosure": "Offenlegung: Dieses Video wurde mit "
                         "KI-Unterstützung produziert.",
        "chapters": "Kapitel:", "way": "Weg",
        "way_titles": [
            "Definiere die Aufgabe, bevor du ein Tool kaufst",
            "Starte mit dem kleinsten Stack, der Arbeit fertigstellt",
            "Bepreise die echte Nutzung, nicht den Einstiegstarif",
            "Automatisiere nur, was von Hand schon funktioniert",
            "Begrenze das Experiment und setze ein Bewertungsdatum",
            "Zähle die Kosten pro fertigem Ergebnis, inklusive "
            "deiner Stunden",
            "Kündige, was sich seinen Platz nicht verdient hat"],
        "sections": {
            "hook": "Das Problem und das Handbuch",
            "checklist": "Checkliste: heute anwenden",
            "cta_affiliate": "Dein Zug und die Offenlegung",
            "development": "Schritt für Schritt",
            "proof": "So prüfst du es"},
        "tool": "Erwähntes Tool: {product}",
        "affiliate": "Affiliate-Offenlegung: Der Link oben ist ein "
                     "Affiliate-Link; der Kanal kann eine Provision "
                     "erhalten, ohne dass dir Mehrkosten entstehen. "
                     "Vergleiche die aktuellen Preise selbst, bevor "
                     "du dich entscheidest.",
        "pinned": "Erwähntes Tool (Affiliate-Link — der Kanal kann eine Provision erhalten, ohne dass dir Mehrkosten entstehen; vergleiche die aktuellen Preise selbst, bevor du dich entscheidest): {url}",
        "comment": "Welche Kosten haben dich am meisten überrascht? "
                   "Schreib es in die Kommentare.",
        "themes": {
            "skills_agents": "KI-Skills und Agenten",
            "transparency_ethics": "KI-Influencer und versteckte "
                                   "Werbung",
            "ai_video_tools": "KI-Video-Tools",
            "automation_workflow": "KI-Automatisierungs-Workflows",
            "prompts": "Prompts",
            "tools_stack": "den KI-Tool-Stack",
            "make_money": "Geld verdienen mit KI",
            "beginners": "Anfänger, die bei null starten",
            "cost_pricing": "Kosten und Preise",
            "setup_code": "Einrichtung und Code",
            "faceless_channel": "gesichtslose Kanäle",
            "affiliate": "Affiliate-Einkommen",
            "clients_sales": "Kunden gewinnen und verkaufen",
            "general": "KI-Business"}},
    "es": {
        "intro": "{title}. Un manual práctico sobre {label}: siete "
                 "maneras en orden, cada una con pasos, un ejemplo, "
                 "el lado real del coste y el error que debes evitar, "
                 "además de una lista de verificación que puedes "
                 "aplicar hoy.",
        "no_income": "Sin promesas de ingresos. Comprueba cada precio "
                     "y límite con tus propios números antes de gastar "
                     "nada.",
        "ai_disclosure": "Divulgación: este vídeo se produjo con "
                         "ayuda de IA.",
        "chapters": "Capítulos:", "way": "Manera",
        "way_titles": [
            "Define la tarea antes de comprar cualquier herramienta",
            "Empieza con el conjunto más pequeño que termina el "
            "trabajo",
            "Calcula el uso real, no el plan de entrada",
            "Automatiza solo lo que ya funciona a mano",
            "Limita el experimento y fija una fecha de evaluación",
            "Cuenta el coste por resultado terminado, incluidas tus "
            "horas",
            "Cancela lo que no se ganó su lugar"],
        "sections": {
            "hook": "El problema y el manual",
            "checklist": "Lista de verificación: aplícala hoy",
            "cta_affiliate": "Tu turno y la divulgación",
            "development": "Paso a paso",
            "proof": "Cómo verificarlo"},
        "tool": "Herramienta mencionada: {product}",
        "affiliate": "Divulgación de afiliado: el enlace anterior es "
                     "un enlace de afiliado; el canal puede ganar una "
                     "comisión sin coste extra para ti. Compara los "
                     "precios actuales por tu cuenta antes de decidir.",
        "pinned": "Herramienta mencionada (enlace de afiliado: el canal puede ganar una comisión sin coste extra para ti; compara los precios actuales tú mismo antes de decidir): {url}",
        "comment": "¿Qué coste te sorprendió más? Cuéntalo en los "
                   "comentarios.",
        "themes": {
            "skills_agents": "habilidades y agentes de IA",
            "transparency_ethics": "influencers de IA y anuncios "
                                   "ocultos",
            "ai_video_tools": "herramientas de vídeo con IA",
            "automation_workflow": "flujos de automatización con IA",
            "prompts": "prompts",
            "tools_stack": "el conjunto de herramientas de IA",
            "make_money": "ganar dinero con IA",
            "beginners": "principiantes que empiezan desde cero",
            "cost_pricing": "costes y precios",
            "setup_code": "configuración y código",
            "faceless_channel": "canales sin rostro",
            "affiliate": "ingresos de afiliado",
            "clients_sales": "conseguir clientes y ventas",
            "general": "negocios con IA"}},
    "fr": {
        "intro": "{title}. Un manuel pratique sur {label} : sept "
                 "façons dans l'ordre, chacune avec des étapes, un "
                 "exemple, le vrai côté des coûts et l'erreur à "
                 "éviter, plus une checklist à appliquer dès "
                 "aujourd'hui.",
        "no_income": "Aucune promesse de revenu. Vérifiez chaque prix "
                     "et chaque limite avec vos propres chiffres avant "
                     "de dépenser quoi que ce soit.",
        "ai_disclosure": "Divulgation : cette vidéo a été produite "
                         "avec l'aide de l'IA.",
        "chapters": "Chapitres :", "way": "Façon",
        "way_titles": [
            "Définissez la tâche avant d'acheter un outil",
            "Commencez par la plus petite pile qui termine le "
            "travail",
            "Chiffrez l'usage réel, pas l'offre d'entrée",
            "Automatisez seulement ce qui marche déjà à la main",
            "Plafonnez l'expérience et fixez une date de bilan",
            "Comptez le coût par résultat terminé, heures comprises",
            "Annulez ce qui n'a pas mérité sa place"],
        "sections": {
            "hook": "Le problème et le manuel",
            "checklist": "Checklist : à appliquer aujourd'hui",
            "cta_affiliate": "À vous de jouer et divulgation",
            "development": "Étape par étape",
            "proof": "Comment vérifier"},
        "tool": "Outil mentionné : {product}",
        "affiliate": "Divulgation d'affiliation : le lien ci-dessus "
                     "est un lien d'affilié ; la chaîne peut toucher "
                     "une commission sans coût supplémentaire pour "
                     "vous. Comparez les prix actuels vous-même avant "
                     "de décider.",
        "pinned": "Outil mentionné (lien d'affiliation : la chaîne peut toucher une commission sans coût supplémentaire pour vous ; comparez vous-même les prix actuels avant de décider) : {url}",
        "comment": "Quel coût vous a le plus surpris ? Dites-le en "
                   "commentaire.",
        "themes": {
            "skills_agents": "compétences et agents IA",
            "transparency_ethics": "influenceurs IA et publicités "
                                   "cachées",
            "ai_video_tools": "outils vidéo IA",
            "automation_workflow": "workflows d'automatisation IA",
            "prompts": "prompts",
            "tools_stack": "la pile d'outils IA",
            "make_money": "gagner de l'argent avec l'IA",
            "beginners": "débutants qui partent de zéro",
            "cost_pricing": "coûts et tarifs",
            "setup_code": "installation et code",
            "faceless_channel": "chaînes sans visage",
            "affiliate": "revenus d'affiliation",
            "clients_sales": "trouver des clients et vendre",
            "general": "business IA"}},
    "pt": {
        "intro": "{title}. Um manual prático sobre {label}: sete "
                 "maneiras em ordem, cada uma com passos, um exemplo, "
                 "o lado real do custo e o erro a evitar, mais um "
                 "checklist que você pode aplicar hoje.",
        "no_income": "Sem promessa de renda. Confira cada preço e "
                     "limite com os seus próprios números antes de "
                     "gastar qualquer coisa.",
        "ai_disclosure": "Divulgação: este vídeo foi produzido com "
                         "ajuda de IA.",
        "chapters": "Capítulos:", "way": "Maneira",
        "way_titles": [
            "Defina a tarefa antes de comprar qualquer ferramenta",
            "Comece com o menor conjunto que termina o trabalho",
            "Precifique o uso real, não o plano de entrada",
            "Automatize só o que já funciona na mão",
            "Limite o experimento e marque uma data de avaliação",
            "Conte o custo por resultado pronto, incluindo suas "
            "horas",
            "Cancele o que não mereceu o lugar"],
        "sections": {
            "hook": "O problema e o manual",
            "checklist": "Checklist: aplique hoje",
            "cta_affiliate": "Sua vez e a divulgação",
            "development": "Passo a passo",
            "proof": "Como verificar"},
        "tool": "Ferramenta mencionada: {product}",
        "affiliate": "Divulgação de afiliado: o link acima é um link "
                     "de afiliado; o canal pode ganhar uma comissão "
                     "sem custo extra para você. Compare os preços "
                     "atuais por conta própria antes de decidir.",
        "pinned": "Ferramenta mencionada (link de afiliado — o canal pode ganhar uma comissão sem custo extra para você; compare os preços atuais você mesmo antes de decidir): {url}",
        "comment": "Qual custo mais te surpreendeu? Conta nos "
                   "comentários.",
        "themes": {
            "skills_agents": "skills e agentes de IA",
            "transparency_ethics": "influenciadores de IA e anúncios "
                                   "ocultos",
            "ai_video_tools": "ferramentas de vídeo com IA",
            "automation_workflow": "fluxos de automação com IA",
            "prompts": "prompts",
            "tools_stack": "o conjunto de ferramentas de IA",
            "make_money": "ganhar dinheiro com IA",
            "beginners": "iniciantes começando do zero",
            "cost_pricing": "custos e preços",
            "setup_code": "configuração e código",
            "faceless_channel": "canais sem rosto",
            "affiliate": "renda de afiliado",
            "clients_sales": "conseguir clientes e vendas",
            "general": "negócios com IA"}},
}


class OpportunityProduction:
    """Produz (ou planeja) o piloto de UMA oportunidade aprovada."""

    def __init__(self, store: ScoutStore,
                 config: Optional[OpportunityConfig] = None,
                 production_config: Optional[ProductionConfig] = None,
                 *, script_provider: Optional[Callable] = None,
                 download_transport: Optional[Callable[[str], bytes]]
                 = None,
                 render_fn: Optional[Callable[[Dict[str, Any]], Any]]
                 = None,
                 thumbnail_provider: Optional[Callable] = None,
                 qr_writer: Optional[Callable[[str, Path], bool]] = None,
                 search_transport: Optional[Callable] = None,
                 vision_provider: Optional[Callable] = None,
                 progress: Optional[Callable[[str], None]] = None,
                 monotonic: Callable[[], float] = time.monotonic):
        self.store = store
        self.config = config or OpportunityConfig()
        self.pconfig = production_config or ProductionConfig()
        self._script_provider = script_provider
        self._download = download_transport
        self._render_fn = render_fn
        self._thumbnail_provider = thumbnail_provider
        self._qr_writer = qr_writer
        self._search_transport = search_transport
        self._vision_provider = vision_provider
        if self._vision_provider is None and \
                self.pconfig.dynamic_vision_vetting_enabled:
            self._vision_provider = self._ollama_contact_sheet_vetting
        self._dynamic_info: Dict[str, Any] = {}
        self._script_audit: Dict[str, Any] = {}
        self._contact_sheet: Dict[str, Any] = {}
        self._progress = progress
        self._monotonic = monotonic
        self._started = monotonic()

    # -- utilidades -----------------------------------------------------
    def _emit(self, message: str) -> None:
        if self._progress is None:
            return
        try:
            self._progress(
                f"[+{self._monotonic() - self._started:6.1f}s] {message}")
        except Exception:
            pass  # progresso nunca quebra a produção

    def _budget_exceeded(self) -> bool:
        budget = self.pconfig.time_budget_seconds
        return bool(budget) and \
            (self._monotonic() - self._started) > budget

    def _profile(self, profile_key: str) -> MonitoringProfile:
        stored = None
        try:
            stored = self.store.get_profile(profile_key)
        except Exception:
            stored = None
        if stored is not None:
            return stored
        if profile_key == "us_aibusinessus":
            return MonitoringProfile()
        from cloud_hub.global_viral_scout import default_profiles
        for profile in default_profiles():
            if profile.profile_key == profile_key:
                return profile
        return MonitoringProfile(profile_key=profile_key)

    # -- seleção/validação da oportunidade ------------------------------
    def _load_opportunity(self, profile_key: str,
                          rank: Optional[int],
                          opportunity_id: Optional[str],
                          now: datetime) -> Tuple[Dict[str, Any], int]:
        with self.store.engine.connect() as conn:
            if opportunity_id:
                row = conn.execute(select(opp_opportunities).where(
                    opp_opportunities.c.id == opportunity_id)
                ).mappings().first()
                if not row or row.get("profile_key") != profile_key:
                    raise OpportunityBlocked(
                        f"oportunidade não encontrada no perfil "
                        f"{profile_key}: {opportunity_id}")
                rows = [dict(row)]
                resolved_rank = 0
            else:
                rows = [dict(r) for r in conn.execute(
                    select(opp_opportunities).where(
                        opp_opportunities.c.profile_key == profile_key,
                        opp_opportunities.c.mode == "live").order_by(
                        opp_opportunities.c.score.desc(),
                        opp_opportunities.c.created_at.desc(),
                        opp_opportunities.c.id.asc()).limit(200)
                ).mappings().all()]
                # Mesma ordem do --list: pendente vencida fora.
                visible = []
                for item in rows:
                    expires = _aware(item.get("expires_at"))
                    if expires and expires <= now and \
                            item.get("status") == "pending_derik" \
                            and not item.get("evidence_expired"):
                        continue
                    visible.append(item)
                from cloud_hub.opportunity_engine import OpportunityEngine as _OE
                visible = queue_order(
                    [_OE._row_to_dict(v, now=now) for v in visible],
                    now)
                if rank is None or rank < 1 or rank > len(visible):
                    raise OpportunityBlocked(
                        f"rank {rank} fora da lista do perfil "
                        f"{profile_key} ({len(visible)} oportunidade(s) "
                        "no --list); produção não iniciada")
                rows = [visible[rank - 1]]
                resolved_rank = rank
        from cloud_hub.opportunity_engine import OpportunityEngine
        if rows and isinstance(rows[0].get("brief"), dict):
            return rows[0], resolved_rank
        return OpportunityEngine._row_to_dict(rows[0], now=now), \
            resolved_rank

    @staticmethod
    def _validate_opportunity(opp: Dict[str, Any], *,
                              allow_partial: bool
                              ) -> List[Dict[str, Any]]:
        if opp.get("mode") != "live":
            raise OpportunityBlocked(
                "oportunidade dry_run não produz; aprove uma live")
        if opp.get("status") != STATUS_APPROVED:
            raise OpportunityBlocked(
                f"oportunidade {opp.get('status')!r} não produz: só "
                "'approved' entra no piloto (pending/rejected/adjust "
                "recusam sem override); aprove antes com "
                "--approve-rank")
        scenes = [s for s in (opp.get("visual_plan") or {}).get(
            "scenes") or [] if isinstance(s, dict)]
        if not scenes:
            raise OpportunityBlocked(
                "oportunidade aprovada sem plano de cenas; produção "
                "recusada")
        resolved, missing, hashes = [], [], set()
        for scene in scenes:
            asset = scene.get("selected_asset")
            if not asset:
                missing.append(scene.get("index"))
                continue
            reasons = validate_candidate(asset)
            if reasons:
                raise OpportunityBlocked(
                    f"cena {scene.get('index')}: asset selecionado "
                    f"inválido p/ produção ({'; '.join(reasons)}); "
                    "produção recusada sem substituir por busca nova")
            sha = str(asset.get("sha256") or "")
            if not sha:
                raise OpportunityBlocked(
                    f"cena {scene.get('index')}: asset sem SHA256 "
                    "(dedup não comprovado); produção recusada")
            if sha in hashes:
                raise OpportunityBlocked(
                    f"cena {scene.get('index')}: SHA256 duplicado "
                    "entre cenas (dedup); produção recusada")
            hashes.add(sha)
            resolved.append(scene)
        if missing and not allow_partial:
            raise OpportunityBlocked(
                f"cenas licenciadas {len(resolved)}/{len(scenes)} "
                f"(faltam {missing}); produzir parcial exige "
                "--allow-partial-production explícito")
        if not resolved:
            raise OpportunityBlocked(
                "nenhuma cena licenciada resolvida; produção recusada")
        return resolved

    # -- plano (dry-run e estimativas) ----------------------------------
    def _affiliate(self, opp: Dict[str, Any],
                   profile: MonitoringProfile) -> Dict[str, Any]:
        # Derik 28/12: afiliado desligado por padrao; unico destino
        # chamalead.shop/us. So liga com OPP_AFFILIATE_ENABLED=1
        # explicito fora do caminho padrao.
        if os.getenv("OPP_AFFILIATE_ENABLED", "").strip().lower() \
                not in ("1", "true", "on", "yes"):
            return {"status": "affiliate_disabled",
                    "affiliate_pending": False, "category": None,
                    "product_name": None, "disclosure": None,
                    "invalid_reason": None, "country": None,
                    "url": None}
        fit = affiliate_fit_for(opp.get("theme") or "general",
                                profile.target_countries, self.config)
        if fit.get("status") == "product_configured":
            return {"status": "product_configured",
                    "affiliate_pending": False,
                    "category": fit.get("category"),
                    "product_name": fit.get("product_name"),
                    "disclosure": fit.get("disclosure"),
                    "invalid_reason": None,
                    "country": fit.get("country"), "url": fit.get("url")}
        return {"status": "affiliate_pending", "affiliate_pending": True,
                "category": fit.get("category"), "product_name": None,
                "disclosure": None,
                "invalid_reason": fit.get("invalid_reason"),
                "country": None, "url": None}

    def _production_dir(self, opp: Dict[str, Any]) -> Path:
        package_dir = str(opp.get("package_dir") or "").strip()
        if package_dir:
            return Path(package_dir) / "production"
        return Path(self.config.package_base) / \
            f"production-{opp['id'][:8]}"

    def _existing_job(self, idempotency_key: str):
        """VideoJob existente pela chave, ou None (tabela pode não
        existir ainda no banco do piloto — dry-run não cria nada)."""
        from sqlalchemy import inspect as sa_inspect
        if not sa_inspect(self.store.engine).has_table("video_jobs"):
            return None
        from cloud_hub.models import VideoJob
        from sqlmodel import Session, select as sm_select
        with Session(self.store.engine) as session:
            job = session.exec(sm_select(VideoJob).where(
                VideoJob.idempotency_key == idempotency_key)).first()
            if job is None:
                return None
            session.expunge(job)
            return job

    def _vci_thumbnail_row(self, opp: Dict[str, Any]
                           ) -> Optional[Dict[str, Any]]:
        """Linha VCI da referência (estratégia/aprovação), ou None."""
        from sqlalchemy import inspect as sa_inspect
        if not sa_inspect(self.store.engine).has_table("vci_analyses"):
            return None
        from cloud_hub.viral_content_intelligence import vci_analyses
        with self.store.engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(
                select(vci_analyses).where(
                    vci_analyses.c.profile_key == opp["profile_key"],
                    vci_analyses.c.mode == "live").order_by(
                    vci_analyses.c.created_at.desc()).limit(50)
            ).mappings().all()]
        for row in rows:
            if opp.get("vci_analysis_id") and \
                    row.get("id") != opp["vci_analysis_id"]:
                continue
            if not opp.get("vci_analysis_id") and \
                    row.get("video_id") != \
                    opp.get("reference_video_id"):
                continue
            return row
        return None

    def _thumbnail_strategy(self, opp: Dict[str, Any]
                            ) -> Dict[str, Any]:
        """Estratégia abstrata do pacote VCI p/ remodelar (sem copiar).

        Só resumo/paleta saneados; a imagem de referência nunca é
        lida nem enviada ao provider."""
        row = self._vci_thumbnail_row(opp)
        if row:
            analysis = _loads(row.get("thumbnail_analysis_json"), {})
            if isinstance(analysis, dict) and analysis:
                return {
                    "source": "vci_package",
                    "strategy_summary": _clean(
                        analysis.get("strategy_summary"), 240),
                    "dominant_colors": [
                        c for c in
                        (analysis.get("dominant_colors") or [])
                        if re.match(r"^#[0-9a-fA-F]{6}$", str(c))][:4],
                    "vci_prompts_available": bool(
                        row.get("prompts_json")),
                }
        return {"source": "brief_default", "strategy_summary": "",
                "dominant_colors": [], "vci_prompts_available": False}

    @staticmethod
    def _thumbnail_cache_state(production_dir: Path
                               ) -> Dict[str, Any]:
        """Manifest anterior (somente leitura): cache + gasto prévio.

        Manifest ilegível/symlink = gasto prévio DESCONHECIDO:
        nenhuma chamada paga nova (fail-closed), fallback local."""
        manifest_path = production_dir / "thumbnail" / "manifest.json"
        state: Dict[str, Any] = {"manifest_present": False,
                                 "corrupt": False,
                                 "prior_spend_unknown": False,
                                 "prior_committed_usd": 0.0,
                                 "prior_attempts": [],
                                 "prior_errors": [],
                                 "prior_http_error": False,
                                 "prior_http_error_by_provider": {},
                                 "cached_variants": {}}
        if manifest_path.is_symlink():
            state.update(manifest_present=True, corrupt=True)
            return state
        if not manifest_path.is_file():
            # Variantes/rejeitadas no disco sem manifest: houve
            # geração anterior e o gasto é desconhecido (manifest
            # apagado não zera o teto do vídeo).
            thumb_dir = manifest_path.parent
            artifacts = []
            if thumb_dir.is_dir():
                artifacts = list(thumb_dir.glob("variante_*.jpg")) + \
                    list((thumb_dir / "rejected").glob("*.jpg")) \
                    if (thumb_dir / "rejected").is_dir() else \
                    list(thumb_dir.glob("variante_*.jpg"))
            if artifacts:
                state.update(corrupt=True, prior_spend_unknown=True)
            return state
        state["manifest_present"] = True
        try:
            manifest = json.loads(manifest_path.read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            state["corrupt"] = True
            return state
        if not isinstance(manifest, dict):
            state["corrupt"] = True
            return state
        openrouter = manifest.get("thumbnail_paid") or manifest.get("openrouter")
        if openrouter is not None:
            if not isinstance(openrouter, dict):
                state["corrupt"] = True
                return state
            prior = _money(openrouter.get("cost_committed_usd"))
            if prior is None:
                state["corrupt"] = True
                return state
            state["prior_committed_usd"] = prior
            # Manifest anterior já declarou gasto desconhecido
            # (ex.: corrompido numa execução passada): continua
            # bloqueando chamada paga até Derik revisar/apagar.
            state["prior_spend_unknown"] = bool(
                openrouter.get("prior_spend_unknown"))
            attempts = openrouter.get("attempts")
            if isinstance(attempts, list):
                state["prior_attempts"] = [
                    a for a in attempts if isinstance(a, dict)]
            errors = openrouter.get("errors")
            if isinstance(errors, list):
                state["prior_errors"] = [
                    str(e)[:300] for e in errors]
            # Erro HTTP só bloqueia se nenhuma tentativa posterior
            # provou que o provider voltou a funcionar (retry com
            # crédito gerou/rejeitou por legibilidade): senão o
            # opt-in teria de ficar ligado para sempre.
            outcomes = [str(a.get("outcome") or "")
                        for a in state["prior_attempts"]]
            # error:no_credit (402 pos-#48) tambem trava a
            # retomada: sem reconhecer, cada rerun sem opt-in
            # rechamava o OpenRouter e reservava US$0,04
            # fantasma comendo o teto de US$1.
            last_http = max(
                (i for i, o in enumerate(outcomes)
                 if o.startswith("error:http")
                 or o == "error:no_credit"), default=-1)
            last_success = max(
                (i for i, o in enumerate(outcomes)
                 if o in ("generated", "rejected_legibility")),
                default=-1)
            state["prior_http_error"] = (
                last_http > last_success if outcomes else any(
                    "HTTP " in e or "402" in e
                    or "sem credito" in e.lower()
                    for e in state["prior_errors"]))
            # Trava por provedor: 402 do OpenRouter nao bloqueia
            # Gemini (e vice-versa). Tentativa antiga sem provider
            # = openrouter (manifest pre-Gemini).
            by_provider = {}
            for provider_name in ("openrouter",):
                idx = [(i, str(a.get("outcome") or ""))
                       for i, a in enumerate(
                           state["prior_attempts"])
                       if str(a.get("provider")
                              or "openrouter") == provider_name]
                lh = max((i for i, o in idx
                          if o.startswith("error:http")
                          or o == "error:no_credit"), default=-1)
                ls = max((i for i, o in idx
                          if o in ("generated",
                                   "rejected_legibility")),
                         default=-1)
                by_provider[provider_name] = lh > ls
            if not outcomes and state["prior_http_error"]:
                by_provider = {"gemini": False,
                               "openrouter": True}
            state["prior_http_error_by_provider"] = by_provider
        for variant in manifest.get("variants") or []:
            if isinstance(variant, dict) and \
                    variant.get("variant") in ("A", "B", "C") and \
                    variant.get("source") in ("openrouter", "gemini"):
                state["cached_variants"][variant["variant"]] = variant
        return state

    def _thumbnail_resume_blocker(
            self, cache: Dict[str, Any],
            provider: str = "openrouter") -> Optional[str]:
        by_provider = cache.get("prior_http_error_by_provider") or {}
        failed = by_provider.get(
            provider, cache.get("prior_http_error")
            if provider == "openrouter" else False)
        if failed and not \
                self.pconfig.thumbnail_retry_after_http_error:
            return (f"tentativa {provider} anterior falhou com "
                    "erro HTTP (ex.: 402/429) e a reserva ja conta "
                    "no teto; retomada sem nova chamada paga "
                    "nesse provedor (defina "
                    "OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR=1 p/ "
                    "tentar de novo apos corrigir a causa)")
        return None

    def _thumbnail_provider_plan(
            self, provider: str, *, approved: bool,
            production_dir: Path,
            text: str) -> Dict[str, Any]:
        cache = self._thumbnail_cache_state(production_dir)
        cached_ok = [letter for letter, variant in
                     cache["cached_variants"].items()
                     if variant.get("text") == text]
        missing = 3 - len(cached_ok)
        blocker = self.pconfig.thumbnail_provider_blocker(provider)
        if not self.pconfig.thumbnail_paid_api_enabled \
                and not self._thumbnail_provider:
            blocker = ("API de imagem paga desligada "
                       "(OPP_THUMBNAIL_PAID_API!=1); Pipa gera "
                       "thumb-gerada.jpg via Gemini/ChatGPT web"
                       + (f"; tambem: {blocker}" if blocker
                          else ""))
        if approved:
            blocker = ("variante VCI já aprovada por Derik; "
                       "nenhuma chamada paga")
        elif cache["corrupt"] or cache["prior_spend_unknown"]:
            blocker = ("manifest de thumbnail anterior ilegível/"
                       "symlink ou gasto prévio desconhecido; "
                       "nenhuma chamada paga (fallback local)")
        elif self._thumbnail_resume_blocker(cache, provider):
            blocker = self._thumbnail_resume_blocker(cache, provider)
        elif missing <= 0:
            blocker = ("3 variantes geradas ja em cache; "
                       "nenhuma chamada paga")
        estimate = self.pconfig.thumbnail_provider_estimate(provider)
        remaining = self.pconfig.thumbnail_max_cost_usd - \
            cache["prior_committed_usd"]
        by_budget = int((remaining + 1e-9) // estimate) \
            if estimate else 0
        max_calls = 0 if blocker else max(0, min(
            missing * self.pconfig
            .thumbnail_max_attempts_per_variant, by_budget))
        return {
            "provider": provider,
            "model": self.pconfig.thumbnail_model,
            "endpoint": THUMBNAIL_OPENROUTER_ENDPOINT,
            "cap_usd": self.pconfig.thumbnail_max_cost_usd,
            "hard_cap_usd": THUMBNAIL_HARD_CAP_USD,
            "estimated_cost_usd_per_call": estimate,
            "variants_planned": missing,
            "variants_from_cache": sorted(cached_ok),
            "prior_committed_usd": cache["prior_committed_usd"],
            "max_calls_planned": max_calls,
            "estimated_cost_usd": (
                round(min(missing, max_calls) * estimate, 6)
                if estimate and not blocker else 0.0),
            "worst_case_reserved_usd": (
                round(max_calls * estimate, 6)
                if estimate and not blocker else 0.0),
            "max_attempts_per_variant":
                self.pconfig.thumbnail_max_attempts_per_variant,
            "api_key_present": bool(
                os.getenv("OPENROUTER_API_KEY", "").strip()),
            "would_call": bool(max_calls),
            "blocker": blocker,
            "dry_run_cost_usd": 0.0,
        }

    @staticmethod
    def _thumbnail_override_state() -> Optional[Dict[str, Any]]:
        """Estado do override OPP_THUMBNAIL_APPROVED_FILE.

        None = nao definido. Definido: valida existencia, symlink
        em qualquer componente, tamanho e formato/dimensoes da
        imagem. Review #44 + fail-fast: symlink, gigante ou
        nao-imagem nunca vira "approved".
        """
        override = os.getenv(
            "OPP_THUMBNAIL_APPROVED_FILE", "").strip()
        if not override:
            return None
        ofile = Path(override).expanduser()
        # Review #46: caminho absoluto normalizado p/ todas as
        # checagens e p/ o plano — relativo mudaria de alvo se o
        # cwd mudasse entre plano e _thumbnail(), e o check de
        # symlink dos parents relativos nao cobre o cwd.
        expected = Path(os.path.normpath(
            ofile if ofile.is_absolute()
            else Path.cwd() / ofile))
        ofile = expected
        state: Dict[str, Any] = {
            "override": override, "path": ofile,
            "expected_path": str(expected), "valid": False,
            "reason": None}
        try:
            if not ofile.is_file():
                state["reason"] = "arquivo nao encontrado"
            elif any(q.is_symlink()
                     for q in [ofile, *ofile.parents]):
                state["reason"] = "caminho contem symlink"
            elif not (0 < ofile.stat().st_size <=
                      THUMBNAIL_MAX_IMAGE_BYTES):
                state["reason"] = (
                    "arquivo vazio ou acima do teto de "
                    f"{THUMBNAIL_MAX_IMAGE_BYTES} bytes")
            else:
                from PIL import Image as _Img
                # Review #46: teto de pixels ANTES do verify() —
                # sem ele, imagem gigante (bomba) passava no
                # fail-fast, gastava a vetagem e so falhava no
                # normalize_thumbnail_image() tardio.
                with _Img.open(ofile) as _im:
                    _fmt, _w, _h = _im.format, _im.width, _im.height
                if _fmt not in ("JPEG", "PNG", "WEBP") \
                        or _w < 320 or _h < 180 \
                        or _w * _h > THUMBNAIL_MAX_PIXELS:
                    state["reason"] = (
                        "formato/dimensoes invalidos "
                        f"({_fmt} {_w}x{_h}; exige JPEG/PNG/WEBP "
                        f">= 320x180 e <= {THUMBNAIL_MAX_PIXELS} "
                        "pixels)")
                else:
                    # Auditoria adversarial: verify() aceita JPEG
                    # truncado (so checa cabecalho/estrutura); o
                    # decode completo load()+convert("RGB") e que
                    # levanta em arquivo cortado — sem ele o
                    # fail-fast aprovava e a falha so aparecia no
                    # normalize tardio, apos a vetagem.
                    with _Img.open(ofile) as _im:
                        _im.load()
                        _im.convert("RGB").load()
                    state["valid"] = True
        except Exception as exc:
            state["reason"] = f"imagem ilegivel ({exc})"
        return state

    def _validate_thumbnail_override_fail_fast(self) -> None:
        """Bloqueia ANTES de busca/vetagem/render se o override
        estiver definido mas invalido. Duas provas gastaram
        11-14min de vetagem e so entao descobriram que
        thumb-aprovada.jpg nao existia na pasta do app."""
        state = self._thumbnail_override_state()
        if state is None or state["valid"]:
            return
        raise OpportunityBlocked(
            "OPP_THUMBNAIL_APPROVED_FILE definido mas invalido: "
            f"{state['reason']}. Caminho esperado: "
            f"{state['expected_path']} — salve a thumbnail "
            "aprovada nesse caminho (ou ajuste a variavel) e "
            "rode de novo; nada foi buscado, vetado ou "
            "renderizado")

    def _thumbnail_plan(self, opp: Dict[str, Any],
                        production_dir: Optional[Path] = None,
                        brief: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
        """Variante VCI aprovada por Derik, se existir p/ a referência,
        + plano OpenRouter (estimativa; dry-run gasta US$ 0)."""
        production_dir = production_dir or self._production_dir(opp)
        text = thumbnail_exact_text(brief or opp.get("brief") or {})
        row = self._vci_thumbnail_row(opp)
        base: Dict[str, Any]
        if row is None:
            base = {"status": "pending_derik",
                    "approved_variant": None,
                    "source": "factory_variants_to_generate",
                    "provenance": "factory_generation_planned",
                    "generated_by_factory": False,
                    "generation_default": (
                        "factory grava thumb-request p/ Pipa "
                        "gerar no Gemini/ChatGPT web; sem "
                        "thumb-gerada.jpg usa fallback local "
                        "limpo aguardando; API paga so opt-in "
                        "OPP_THUMBNAIL_PAID_API=1 (teto US$ 1)")}
        elif row.get("approval_status") == "approved_by_derik" and \
                row.get("approved_variant") in ("A", "B", "C"):
            variant_file = Path(row.get("package_dir") or "") / \
                "geradas" / f"variante_{row['approved_variant']}.jpg"
            if variant_file.is_file() and \
                    not variant_file.is_symlink():
                base = {"status": "approved",
                        "approved_variant": row["approved_variant"],
                        "source": "vci_package",
                        "provenance": "vci_package_remodelled",
                        "generated_by_factory": False,
                        "variant_file": str(variant_file)}
            else:
                base = {"status": "pending_derik",
                        "approved_variant": row["approved_variant"],
                        "source": "vci_package_file_missing"}
        else:
            base = {"status": "pending_derik",
                    "approved_variant": None,
                    "source": "vci_package_not_approved"}
        state = self._thumbnail_override_state()
        if state is not None:
            if state["valid"]:
                base = {"status": "approved",
                        "approved_variant": "manual",
                        "source": "manual_ai_approved",
                        "provenance": "manual_ai_approved",
                        "generation_default": (
                            "override manual explicito (plano "
                            "B); NAO foi gerada pela factory"),
                        "variant_file": str(state["path"])}
            else:
                base = {"status": "pending_derik",
                        "approved_variant": None,
                        "source": "manual_ai_approved_file_missing",
                        "variant_file": state["override"],
                        "expected_path": state["expected_path"],
                        "invalid_reason": state["reason"]}
        base["text"] = text
        base["strategy_source"] = self._thumbnail_strategy(
            opp)["source"]
        for provider_name in ("openrouter",):
            base[provider_name] = self._thumbnail_provider_plan(
                provider_name,
                approved=base["status"] == "approved",
                production_dir=production_dir, text=text)
        base["thumb_request"] = {
            "status": "pending_pipa",
            "expected_path": str(production_dir / "thumb-gerada.jpg"),
            "request_json": str(production_dir / "thumb-request.json"),
            "request_md": str(production_dir / "thumb-request.md"),
            "note": "Pipa gera no Gemini/ChatGPT web (assinatura "
                    "do Derik) e salva thumb-gerada.jpg; factory "
                    "nao chama API de imagem paga por padrao"}
        return base


    def _bofu_plan(self, profile) -> Optional[Dict[str, Any]]:
        """BoFu opt-in via OPP_BOFU_FORMAT; sem env, fluxo atual intacto.

        So planeja roteiro/CTA/descricao/pinned e publish dry-run:
        nao renderiza, nao publica, nao fixa comentario. Prova 60s e
        vetagem fail-closed continuam valendo no caminho existente.
        """
        fmt = os.getenv("OPP_BOFU_FORMAT", "").strip().lower()
        if not fmt:
            return None
        region = os.getenv("OPP_BOFU_REGION", "").strip() or {
            "en": "en-US", "es": "es-ES", "fr": "fr-FR",
            "de": "de-DE"}.get((profile.language or "en")[:2], "en-US")
        try:
            config = load_affiliates_config(
                os.getenv("OPP_AFFILIATES_CONFIG") or None)
            keys = [k.strip().lower() for k in os.getenv(
                "OPP_BOFU_PRODUCTS", "semrush").split(",")
                if k.strip()]
            products = [{"key": k, "name": (
                (config.get("products") or {}).get(k) or {}).get("name")
                or k.title()} for k in keys]
            return build_bofu_plan(
                format=fmt, region=region, products=products,
                config=config,
                affiliate_product=os.getenv("OPP_BOFU_AFFILIATE")
                or config.get("default_product"),
                qr_available=self._qr_available())
        except (ValueError, OSError) as exc:
            return {"status": "bofu_config_error", "error": str(exc),
                    "publishes": False, "upload_enabled": False}

    def _plan(self, opp: Dict[str, Any], rank: int,
              scenes: List[Dict[str, Any]],
              profile: MonitoringProfile,
              proof_seconds: Optional[float] = None
              ) -> Dict[str, Any]:
        affiliate = self._affiliate(opp, profile)
        total_seconds = sum(float(s.get("duration_seconds") or 60)
                            for s in scenes)
        production_dir = self._production_dir(opp)
        cached = 0
        for scene in scenes:
            if list((production_dir / "assets").glob(
                    f"scene_{int(scene.get('index') or 0):02d}.*")) \
                    if (production_dir / "assets").is_dir() else []:
                cached += 1
        existing = self._existing_job(f"opp-pilot:{opp['id']}")
        cached_script = ((existing.script_data or {}).get("script")
                         if existing else None)
        cached_words = script_word_count(cached_script) \
            if isinstance(cached_script, dict) else 0
        cached_estimated = (cached_words / NARRATION_WORDS_PER_SECOND
                            if cached_words else None)
        script_calls = self.pconfig.script_llm_max_calls
        # Estimativa declarada (não promessa): TTS+Whisper ~5min,
        # render 1080p30 ~1,2x a duração em CPU/QSV de notebook,
        # roteiro LLM local até teto x timeout no pior caso.
        render_estimate = int(max(total_seconds, SCRIPT_TARGET_DURATION_SECONDS) * 1.2) + 300
        thumbnail_plan = self._thumbnail_plan(
            opp, production_dir=production_dir,
            brief=opp.get("brief") or {})
        return {
            "status": "dry_run_plan", "pilot_version": PILOT_VERSION,
            "profile_key": opp["profile_key"], "rank": rank or None,
            "opportunity_id": opp["id"],
            "opportunity_status": opp["status"],
            "score": opp.get("score"),
            "title_final": self._architect_title(
                opp, opp.get("brief") or {},
                self._affiliate(opp, profile),
                _LANGUAGE_CODES.get(
                    (profile.language or "en")[:2], "en-US"),
                rank=rank),
            "title_approved_original": opp.get("title_final")
            or opp.get("title_suggested"),
            "editorial_format": (ARCHITECT_FORMAT
                if self._architect_enabled() else MANUAL_FORMAT),
            "content_architect": {
                "enabled": self._architect_enabled()},
            "dynamic_shots": {
                "target_shot_seconds": [5, 8],
                "expected_shots_full": [80, 100],
                "search_max_calls":
                    self.pconfig.dynamic_search_max_calls,
                "vision_vetting_max_calls":
                    self.pconfig.dynamic_vision_max_calls,
                "photo_max_ratio": 0.20,
                "rhythm_gate": "plano >10s, asset repetido ou "
                               "foto >20% reprova antes do render"},
            "proof_seconds": proof_seconds,
            "channel_handle": profile.channel_handle,
            "language_code": _LANGUAGE_CODES.get(
                (profile.language or "en")[:2], "en-US"),
            "scenes_resolved": len(scenes),
            "scenes_total": len((opp.get("visual_plan") or {}).get(
                "scenes") or []),
            "partial": len(scenes) < len(
                (opp.get("visual_plan") or {}).get("scenes") or []),
            "scenes": [{
                "index": s.get("index"), "section": s.get("section"),
                "duration_seconds": s.get("duration_seconds"),
                "source": (s.get("selected_asset") or {}).get("source"),
                "license": (s.get("selected_asset") or {}).get(
                    "license"),
                "sha256": (s.get("selected_asset") or {}).get("sha256"),
            } for s in scenes],
            "assets_cached_locally": cached,
            "assets_to_download": len(scenes) - cached,
            "affiliate": {k: v for k, v in affiliate.items()
                          if k != "url"},
            "affiliate_url_present": bool(affiliate.get("url")),
            "thumbnail": thumbnail_plan,
            "existing_video_job": (
                {"job_id": str(existing.id),
                 "db_status": existing.status} if existing else None),
            "would_create_video_job": existing is None,
            "idempotency_key": f"opp-pilot:{opp['id']}",
            "script": {"llm_local_max_calls": script_calls,
                       "model": self.pconfig.script_model,
                       "fallback": "template_honest",
                       "openrouter_max_calls": 0,
                       "target_words": script_target_words(),
                       "target_duration_seconds":
                           SCRIPT_TARGET_DURATION_SECONDS,
                       "min_estimated_seconds":
                           SCRIPT_MIN_ESTIMATED_SECONDS,
                       "qc_min_duration_seconds":
                           QC_MIN_DURATION_SECONDS,
                       "narration_words_per_second":
                           NARRATION_WORDS_PER_SECOND,
                       "cached_script_words": cached_words or None,
                       "cached_estimated_seconds": (
                           round(cached_estimated, 1)
                           if cached_estimated else None),
                       "cached_will_regenerate": bool(
                           cached_script and (
                               cached_script.get("format")
                               != MANUAL_FORMAT
                               or not script_cache_current(
                                   cached_script)
                               or (cached_estimated is not None
                                   and cached_estimated
                                   < SCRIPT_MIN_ESTIMATED_SECONDS)))},
            "render": {"resolution": "1920x1080", "fps": 30,
                       "subtitles": "amarelas burn-in (pipeline "
                                    "existente)",
                       "audio": "loudnorm I=-14 TP=-1.5 (true-peak)",
                       "shorts_derivados": False,
                       "estimated_seconds": render_estimate,
                       "estimated_range_minutes": [
                           max(5, render_estimate // 60),
                           max(10, int(render_estimate * 1.8) // 60)]},
            "time_budget_seconds": self.pconfig.time_budget_seconds,
            "quota_units": 0, "provider_calls_planned": {
                "script_llm_local_max": script_calls,
                "asset_downloads_max": len(scenes) - cached,
                "openrouter_thumbnail_max":
                    thumbnail_plan["openrouter"]["max_calls_planned"],
                "openrouter_thumbnail_estimated_cost_usd":
                    thumbnail_plan["openrouter"]
                    ["estimated_cost_usd"],
                "openrouter_thumbnail_cap_usd":
                    thumbnail_plan["openrouter"]["cap_usd"],
                "youtube": 0},
            "upload_enabled": False, "publishes": False,
            "bofu": self._bofu_plan(profile),
            "playbook": playbook_report(
                opp=opp, brief=opp.get("brief") or {},
                profile_key=opp["profile_key"],
                language=(profile.language or "en"),
                handle=profile.channel_handle,
                title=self._architect_title(
                    opp, opp.get("brief") or {}, affiliate,
                    _LANGUAGE_CODES.get(
                        (profile.language or "en")[:2], "en-US"),
                    rank=rank),
                affiliate=affiliate,
                shots=[{"index": 1, "section": "way_4",
                        "way_number": 4,
                        "duration_seconds": 6.5}]
                if derive_demo_tool(
                    affiliate, opp, opp.get("brief") or {},
                    self._bofu_plan(profile)) else [],
                production_dir=production_dir,
                proof_seconds=proof_seconds,
                bofu_plan=self._bofu_plan(profile),
                write_demo_request=False),
            "final_db_status": DB_STATUS_AWAITING,
            "review_status": REVIEW_STATUS,
            "note": "dry-run somente-leitura: nenhum job/asset/"
                    "roteiro/render criado ou gasto; rode sem "
                    "--dry-run p/ produzir o piloto local (sem "
                    "publicar).",
        }

    # -- job/canal --------------------------------------------------------
    def _ensure_job(self, opp: Dict[str, Any], profile: MonitoringProfile,
                    affiliate: Dict[str, Any], title: str,
                    language_code: str, now: datetime,
                    idempotency_key: Optional[str] = None):
        """Cria/reusa VideoJob idempotente (+ tenant/canal se ausentes).

        Tabelas tenants/channels/video_jobs são criadas aditivamente se
        o banco do piloto ainda não as tiver (mesmos modelos do hub)."""
        from cloud_hub.models import Channel, Tenant, VideoJob
        from sqlmodel import Session, SQLModel, select as sm_select
        SQLModel.metadata.create_all(
            self.store.engine,
            tables=[Tenant.__table__, Channel.__table__,
                    VideoJob.__table__], checkfirst=True)
        key = idempotency_key or f"opp-pilot:{opp['id']}"
        with Session(self.store.engine) as session:
            job = session.exec(sm_select(VideoJob).where(
                VideoJob.idempotency_key == key)).first()
            if job is not None:
                session.expunge(job)
                return job, False
            channel = None
            for identifier in (language_code, opp["profile_key"],
                               profile.channel_handle):
                channel = session.exec(sm_select(Channel).where(
                    Channel.identifier == identifier)).first()
                if channel is not None:
                    break
            if channel is None:
                tenant = session.exec(sm_select(Tenant).where(
                    Tenant.name == "Dark Channel Factory")).first()
                if tenant is None:
                    tenant = Tenant(
                        name="Dark Channel Factory",
                        email=f"pilot+{opp['profile_key']}"
                              "@dark-channel-factory.local",
                        plan_type="pilot")
                    session.add(tenant)
                    session.commit()
                    session.refresh(tenant)
                channel = Channel(
                    tenant_id=tenant.id, name=profile.channel_name,
                    identifier=language_code, niche=profile.niche,
                    language=language_code,
                    market_region=(profile.target_countries or ["US"])[0],
                    timezone=_PROFILE_TIMEZONES.get(opp["profile_key"]),
                    production_profile="STANDARD_10MIN", active=True)
                session.add(channel)
                session.commit()
                session.refresh(channel)
            job = VideoJob(
                channel_id=channel.id, status="QUEUED", topic=title,
                viral_score=opp.get("score"),
                script_data={"opportunity_pilot": True,
                             "opportunity_id": opp["id"],
                             "pilot_version": PILOT_VERSION,
                             "title": title},
                thumbnail_data={"status": "pending_derik"},
                injected_affiliate_url=affiliate.get("url"),
                video_type="LONG", production_profile="STANDARD_10MIN",
                target_language=language_code,
                idempotency_key=key, created_at=now, updated_at=now)
            session.add(job)
            try:
                session.commit()
            except IntegrityError:
                # Corrida: outro processo criou o mesmo job idempotente.
                session.rollback()
                job = session.exec(sm_select(VideoJob).where(
                    VideoJob.idempotency_key == key)).first()
                if job is None:
                    raise
                session.expunge(job)
                return job, False
            session.refresh(job)
            session.expunge(job)
            return job, True

    def _claim_job(self, job_id, *, force_render: bool,
                   now: datetime) -> str:
        """Claim atômico anti-corrida: duas execuções do mesmo piloto
        não renderizam/baixam em dobro nem sobrescrevem a saída uma
        da outra. Retorna claimed|awaiting|busy. PROCESSING travado
        (>4h sem update, ex.: crash) é retomável via CAS no
        fencing_token."""
        from sqlalchemy import update as sa_update
        from cloud_hub.models import VideoJob
        table = VideoJob.__table__
        allowed = table.c.status.notin_(
            ("PROCESSING", DB_STATUS_AWAITING))
        if force_render:
            allowed = table.c.status != "PROCESSING"
        with self.store.engine.begin() as conn:
            result = conn.execute(sa_update(table).where(
                table.c.id == job_id, allowed).values(
                status="PROCESSING", updated_at=now,
                fencing_token=table.c.fencing_token + 1))
            if result.rowcount == 1:
                return "claimed"
            row = conn.execute(select(table).where(
                table.c.id == job_id)).mappings().first()
            if row is None:
                raise OpportunityBlocked(f"VideoJob sumiu: {job_id}")
            if row.get("status") == DB_STATUS_AWAITING \
                    and not force_render:
                return "awaiting"
            updated = _aware(row.get("updated_at"))
            if row.get("status") == "PROCESSING" and updated \
                    and now - updated > timedelta(hours=4):
                # CAS no fencing_token lido: só um retomador vence.
                result = conn.execute(sa_update(table).where(
                    table.c.id == job_id,
                    table.c.status == "PROCESSING",
                    table.c.fencing_token == (
                        row.get("fencing_token") or 0)
                ).values(status="PROCESSING", updated_at=now,
                         fencing_token=table.c.fencing_token + 1))
                if result.rowcount == 1:
                    return "claimed"
            return "busy"

    def _update_job(self, job_id, **values) -> None:
        from cloud_hub.models import VideoJob
        from sqlmodel import Session
        with Session(self.store.engine) as session:
            job = session.get(VideoJob, job_id)
            if job is None:
                raise OpportunityBlocked(f"VideoJob sumiu: {job_id}")
            for name, value in values.items():
                setattr(job, name, value)
            job.updated_at = datetime.now(timezone.utc)
            session.add(job)
            session.commit()

    # -- roteiro ----------------------------------------------------------
    def _qr_available(self) -> bool:
        if self._qr_writer is not None:
            return True
        import importlib.util
        return bool(importlib.util.find_spec("qrcode")
                    or importlib.util.find_spec("segno"))

    # -- content architect (caminho real, Derik 27/12) -------------
    @staticmethod
    def _architect_enabled() -> bool:
        # Padrao LIGADO: prova/longo usam content_architect.
        # OPP_CONTENT_ARCHITECT=0 volta ao template legado (so
        # diagnostico; gate da prova architect nao se aplica).
        return os.getenv("OPP_CONTENT_ARCHITECT", "1").strip() \
            .lower() not in ("0", "false", "off", "no")

    def _architect_package(self, opp, brief, affiliate,
                           language_code, rank=None):
        """Pacote architect do perfil: idioma/pilar/ferramenta.

        Cache por oportunidade na execucao (titulo/roteiro/
        descricao saem do MESMO pacote). Pilar: env
        OPP_CONTENT_PILLAR ou rotacao 50/30/20 pelo rank.
        """
        cache = getattr(self, "_architect_cache", None)
        if cache is None:
            cache = self._architect_cache = {}
        # Review #79: cache so por opp reusava pacote de outro
        # idioma/pilar/ferramenta/tema na mesma instancia.
        key = "|".join(str(x or "") for x in (
            opp.get("id"), language_code, rank,
            os.getenv("OPP_CONTENT_PILLAR", ""),
            affiliate.get("product_name"), affiliate.get("url"),
            brief.get("angle"), brief.get("problem")))
        if key in cache:
            return cache[key]
        from cloud_hub.content_architect import (
            PAIN_THEMES, PILLARS, build_content_package,
            choose_pillar)
        idioma = {"en": "EN-US", "es": "ES", "fr": "FR",
                  "de": "DE"}.get(
                      str(language_code or "en")[:2].lower(),
                      "EN-US")
        pilar = os.getenv("OPP_CONTENT_PILLAR", "").strip() \
            .lower()
        if pilar not in PILLARS:
            pilar = choose_pillar(max(0, int(rank or 1) - 1))
        # Derik 28/12: dor de mercado em alta -> ChamaLead.
        # Sem demo/afiliado Make; tema gira pelas dores do idioma.
        tool = "ChamaLead"
        pains = PAIN_THEMES[idioma]
        theme = pains[max(0, int(rank or 1) - 1) % len(pains)]
        try:
            config = load_affiliates_config(
                os.getenv("OPP_AFFILIATES_CONFIG") or None)
        except (ValueError, OSError):
            config = {"products": {}}
        package = build_content_package(
            idioma_alvo=idioma, pilar=pilar,
            ferramenta_foco=tool, tema_video=theme,
            config=config, target_words=1850)
        cache[key] = package
        return package

    def _bofu_plan_for_architect(self):
        # _bofu_plan exige profile; architect nao depende dele.
        return None

    def _architect_title(self, opp, brief, affiliate,
                         language_code, rank=None):
        if not self._architect_enabled():
            return manual_title(brief)
        try:
            package = self._architect_package(
                opp, brief, affiliate, language_code, rank=rank)
        except (ValueError, OSError):
            return manual_title(brief)
        titles = (package.get("seo") or {}).get("titles") or []
        return titles[0] if titles else manual_title(brief)

    def _build_script(self, opp: Dict[str, Any], brief: Dict[str, Any],
                      scenes: List[Dict[str, Any]], title: str,
                      affiliate: Dict[str, Any], language_code: str,
                      cached: Optional[Dict[str, Any]]
                      ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        if self._architect_enabled():
            # Caminho real architect (27/12): roteiro/estrutura
            # do pacote, sem LLM e sem cache do template antigo.
            try:
                package = self._architect_package(
                    opp, brief, affiliate, language_code,
                    rank=getattr(self, "_architect_rank", None))
            except (ValueError, OSError) as exc:
                raise OpportunityBlocked(
                    f"pacote content_architect invalido: {exc}")
            script = build_architect_script(
                package, language_code=language_code,
                affiliate_configured=bool(affiliate.get("url")),
                qr_available=self._qr_available())
            reasons = validate_architect_script(
                script,
                affiliate_configured=bool(affiliate.get("url")))
            if reasons:
                raise OpportunityBlocked(
                    "roteiro content_architect invalido: "
                    + "; ".join(reasons))
            self._architect_script = script
            # Review #79/#80: pinned do pacote (landing primeiro),
            # nao o legado sem landing.
            self._architect_pinned = (
                script.get("content_architect") or {}).get(
                    "pinned_comment")
            return script, {
                "source": "content_architect",
                "format": ARCHITECT_FORMAT,
                "llm_calls_used": 0, "cached": False,
                "pilar": package.get("pilar"),
                "idioma_alvo": package.get("idioma_alvo"),
                "ferramenta_foco": package.get("ferramenta_foco"),
                "seo_titles": (package.get("seo") or {}).get(
                    "titles"),
                "thumbnail_concept": (package.get("seo") or {})
                .get("thumbnail_concept"),
                "chapters": (script.get("content_architect")
                             or {}).get("chapters")}
        manual_scenes = build_manual_script(
            title=title, brief=brief,
            affiliate_configured=bool(affiliate.get("url")),
            language_code=language_code,
            affiliate_product=affiliate.get("product_name"),
            next_video_topic=brief.get("next_video_topic"),
            qr_available=self._qr_available())["scenes"]
        if cached and cached.get("format") == MANUAL_FORMAT and \
                script_cache_current(cached) and \
                not validate_manual_script(
                    cached,
                    affiliate_configured=bool(affiliate.get("url")),
                    guarantee_reason=_guarantee_reason,
                    affiliate_product=affiliate.get("product_name"),
                    qr_available=self._qr_available(),
                    language_code=language_code):
            return cached, {"source": cached.get("source"),
                            "llm_calls_used": 0, "cached": True}
        calls = 0
        errors: List[str] = []
        provider = self._script_provider
        if provider is None and self.pconfig.script_llm_max_calls > 0:
            provider = OllamaScriptProvider(self.pconfig)
        if provider is not None and \
                self.pconfig.script_llm_max_calls > 0:
            health = getattr(provider, "health", None)
            healthy, reason = health() if callable(health) \
                else (True, "provider injetado")
            if not healthy:
                errors.append(f"llm_local indisponível: {reason}")
            else:
                context = {
                    "title": title, "angle": brief.get("angle"),
                    "intent": opp.get("intent"),
                    "language_code": language_code,
                    "affiliate_configured": bool(affiliate.get("url")),
                    "affiliate_product": affiliate.get("product_name"),
                    "qr_available": self._qr_available(),
                    "scenes": manual_scenes}
                while calls < self.pconfig.script_llm_max_calls:
                    if self._budget_exceeded():
                        errors.append("orçamento de tempo antes do "
                                      "roteiro LLM")
                        break
                    calls += 1
                    self._emit(
                        f"roteiro LLM local chamada {calls}/"
                        f"{self.pconfig.script_llm_max_calls} "
                        f"({self.pconfig.script_model}, custo 0)")
                    try:
                        candidate = provider(context)
                    except ScriptLLMError as exc:
                        errors.append(f"{exc.kind}: {exc.detail}")
                        if exc.kind == "schema_refused" and \
                                getattr(provider, "output_mode", None) \
                                in ("schema", "json"):
                            provider.output_mode = "json" if \
                                provider.output_mode == "schema" \
                                else "text"
                            continue
                        break
                    except Exception as exc:  # provider injetado
                        errors.append(
                            f"llm_local falhou ({type(exc).__name__})")
                        break
                    candidate = dict(candidate)
                    candidate["format"] = MANUAL_FORMAT
                    reasons = validate_manual_script(
                        candidate,
                        affiliate_configured=bool(affiliate.get("url")),
                        guarantee_reason=_guarantee_reason,
                        affiliate_product=affiliate.get(
                            "product_name"),
                        qr_available=self._qr_available(),
                        language_code=language_code)
                    if not reasons:
                        stamp_script_cache(candidate)
                        candidate.setdefault("source", "llm_local")
                        candidate["language"] = language_code
                        candidate["title"] = title
                        return candidate, {
                            "source": "llm_local",
                            "llm_calls_used": calls, "cached": False,
                            "model": self.pconfig.script_model}
                    errors.append("roteiro LLM rejeitado: "
                                  + "; ".join(reasons[:3]))
        if not language_code.startswith("en"):
            raise OpportunityBlocked(
                f"roteiro template só existe em inglês e o LLM local "
                f"não produziu roteiro válido p/ {language_code} "
                f"({'; '.join(errors) or 'teto 0'}); produção recusada "
                "em vez de narrar no idioma errado")
        script = build_manual_script(
            title=title, brief=brief,
            affiliate_configured=bool(affiliate.get("url")),
            language_code=language_code,
            affiliate_product=affiliate.get("product_name"),
            next_video_topic=brief.get("next_video_topic"),
            qr_available=self._qr_available())
        reasons = validate_manual_script(
            script,
            affiliate_configured=bool(affiliate.get("url")),
            guarantee_reason=_guarantee_reason,
            affiliate_product=affiliate.get("product_name"),
            qr_available=self._qr_available(),
            language_code=language_code)
        if reasons:  # template quebrado é bug, não parcial silencioso
            raise OpportunityBlocked(
                "template de roteiro inválido: " + "; ".join(reasons))
        return script, {"source": "template_bofu_tutorial",
                        "format": MANUAL_FORMAT,
                        "llm_calls_used": calls, "cached": False,
                        "llm_errors": errors}

    # -- assets licenciados ----------------------------------------------
    @staticmethod
    def _asset_url_allowed(url: str) -> bool:
        parsed = urlparse(url or "")
        host = (parsed.hostname or "").lower()
        try:
            port = parsed.port
        except ValueError:
            return False
        return (parsed.scheme == "https"
                and host in PREVIEW_ALLOWED_HOSTS
                and not parsed.username and not parsed.password
                and port in (None, 443))

    def _download_asset(self, url: str, asset_type: str) -> bytes:
        # Anti-SSRF igual ao preview da Sprint 4: allowlist + https +
        # sem credencial/porta estranha, redirect validado salto a
        # salto (requests seguiria p/ host arbitrário/interno), teto
        # de bytes e content-type de mídia.
        if not self._asset_url_allowed(url):
            host = (urlparse(url or "").hostname or "").lower()
            raise OpportunityBlocked(
                f"download de asset fora da allowlist de fontes "
                f"licenciadas: {host or '(sem host)'}")
        cap = MAX_ASSET_BYTES.get(asset_type, MAX_ASSET_BYTES["image"])
        if self._download is not None:
            data = self._download(url)
        else:
            import requests
            current = url
            data = None
            for _hop in range(4):
                if not self._asset_url_allowed(current):
                    raise OpportunityBlocked(
                        "redirect de asset p/ host fora da allowlist "
                        "de fontes licenciadas; recusado")
                resp = requests.get(current, timeout=120, stream=True,
                                    allow_redirects=False)
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("Location") or ""
                    resp.close()
                    if not location:
                        raise OpportunityBlocked(
                            "redirect de asset sem destino")
                    current = urljoin(current, location)
                    continue
                resp.raise_for_status()
                content_type = (resp.headers.get("Content-Type")
                                or "").lower()
                if not content_type.startswith(
                        ("image/", "video/", "application/octet-stream")):
                    resp.close()
                    raise OpportunityBlocked(
                        "asset sem content-type de mídia "
                        f"({content_type[:40]})")
                chunks, total = [], 0
                for chunk in resp.iter_content(1024 * 256):
                    total += len(chunk)
                    if total > cap:
                        resp.close()
                        raise OpportunityBlocked(
                            f"asset acima do teto de {cap} bytes")
                    chunks.append(chunk)
                data = b"".join(chunks)
                break
            if data is None:
                raise OpportunityBlocked("asset com redirects demais")
        if not data or len(data) > cap:
            raise OpportunityBlocked(
                "asset baixado vazio ou acima do teto de bytes")
        return data

    def _materialize_assets(self, opp: Dict[str, Any],
                            scenes: List[Dict[str, Any]],
                            production_dir: Path
                            ) -> List[Dict[str, Any]]:
        assets_dir = production_dir / "assets"
        if assets_dir.is_symlink() or production_dir.is_symlink():
            raise OpportunityBlocked(
                "diretório de assets/produção é symlink; recusado")
        assets_dir.mkdir(parents=True, exist_ok=True)
        package_dir = Path(opp.get("package_dir") or "")
        materialized = []
        downloaded_hashes: Dict[str, int] = {}
        for scene in scenes:
            index = int(scene.get("index") or 0)
            asset = dict(scene.get("selected_asset") or {})
            asset_type = str(asset.get("asset_type") or "image")
            sidecar = assets_dir / f"scene_{index:02d}.json"
            record = _loads(sidecar.read_text(encoding="utf-8")
                            if sidecar.is_file() else None, {})
            local_path = None
            origin = None
            if record.get("file"):
                # Cache só vale p/ O MESMO asset selecionado (revisão
                # da oportunidade não reusa cena antiga com a licença
                # nova no relatório) e só dentro de assets/ (sidecar
                # adulterado não aponta p/ arquivo arbitrário).
                name = str(record["file"])
                candidate = assets_dir / name
                if Path(name).name == name and \
                        record.get("selected_sha256") == \
                        asset.get("sha256") and \
                        record.get("source_asset_id") == \
                        asset.get("source_asset_id") and \
                        candidate.is_file() \
                        and not candidate.is_symlink() \
                        and record.get("downloaded_sha256") == \
                        _sha256_file(candidate):
                    local_path, origin = candidate, "cache"
            if local_path is None:
                if self._budget_exceeded():
                    raise OpportunityBlocked(
                        "orçamento de tempo esgotado antes de baixar "
                        f"a cena {index}; rode de novo p/ retomar sem "
                        "regastar roteiro/cenas já materializadas")
                self._emit(
                    f"cena {index}/{len(scenes)}: materializando "
                    f"asset licenciado {asset.get('source')} "
                    f"({asset.get('license')})")
                url = str(asset.get("download_url") or "")
                data = None
                if url:
                    try:
                        data = self._download_asset(url, asset_type)
                        origin = "download_url"
                    except Exception as exc:
                        self._emit(
                            f"cena {index}: download falhou "
                            f"({type(exc).__name__}); tentando preview "
                            "licenciado do pacote")
                if data is None:
                    preview = package_dir / "assets" / \
                        f"scene_{index:02d}.jpg"
                    if preview.is_file() and not preview.is_symlink():
                        # Preview só entra conferindo o SHA256 dos
                        # bytes avaliados; hash_basis=source_id não
                        # comprova o arquivo (poderia ser qualquer
                        # imagem com a proveniência do selecionado).
                        if asset.get("hash_basis") not in (
                                "bytes", "preview_bytes"):
                            raise OpportunityBlocked(
                                f"cena {index}: preview sem SHA256 de "
                                "bytes p/ conferir; produção recusada "
                                "sem substituir a cena licenciada")
                        if preview.stat().st_size > \
                                MAX_ASSET_BYTES["image"]:
                            raise OpportunityBlocked(
                                f"cena {index}: preview acima do teto "
                                "de bytes; produção recusada")
                        data = preview.read_bytes()
                        origin = "package_preview"
                        asset_type = "image"
                        if _sha256_bytes(data) != asset.get("sha256"):
                            raise OpportunityBlocked(
                                f"cena {index}: preview do pacote não "
                                "confere com o SHA256 selecionado; "
                                "produção recusada")
                if data is None:
                    raise OpportunityBlocked(
                        f"cena {index}: asset licenciado indisponível "
                        "(sem download_url utilizável e sem preview no "
                        "pacote); nenhuma cena substituta foi buscada")
                ext = ".mp4" if asset_type == "video" else ".jpg"
                if origin == "download_url":
                    suffix = Path(urlparse(url).path).suffix.lower()
                    if suffix in (".mp4", ".mov", ".webm", ".jpg",
                                  ".jpeg", ".png", ".webp"):
                        ext = suffix
                local_path = assets_dir / f"scene_{index:02d}{ext}"
                if local_path.is_symlink():
                    raise OpportunityBlocked(
                        f"cena {index}: destino é symlink; recusado")
                tmp = assets_dir / f".scene_{index:02d}.tmp-{uuid4().hex}"
                tmp.write_bytes(data)
                os.replace(tmp, local_path)
                record = {"file": local_path.name,
                          "downloaded_sha256": _sha256_bytes(data),
                          "selected_sha256": asset.get("sha256"),
                          "source_asset_id":
                              asset.get("source_asset_id"),
                          "origin": origin}
                if sidecar.is_symlink():
                    raise OpportunityBlocked(
                        f"cena {index}: sidecar é symlink; recusado")
                sidecar.write_text(json.dumps(
                    record, ensure_ascii=False, indent=2),
                    encoding="utf-8")
            downloaded_sha = record.get("downloaded_sha256") \
                or _sha256_file(local_path)
            if downloaded_sha in downloaded_hashes:
                raise OpportunityBlocked(
                    f"cena {index}: arquivo idêntico ao da cena "
                    f"{downloaded_hashes[downloaded_sha]} (dedup "
                    "SHA256); produção recusada")
            downloaded_hashes[downloaded_sha] = index
            materialized.append({
                "index": index, "section": scene.get("section"),
                "local_asset_path": str(local_path),
                "asset_origin": origin,
                "downloaded_sha256": downloaded_sha,
                "selected_asset": {
                    k: asset.get(k) for k in (
                        "source", "source_asset_id", "asset_type",
                        "page_url", "download_url", "license",
                        "license_url", "author", "attribution",
                        "attribution_required", "width", "height",
                        "sha256", "hash_basis",
                        # Demo real: sem estes campos o crop do
                        # banner se perdia na materializacao e a
                        # barrinha voltava no render (prova 21:26).
                        "crop_top_ratio",
                        "demo_segment_offset_seconds", "demo_kind",
                        "demo_provenance", "demo_zoom")}})
        return materialized


    def _ollama_contact_sheet_vetting(self, beat, candidates):
        """Vetagem visual Ollama via cliente P0.21: folha reduzida,
        schema estrito c/ fallback, erro por causa c/ diagnostico.
        Falha = VisionVettingError -> NOT_VETTED parcial honesto,
        nunca aprovacao silenciosa nem RuntimeError generico."""
        from PIL import Image, ImageDraw
        from cloud_hub.vision_vetting import (
            OllamaVisionClient, VisionVettingError, contact_sheet_schema)
        # 12 previews estouraram 420s na batida way_1 (2026-12-19):
        # folha enxuta com os 6 mais relevantes; falha continua
        # NOT_VETTED, nunca aprovacao.
        picks = vetting_picks(
            candidates, beat, self._asset_url_allowed,
            limit=4)  # folha menor todas batidas: 6 estourou/invalidou way_1
        if not picks:
            raise VisionVettingError(
                "no_preview", "sem preview licenciado p/ vetagem",
                stage="select_previews",
                model=self.pconfig.dynamic_vision_model)
        self._emit(
            f"vetagem visual Ollama batida {beat}: "
            f"{len(picks)} previews, timeout "
            f"{self.pconfig.dynamic_vision_timeout}s "
            "(llava local pode levar minutos)")
        thumbs = []
        thumb_bytes = []
        shown = []
        for cand in picks:
            try:
                data = self._download_asset(
                    str(cand["preview_url"]), "image")
                with Image.open(io.BytesIO(data)) as im:
                    thumb = im.convert("RGB").resize((256, 144))
                tbuf = io.BytesIO()
                thumb.save(tbuf, format="JPEG", quality=80)
                thumbs.append(thumb)
                thumb_bytes.append(tbuf.getvalue())
                shown.append(cand)
            except Exception:
                # Preview que falhou nao entra na folha: placeholder
                # escuro aprovado aprovaria candidato nunca visto.
                continue
        if not shown:
            raise VisionVettingError(
                "no_preview", "nenhum preview baixou p/ vetagem",
                stage="download_previews",
                model=self.pconfig.dynamic_vision_model)
        picks = shown
        cols = 3
        rows = (len(thumbs) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * 256, rows * 168), (10, 10, 10))
        draw = ImageDraw.Draw(sheet)
        for i, thumb in enumerate(thumbs):
            x, y = (i % cols) * 256, (i // cols) * 168
            sheet.paste(thumb, (x, y + 24))
            draw.text((x + 8, y + 5), str(i + 1), fill=(255, 255, 0))
        buf = io.BytesIO()
        sheet.save(buf, format="JPEG", quality=80)
        intent = beat_visual_intent(str(beat))
        prompt = (
            "Contact sheet with numbered thumbnails for ONE beat "
            f"of a YouTube manual video. Beat: {beat}. "
            f"Narrative intent of this beat: {intent}. "
            "For EVERY numbered thumbnail, reply one evaluation: "
            "index, description of ONLY what is actually visible, "
            "correspondence with the narrative intent above, "
            "relevance_score 0-100 and decision APPROVE or REJECT. "
            "APPROVE only thumbnails that clearly demonstrate this "
            "beat's intent. REJECT generic people on phones, "
            "subscribe/like/social animations, green screen, "
            "watermarks, visible brand/website logos (including "
            "real-estate site logos on a laptop), CAD or 3D "
            "modeling screens, library reading, animated icons, "
            "blue/colored smoke or abstract clouds, candlestick/"
            "trading/forex/crypto charts, blurred or unreadable "
            "inbox/email screens, "
            "unreadable programming code, code on a laptop screen, "
            "code on a monitor, developer tools or IDE screens, "
            "screens with Russian or other foreign-language text, "
            "browser devtools/console/network panels, IDE or "
            "syntax-highlighted code, HTTP/HTTPS address bars, "
            "candlestick/trading/stock charts or any graph/chart "
            "screen, "
            "Trello/Asana/Notion/Slack/Jira or any tool/app logo, "
            "kanban/task/project boards or columns of task cards "
            "(even without a visible logo), papers/documents "
            "showing rent, lease or fictional money amounts, "
            "CAD/3D rendering or architectural models, blurred "
            "hands, abstract/random-number graphs, cartoon or "
            "flat/2D animation characters, medical heart/ECG "
            "imagery, street crowds or protests, terminal/"
            "hacker scenes, glitch/matrix artifacts and scenes "
            "unrelated to the intent. Reply JSON only: "
            '{"evaluations": [{"index": 1, "description": "...", '
            '"correspondence": "...", "relevance_score": 80, '
            '"decision": "APPROVE"}]}')
        client = OllamaVisionClient(
            self.pconfig.ollama_base_url,
            self.pconfig.dynamic_vision_model,
            self.pconfig.dynamic_vision_timeout,
            # 6 avaliacoes x (descricao+correspondencia+chaves)
            # estouravam 640 tokens e truncavam o JSON (minutos
            # jogados fora); escala com o nº de candidatos.
            num_predict=min(1024, 128 + 80 * len(picks)),
            progress=self._emit)
        try:
            parsed = client.generate(
                prompt, buf.getvalue(), contact_sheet_schema(),
                cache_key_parts=(f"beat|{beat}|{intent}|"
                             f"blocklist-v{BLOCKLIST_VERSION}"))
        except VisionVettingError as exc:
            # Diagnostico local completo (sem secret) p/ Derik.
            try:
                diag_dir = Path("opportunities")
                diag_dir.mkdir(exist_ok=True)
                safe_beat = re.sub(r"[^A-Za-z0-9_-]+", "_",
                                   str(beat))[:40] or "beat"
                (diag_dir / f"vetting-diagnostic-{safe_beat}.json"
                 ).write_text(
                    json.dumps(exc.diagnostic, ensure_ascii=False,
                               indent=2, default=str), encoding="utf-8")
            except Exception:
                pass
            raise
        evaluations = parsed.get("evaluations")
        if not isinstance(evaluations, list) or not evaluations:
            # Formato antigo (so numeros aprovados) nao e evidencia
            # semantica: NOT_VETTED, nunca aprovacao (P0.22).
            raise VisionVettingError(
                "invalid_response",
                "vetagem sem evaluations por candidato "
                "(descricao/correspondencia/decisao)",
                stage="validate",
                model=self.pconfig.dynamic_vision_model,
                snippet=json.dumps(parsed)[:200])
        meta = parsed.get("_vetting_meta") or {}
        ids = []
        rejected_ids = []
        evidence = []
        seen_idx = set()
        for entry in evaluations:
            if not isinstance(entry, dict):
                continue
            n = entry.get("index")
            if not isinstance(n, int) or isinstance(n, bool) \
                    or not 1 <= n <= len(picks) or n in seen_idx:
                continue
            seen_idx.add(n)
            decision = str(entry.get("decision") or "").upper()
            score = entry.get("relevance_score")
            description = str(entry.get("description") or "").strip()
            correspondence = str(
                entry.get("correspondence") or "").strip()
            cand0 = picks[n - 1]
            cid0 = (f"{cand0.get('source')}:"
                    f"{cand0.get('source_asset_id')}")
            if decision != "APPROVE" or not description or \
                    not correspondence or \
                    isinstance(score, bool) or \
                    not isinstance(score, (int, float)) or \
                    not 50 <= float(score) <= 100 or \
                    vetting_description_blocked(
                        description, correspondence):
                # Rejeitado explicito: nunca volta no relaxamento.
                rejected_ids.append(cid0)
                continue
            cand = picks[n - 1]
            cid = (f"{cand.get('source')}:"
                   f"{cand.get('source_asset_id')}")
            ids.append(cid)
            evidence.append({
                "candidate_id": cid, "beat": str(beat),
                "intent": intent,
                "model": meta.get("model")
                or self.pconfig.dynamic_vision_model,
                "decision": "APPROVE",
                "description": description[:300],
                "correspondence": correspondence[:300],
                "relevance_score": float(score),
                "image_sha256_sent": meta.get("image_sha256_sent"),
                "preview_sha256": hashlib.sha256(
                    thumb_bytes[n - 1]).hexdigest()})
        return {"approved_ids": ids, "rejected_ids": rejected_ids,
                "shown_ids": [f"{c.get('source')}:"
                              f"{c.get('source_asset_id')}"
                              for c in picks],
                "evidence": evidence, "meta": meta}

    # -- cenas dinâmicas (manual 7 maneiras) ------------------------------
    def _materialize_dynamic_shots(self, opp, shots, production_dir,
                                   language_code="en-US"):
        """80-100 planos únicos licenciados + gráficos locais.

        Busca em lote por batida (1 busca/batida/fonte até encher),
        vídeo primeiro, foto com teto, dedup duro, vetagem em folha
        de contato dentro do teto. Cache de candidatos/downloads em
        production/dynamic/ p/ retomada sem regastar busca/download.
        Sem candidato único suficiente: recusa honesta, nunca repete
        asset nem substitui por cena sem licença.
        """
        dyn_dir = production_dir / "dynamic"
        if dyn_dir.is_symlink() or production_dir.is_symlink():
            raise OpportunityBlocked(
                "diretório dinâmico/produção é symlink; recusado")
        dyn_dir.mkdir(parents=True, exist_ok=True)
        beats = []
        for shot in shots:
            if shot.get("kind") == "licensed" and \
                    shot.get("beat") not in beats:
                beats.append(str(shot.get("beat")))
        needed = {beat: sum(1 for s in shots
                             if s.get("beat") == beat
                             and s.get("kind") == "licensed")
                  for beat in beats}
        # Velocidade (auditoria 25/12): cena Pipa ja gerada e
        # validada (proveniencia) nao consome rodada llava nem
        # pool licenciado; vetagem pesada so p/ licenciado novo.
        _brief_early = opp.get("brief") or {}
        try:
            _early_scene_req = write_scene_requests(
                production_dir,
                title=str(opp.get("title_final")
                          or opp.get("title_suggested") or ""),
                theme=str(_brief_early.get("theme")
                          or _brief_early.get("angle") or ""),
                shots=shots,
                intents={str(m.get("beat")): beat_visual_intent(
                    str(m.get("beat"))) for m in shots},
                video_job_id=opp.get("id"))
        except Exception:
            _early_scene_req = {"fulfilled": {}}
        _preapproved_shots = {}
        _preapproved_by_beat = {}
        for _idx, _found in (_early_scene_req.get("fulfilled")
                             or {}).items():
            _shot0 = next((x for x in shots
                           if int(x.get("index") or 0) == int(_idx)),
                          None)
            if _shot0 is None:
                continue
            _preapproved_shots[int(_idx)] = {
                "source": SCENE_PROVENANCE,
                "source_asset_id": (
                    f"pipa-scene-{_shot0.get('beat')}-{_idx}"),
                "asset_type": _found.get("asset_type"),
                "page_url": None, "download_url": None,
                "license": "generated_pipa_gemini_web",
                "license_url": None,
                "author": "Pipa (Gemini web)",
                "attribution": None,
                "attribution_required": False,
                "width": _found.get("width"),
                "height": _found.get("height"),
                "local_path": _found.get("path"),
                "sha256": None, "hash_basis": "bytes"}
            _b0 = str(_shot0.get("beat"))
            _preapproved_by_beat[_b0] = \
                _preapproved_by_beat.get(_b0, 0) + 1
        _demo_assets = getattr(self, "_demo_assets", None) or {}
        for _idx, _asset in _demo_assets.items():
            _shot0 = next((x for x in shots
                           if int(x.get("index") or 0) == int(_idx)),
                          None)
            if _shot0 is None:
                continue
            _preapproved_shots[int(_idx)] = dict(_asset)
            _b0 = str(_shot0.get("beat"))
            # Demo substitui eventual Pipa do mesmo plano: contagem
            # por batida nao pode dobrar.
            if _preapproved_by_beat.get(_b0, 0) < sum(
                    1 for i in _preapproved_shots
                    if str(next((x.get("beat") for x in shots
                                 if int(x.get("index") or 0) == i),
                                "")) == _b0):
                _preapproved_by_beat[_b0] = sum(
                    1 for i in _preapproved_shots
                    if str(next((x.get("beat") for x in shots
                                 if int(x.get("index") or 0) == i),
                                "")) == _b0)
        if _preapproved_shots:
            self._emit(
                f"cenas Pipa pre-aprovadas: "
                f"{len(_preapproved_shots)} plano(s) sem rodada "
                "llava (vetagem so licenciado novo)")
        manifest_path = dyn_dir / "candidates.json"
        candidates_by_beat: Dict[str, List[Dict[str, Any]]] = {}
        beat_shots: Dict[str, List[Dict[str, Any]]] = {}
        for shot in shots:
            if shot.get("kind") == "licensed":
                beat_shots.setdefault(
                    str(shot.get("beat")), []).append(shot)

        def _relevant(candidate, beat):
            return any(
                candidate_relevance(candidate, shot)
                >= MIN_RELEVANCE_SCORE
                for shot in beat_shots.get(beat, []))

        def _relevant_count(pool, beat):
            return sum(1 for c in pool if _relevant(c, beat))

        cache_rejected_irrelevant = 0
        cache_rejected_blocked = 0
        cache_invalidated_version = 0
        search_vetoed_blocked = 0
        if manifest_path.is_file() and not manifest_path.is_symlink():
            cached = _loads(manifest_path.read_text(
                encoding="utf-8"), {})
            # Manifest de blocklist antiga/sem versao: invalida
            # inteiro e rebusca (asset sob regra antiga, ex. logo
            # realtor, nunca reaproveita).
            if isinstance(cached, dict) and \
                    cached.get("_blocklist_version") != \
                    BLOCKLIST_VERSION:
                cache_invalidated_version = sum(
                    len(v) for v in cached.values()
                    if isinstance(v, list))
                cached = {}
            if isinstance(cached, dict):
                # Cache não é confiável: revalida licença/URL como
                # candidato novo (manifest editado não injeta asset)
                # e relevância: cache com relevance 0 (hook da prova
                # 60s) nunca reusa — força rebusca dentro do teto.
                for k, v in cached.items():
                    if k.startswith("_") or not isinstance(v, list):
                        continue
                    kept = []
                    for c in v:
                        if not isinstance(c, dict) or \
                                validate_candidate(c) or not \
                                self._asset_url_allowed(str(
                                    c.get("download_url") or "")):
                            continue
                        if blocked_candidate_reason(c):
                            cache_rejected_blocked += 1
                            continue
                        if not _relevant(c, str(k)):
                            cache_rejected_irrelevant += 1
                            continue
                        kept.append(c)
                    candidates_by_beat[str(k)] = kept
        search_calls = 0
        transport = self._search_transport
        sources = []
        for source, key_env in (("pexels", "PEXELS_API_KEY"),
                                ("pixabay", "PIXABAY_API_KEY"),
                                ("coverr", "COVERR_API_KEY")):
            if transport is not None or os.getenv(key_env):
                sources.append(source)
        queries: Dict[str, List[str]] = {}
        for shot in shots:
            variants = queries.setdefault(str(shot.get("beat")), [])
            query = str(shot.get("query") or "")
            if query and query not in variants and len(variants) < 6:
                variants.append(query)
        for beat in beats:
            pool = candidates_by_beat.get(beat) or []
            # Folga p/ dedup/vetagem/foto-teto sem nova busca.
            # Hook: pool maior p/ fechar 5/5 aprovados em
            # rodadas sem baixar a regua (auditoria 25/12).
            _licensed_needed = max(
                0, needed[beat]
                - _preapproved_by_beat.get(beat, 0))
            want = _licensed_needed + (16 if beat == "hook"
                                       else 10)
            for asset_type in ("video", "image"):
             for query in queries.get(beat) or [""]:
                for source in sources:
                  if _relevant_count(pool, beat) >= want:
                      break
                  if search_calls >= \
                          self.pconfig.dynamic_search_max_calls:
                      break
                  if transport is None:
                      transport = default_search_transport(self.config)
                  search_calls += 1
                  self._emit(
                      f"busca licenciada {search_calls}/"
                      f"{self.pconfig.dynamic_search_max_calls} "
                      f"batida {beat} fonte {source} (vídeo primeiro)")
                  try:
                      found = transport(source, query,
                                        asset_type, 30) or []
                  except Exception as exc:
                      self._emit(
                          f"busca {source}/{beat} falhou "
                          f"({type(exc).__name__}); próxima fonte")
                      continue
                  seen = {f"{c.get('source')}:"
                          f"{c.get('source_asset_id')}" for c in pool}
                  for candidate in found:
                      if not isinstance(candidate, dict):
                          continue
                      key = (f"{candidate.get('source')}:"
                             f"{candidate.get('source_asset_id')}")
                      if key in seen or validate_candidate(candidate):
                          continue
                      if blocked_candidate_reason(candidate):
                          search_vetoed_blocked += 1
                          continue
                      if not self._asset_url_allowed(
                              str(candidate.get("download_url")
                                  or "")):
                          continue
                      seen.add(key)
                      pool.append(candidate)
            candidates_by_beat[beat] = pool
        if not manifest_path.is_symlink():
            # Manifest só com relevantes: cache nunca reusa cena
            # genérica; pool em memória mantém os demais p/ o
            # seletor declarar fallback gráfico quando faltar.
            manifest_path.write_text(json.dumps(
                {"_blocklist_version": BLOCKLIST_VERSION,
                 **{beat: [c for c in pool if _relevant(c, beat)]
                    for beat, pool in candidates_by_beat.items()}},
                ensure_ascii=False, indent=2, default=str),
                encoding="utf-8")
        if self._vision_provider is not None and \
                self.pconfig.dynamic_vision_max_calls > 0:
            self._emit(
                "vetagem visual Ollama LIGADA (P0.20): ate "
                f"{self.pconfig.dynamic_vision_max_calls} folha(s) "
                "em rodadas ate cobrir os planos/batida ou teto, "
                f"timeout {self.pconfig.dynamic_vision_timeout}s/"
                "batida — llava local pode levar minutos por "
                "batida; desligar so com "
                "OPP_DYNAMIC_VISION_VETTING=0")
        vetting = contact_sheet_vetting(
            candidates_by_beat, self._vision_provider,
            max_calls=self.pconfig.dynamic_vision_max_calls,
            progress=self._emit, needed_by_beat=needed,
            preapproved_by_beat=_preapproved_by_beat)
        rescue = {"research_calls": 0, "research_beats": [],
                  "vetting_relaxed_beats": [],
                  "theme_relaxed_shots": 0}

        def _select(vetted, photo_cap_override=None):
            if vetted is None and self._vision_provider is not None \
                    and self.pconfig.dynamic_vision_max_calls > 0:
                vetted = {}  # vetagem ligada sem aprovado: nada entra
            return select_shot_candidates(
                shots, candidates_by_beat, vetted_ids=vetted,
                excluded_ids=vetting.get("rejected_ids"),
                photo_cap_override=photo_cap_override,
                preapproved_shots=_preapproved_shots,
                vetting_evidence=vetting.get("candidate_evidence"))

        def _vet_rescue(new_by_beat, fallback_by_beat=None):
            new_by_beat = {b: c for b, c in new_by_beat.items() if c}
            if not new_by_beat:
                return
            enabled = (self._vision_provider is not None and
                       self.pconfig.dynamic_vision_max_calls > 0)
            if not enabled:
                rescue.setdefault("research_unvetted_ids", []).extend(
                    f"{c.get('source')}:{c.get('source_asset_id')}"
                    for cs in new_by_beat.values() for c in cs)
                return
            remaining = (self.pconfig.dynamic_vision_max_calls
                         - int(vetting.get("calls_used") or 0))
            _approved_now = vetting.get("approved_ids") or {}
            # Review #62: batida ja coberta (Pipa/aprovados)
            # nao veta resgate a toa nem vira partial.
            _deficit = rescue_deficit(
                {b: needed.get(b, 1) for b in new_by_beat},
                _preapproved_by_beat, _approved_now,
                fallback_by_beat or {})
            new_by_beat = {b: c for b, c in new_by_beat.items()
                           if _deficit.get(b, 0) > 0}
            if not new_by_beat:
                return
            _deficit = {b: _deficit[b] for b in new_by_beat}
            excluded = merge_rescue_vetting(
                vetting, new_by_beat, self._vision_provider,
                remaining_calls=remaining, progress=self._emit,
                needed_by_beat=_deficit)
            rescue["research_unvetted_excluded_ids"] = sorted(set(
                rescue.get("research_unvetted_excluded_ids") or [])
                | set(excluded))

        def _fallbacks(sel):
            return [x for x in sel
                    if x.get("relevance_fallback_graphic")]

        def _budget(sel):
            planned = sum(
                1 for x in sel if x.get("kind") == "graphic"
                and not x.get("relevance_fallback_graphic"))
            return graphic_fallback_budget(len(sel), planned)

        def _diagnostic(sel, miss):
            approved = vetting.get("approved_ids")
            return {
                "search_calls_used": search_calls,
                "search_max_calls":
                    self.pconfig.dynamic_search_max_calls,
                "sources_with_key": sources,
                "cache_rejected_irrelevant":
                    cache_rejected_irrelevant,
                "cache_rejected_blocked": cache_rejected_blocked,
            "cache_invalidated_version":
                    cache_invalidated_version,
                "search_vetoed_blocked": search_vetoed_blocked,
                "vision_vetting": {
                    k: v for k, v in vetting.items()
                    if k != "approved_ids"},
                "rescue": rescue,
                "graphic_fallbacks": len(_fallbacks(sel)),
                "graphic_fallback_budget": _budget(sel),
                "missing": miss,
                "missing_shots": [{
                    "index": x.get("index"), "beat": x.get("beat"),
                    "query": x.get("query"),
                    "relevance_score": x.get("relevance_score"),
                    "metadata_relevance_score": x.get(
                        "metadata_relevance_score"),
                    "evidence_relevance_score": x.get(
                        "evidence_relevance_score"),
                    "selected_candidate_id": (
                        f"{(x.get('selected_asset') or {}).get('source')}:"
                        f"{(x.get('selected_asset') or {}).get('source_asset_id')}"
                        if x.get("selected_asset") else None),
                    "candidates_in_beat": len(
                        candidates_by_beat.get(
                            str(x.get("beat"))) or []),
                    "vetting_approved_in_beat": (
                        None if not isinstance(approved, dict)
                        else len(approved.get(
                            str(x.get("beat"))) or set())),
                    "fallback_reason": x.get("fallback_reason"),
                } for x in sel
                    if x.get("relevance_fallback_graphic")],
                "shots": [{
                    "index": x.get("index"), "beat": x.get("beat"),
                    "query": x.get("query"), "kind": x.get("kind"),
                    "relevance_score": x.get("relevance_score"),
                    "asset_type": (x.get("selected_asset")
                                   or {}).get("asset_type"),
                    "motion": x.get("motion"),
                    "hook_overlay_burned": bool(
                        x.get("hook_overlay_burned")),
                    "mix_role": x.get("mix_role"),
                    "camera_motion": x.get("camera_motion"),
                    "scene_request_status": x.get(
                        "scene_request_status"),
                    "provenance": x.get("provenance"),
                    "visual_theme": x.get("visual_theme"),
                    "theme_relaxed": bool(x.get("theme_relaxed")),
                    "relevance_fallback_graphic": bool(
                        x.get("relevance_fallback_graphic")),
                    "fallback_reason": x.get("fallback_reason"),
                    "blocklist_vetoes": int(
                        x.get("blocklist_vetoes") or 0),
                    "candidates_in_beat": len(
                        candidates_by_beat.get(
                            str(x.get("beat"))) or []),
                    "relevant_in_beat": _relevant_count(
                        candidates_by_beat.get(
                            str(x.get("beat"))) or [],
                        str(x.get("beat"))),
                    "vetting_approved_in_beat": (
                        None if not isinstance(approved, dict)
                        else len(approved.get(
                            str(x.get("beat"))) or set())),
                } for x in sel]}

        selected, missing = _select(vetting.get("approved_ids"))
        # Resgate antes de bloquear (prova 60s 2026-12-16): a
        # vetagem llava aprovou poucos por batida e 4/9 planos
        # viraram fallback grafico, acima do teto de 1 da prova.
        # 1) Rebusca com queries variantes das batidas afetadas,
        #    dentro do teto de busca; candidato novo relevante
        #    entra como nao vetado registrado, nao bloqueia.
        if len(_fallbacks(selected)) > _budget(selected) or missing:
            affected = sorted({
                str(x.get("beat")) for x in _fallbacks(selected)})
            extra_queries = LEAD_RESCUE_QUERIES
            generic_extra = LEAD_GENERIC_QUERIES
            _rescue_new = {}
            for beat in affected:
                pool = candidates_by_beat.get(beat) or []
                _shot_queries = [
                    str(x.get("query")) for x in _fallbacks(selected)
                    if str(x.get("beat")) == beat and x.get("query")]
                variants = [q for q in
                            _shot_queries + (extra_queries.get(beat)
                             or generic_extra)
                            if q not in (queries.get(beat) or [])]
                for query in variants:
                    for source in sources:
                        if search_calls >= \
                                self.pconfig.dynamic_search_max_calls:
                            break
                        if transport is None:
                            transport = default_search_transport(
                                self.config)
                        search_calls += 1
                        rescue["research_calls"] += 1
                        if query not in queries.setdefault(beat, []):
                            queries[beat].append(query)
                        if beat not in rescue["research_beats"]:
                            rescue["research_beats"].append(beat)
                        self._emit(
                            f"rebusca de resgate {search_calls}/"
                            f"{self.pconfig.dynamic_search_max_calls} "
                            f"batida {beat} fonte {source}: {query}")
                        try:
                            found = transport(
                                source, query, "video", 30) or []
                        except Exception as exc:
                            self._emit(
                                f"rebusca {source}/{beat} falhou "
                                f"({type(exc).__name__})")
                            continue
                        seen = {f"{c.get('source')}:"
                                f"{c.get('source_asset_id')}"
                                for c in pool}
                        for candidate in found:
                            if not isinstance(candidate, dict):
                                continue
                            key = (f"{candidate.get('source')}:"
                                   f"{candidate.get('source_asset_id')}")
                            if key in seen or validate_candidate(
                                    candidate):
                                continue
                            if any(key in (v or set()) for v in
                                   (vetting.get("rejected_ids")
                                    or {}).values()):
                                continue
                            if blocked_candidate_reason(candidate):
                                search_vetoed_blocked += 1
                                continue
                            if not self._asset_url_allowed(str(
                                    candidate.get("download_url")
                                    or "")):
                                continue
                            seen.add(key)
                            pool.append(candidate)
                            # Metadado fraco nao exclui da vetagem:
                            # evidencia visual compativel decide.
                            _rescue_new.setdefault(
                                beat, []).append(candidate)
                candidates_by_beat[beat] = pool
            if rescue["research_calls"]:
                _fb = {}
                for x in _fallbacks(selected):
                    _fb[str(x.get("beat"))] = _fb.get(
                        str(x.get("beat")), 0) + 1
                _vet_rescue(_rescue_new, fallback_by_beat=_fb)
                selected, missing = _select(
                    vetting.get("approved_ids"))
        # 1b) Aprovado suficiente p/ planos ainda pode nao servir
        # a query de cada plano (fallback grafico acima do teto):
        # rodadas seguintes de vetagem no pool existente, previews
        # novos, ate a selecao caber no teto ou o teto de folhas
        # acabar. Sem baixar piso/blocklist nem reusar rejeitado.
        while (len(_fallbacks(selected)) > _budget(selected)
               or missing) and self._vision_provider is not None \
                and int(vetting.get("calls_used") or 0) < \
                self.pconfig.dynamic_vision_max_calls:
            _affected = sorted({
                str(x.get("beat")) for x in _fallbacks(selected)})
            if not _affected:
                _affected = sorted({
                    str(x.get("beat")) for x in selected
                    if x.get("kind") == "licensed"})
            _shown = vetting.get("shown_by_beat") or {}
            _approved_now = vetting.get("approved_ids") or {}
            _rejected_now = vetting.get("rejected_ids") or {}
            _more = {}
            for _beat in _affected:
                _skip = (set(_shown.get(_beat) or [])
                         | set(_approved_now.get(_beat) or set())
                         | set(_rejected_now.get(_beat) or []))
                _fresh = [c for c in
                          candidates_by_beat.get(_beat) or []
                          if f"{c.get('source')}:"
                          f"{c.get('source_asset_id')}" not in _skip]
                if _fresh:
                    _more[_beat] = _fresh
            if not _more:
                break
            _before = sum(len(v or set()) for v in
                          _approved_now.values())
            rescue["vetting_extra_rounds"] = int(
                rescue.get("vetting_extra_rounds") or 0) + 1
            _fb = {}
            for x in _fallbacks(selected):
                _fb[str(x.get("beat"))] = _fb.get(
                    str(x.get("beat")), 0) + 1
            _vet_rescue(_more, fallback_by_beat=_fb)
            selected, missing = _select(vetting.get("approved_ids"))
            _after = sum(len(v or set()) for v in
                         (vetting.get("approved_ids") or {}).values())
            if _after <= _before:
                break
        # 2) Sem relaxamento: vetagem ligada, nao vetado nunca
        #    entra por relevancia (mascara 25/12). Falta vira
        #    grafico declarado dentro do teto ou bloqueio honesto.
        # 3) Resgate video-primeiro (bloqueio 2026-12-19 fotos
        #    5/10): foto real selecionada dispara rebusca de
        #    VIDEO nas batidas afetadas dentro do teto de busca
        #    e re-selecao com teto de foto menor. Rejeitado/
        #    bloqueado nunca volta; candidato novo entra nao
        #    vetado registrado (parcial honesto). Sem video,
        #    mantem a selecao anterior e o gate decide.
        def _photo_count(sel):
            return sum(
                1 for x in sel if x.get("kind") == "licensed"
                and (x.get("selected_asset") or {}).get(
                    "asset_type") == "image")
        rescue["photos_before_rescue"] = _photo_count(selected)
        _licensed_sel = sum(1 for x in selected
                            if x.get("kind") == "licensed")
        # So resgata acima do teto do gate: foto dentro do teto
        # nao gasta busca nem marca vetagem parcial (bloquearia
        # o render longo sem necessidade).
        if _licensed_sel and _photo_count(selected) / \
                _licensed_sel > PHOTO_MAX_RATIO and sources and \
                search_calls < \
                self.pconfig.dynamic_search_max_calls:
            photo_beats = sorted({
                str(x.get("beat")) for x in selected
                if x.get("kind") == "licensed"
                and (x.get("selected_asset") or {}).get(
                    "asset_type") == "image"})
            extra_queries = LEAD_RESCUE_QUERIES
            generic_extra = LEAD_GENERIC_QUERIES
            _photo_new = {}
            for beat in photo_beats:
                pool = candidates_by_beat.get(beat) or []
                variants = [q for q in
                            (extra_queries.get(beat)
                             or generic_extra)
                            if q not in (queries.get(beat) or [])]
                for query in variants:
                    for source in sources:
                        if search_calls >= \
                                self.pconfig.dynamic_search_max_calls:
                            break
                        if transport is None:
                            transport = default_search_transport(
                                self.config)
                        search_calls += 1
                        rescue["research_calls"] += 1
                        if query not in queries.setdefault(beat, []):
                            queries[beat].append(query)
                        rescue.setdefault(
                            "photo_research_beats", [])
                        if beat not in rescue["photo_research_beats"]:
                            rescue["photo_research_beats"].append(beat)
                        self._emit(
                            f"rebusca video-primeiro {search_calls}/"
                            f"{self.pconfig.dynamic_search_max_calls} "
                            f"batida {beat} fonte {source}: {query}")
                        try:
                            found = transport(
                                source, query, "video", 30) or []
                        except Exception as exc:
                            self._emit(
                                f"rebusca {source}/{beat} falhou "
                                f"({type(exc).__name__})")
                            continue
                        seen = {f"{c.get('source')}:"
                                f"{c.get('source_asset_id')}"
                                for c in pool}
                        for candidate in found:
                            if not isinstance(candidate, dict) or \
                                    candidate.get("asset_type") != \
                                    "video":
                                continue
                            key = (f"{candidate.get('source')}:"
                                   f"{candidate.get('source_asset_id')}")
                            if key in seen or validate_candidate(
                                    candidate):
                                continue
                            if any(key in (v or set()) for v in
                                   (vetting.get("rejected_ids")
                                    or {}).values()):
                                continue
                            if blocked_candidate_reason(candidate):
                                search_vetoed_blocked += 1
                                continue
                            if not self._asset_url_allowed(str(
                                    candidate.get("download_url")
                                    or "")):
                                continue
                            seen.add(key)
                            pool.append(candidate)
                            if _relevant(candidate, beat):
                                _photo_new.setdefault(
                                    beat, []).append(candidate)
                candidates_by_beat[beat] = pool
            _vet_rescue(_photo_new)
            # Tenta zerar foto; aceita so se nao piorar fallback/
            # falta e reduzir foto de verdade.
            for cap_try in (0, _photo_count(selected) - 1):
                if cap_try < 0:
                    continue
                trial, trial_missing = _select(
                    vetting.get("approved_ids"),
                    photo_cap_override=cap_try)
                if _photo_count(trial) < _photo_count(selected) \
                        and len(_fallbacks(trial)) <= \
                        len(_fallbacks(selected)) \
                        and len(trial_missing) <= len(missing):
                    selected, missing = trial, trial_missing
                    break
            _unvetted = set(rescue.get(
                "research_unvetted_excluded_ids") or [])
            _used_unvetted = sorted(
                f"{(x.get('selected_asset') or {}).get('source')}:"
                f"{(x.get('selected_asset') or {}).get('source_asset_id')}"
                for x in selected
                if f"{(x.get('selected_asset') or {}).get('source')}:"
                f"{(x.get('selected_asset') or {}).get('source_asset_id')}"
                in _unvetted)
            rescue["research_unvetted_used_ids"] = _used_unvetted
            if _used_unvetted:
                vetting["status"] = "partial"
                vetting.setdefault("errors", []).append(
                    "candidatos de resgate video sem vetagem "
                    "visual selecionados: "
                    + ", ".join(_used_unvetted[:10])
                    + " (selecao por relevancia/licenca)")
            elif _unvetted and isinstance(
                    vetting.get("approved_ids"), dict):
                # Nao selecionado nao consta como aprovado.
                for _beat in vetting["approved_ids"]:
                    vetting["approved_ids"][_beat] = {
                        k for k in vetting["approved_ids"][_beat]
                        if k not in _unvetted}
        rescue["photos_after_rescue"] = _photo_count(selected)
        rescue["theme_relaxed_shots"] = sum(
            1 for x in selected if x.get("theme_relaxed"))
        graphic_fallbacks = _fallbacks(selected)
        if len(graphic_fallbacks) > _budget(selected):
            raise OpportunityBlocked(
                "relevância insuficiente: "
                f"{len(graphic_fallbacks)}/{len(selected)} planos "
                "sem candidato licenciado relevante p/ a narração "
                f"(piso {MIN_RELEVANCE_SCORE:.0f}); recusa honesta "
                "em vez de vídeo cheio de gráfico/cena genérica — "
                "diagnóstico por plano no --output-file",
                diagnostic=_diagnostic(selected, missing))
        if missing:
            raise OpportunityBlocked(
                "cenas dinâmicas insuficientes sem repetir asset: "
                + "; ".join(missing[:5])
                + f" (buscas usadas {search_calls}/"
                f"{self.pconfig.dynamic_search_max_calls}; fontes "
                "com chave: "
                + (", ".join(sources) if sources else
                   "nenhuma (carregue PEXELS_API_KEY/"
                   "PIXABAY_API_KEY na sessão)")
                + "; nenhuma cena repetida/sem licença foi usada; "
                "diagnóstico por plano no --output-file)",
                diagnostic=_diagnostic(selected, missing))
        self._dynamic_rescue = rescue
        materialized = []
        downloaded_hashes: Dict[str, int] = {}
        for shot in selected:
            index = int(shot.get("index") or 0)
            if shot.get("kind") == "graphic":
                path = dyn_dir / f"shot_{index:03d}_graphic.jpg"
                if path.is_symlink():
                    raise OpportunityBlocked(
                        f"plano {index}: gráfico é symlink; recusado")
                # Grafico integrado (P0.20): lower-third sobre o
                # still da cena licenciada vizinha; cartao cheio so
                # sem cena vizinha utilizavel. Sempre regrava p/
                # nunca reusar card antigo fora do idioma.
                _overlay_base = None
                for _prev in reversed(materialized):
                    if _prev.get("kind") in ("licensed",) and \
                            not _prev.get("hook_overlay_burned") and \
                            _prev.get("local_asset_path"):
                        _overlay_base = self._thumbnail_still(
                            str(_prev["local_asset_path"]))
                        if _overlay_base is not None:
                            # Achou a cena vizinha: para de
                            # procurar. Este break e do loop
                            # _prev — fora dele encerrava a
                            # materializacao inteira no 1o
                            # grafico (prova 30/12: 3/15).
                            break
                _excerpt = str(shot.get("narration_excerpt")
                               or "").strip()
                _gtext = (motion_graphic_text(shot, language_code)
                          if shot.get("graphic_style")
                          == "motion_numbers"
                          else str(shot.get("on_screen_text")
                                   or card_keywords(_excerpt)
                                   or "APPLY IT"))
                # End-card sempre cartao cheio dedicado: overlay
                # sobre cena licenciada poria o QR grande sobre
                # cena comum (review #86).
                if _overlay_base is not None and \
                        shot.get("graphic_style") != "end_card":
                    path.write_bytes(render_graphic_overlay(
                        _overlay_base, _gtext,
                        graphic_subtitle(shot, language_code),
                        seed=index,
                        style=str(shot.get("graphic_style") or "")))
                    shot["camera_motion"] = "static_text"
                    shot["motion"] = "static_text"
                else:
                    # Layout variado por capitulo + corpo da
                    # narracao no card (nunca mesmo card escuro
                    # so com titulo repetido).
                    path.write_bytes(render_graphic_card(
                        _gtext,
                        graphic_subtitle(shot, language_code),
                        seed=index,
                        style=str(shot.get("graphic_style") or ""),
                        body="",  # PVC: sem narration_excerpt no card
                        language_code=language_code))
                    shot["camera_motion"] = "static_text"
                    shot["motion"] = "static_text"
                sha = _sha256_file(path)
                asset = {"source": "local_graphic",
                         "source_asset_id": f"graphic-{index}",
                         "asset_type": "image", "license": "local",
                         "page_url": None, "download_url": None,
                         "sha256": sha, "hash_basis": "bytes"}
                origin = "local_graphic"
            elif shot.get("pipa_preapproved"):
                asset = dict(shot.get("selected_asset") or {})
                path = Path(str(asset.get("local_path") or ""))
                if not path.is_file() or path.is_symlink():
                    raise OpportunityBlocked(
                        f"plano {index}: cena Pipa pre-aprovada "
                        "ausente/symlink; recusado")
                sha = _sha256_file(path)
                if asset.get("sha256") and \
                        asset["sha256"] != sha:
                    raise OpportunityBlocked(
                        f"plano {index}: demo real divergiu do "
                        "sha256 validado; recusado")
                asset = {**asset, "sha256": sha}
                origin = (asset.get("source")
                          if asset.get("source") == "demo_real"
                          else SCENE_PROVENANCE)
                shot["provenance"] = origin
            else:
                asset = dict(shot.get("selected_asset") or {})
                asset_type = str(asset.get("asset_type") or "video")
                ext = ".mp4" if asset_type == "video" else ".jpg"
                suffix = Path(urlparse(str(
                    asset.get("download_url") or "")).path
                    ).suffix.lower()
                if suffix in (".mp4", ".mov", ".webm", ".jpg",
                              ".jpeg", ".png", ".webp"):
                    ext = suffix
                path = dyn_dir / f"shot_{index:03d}{ext}"
                sidecar = dyn_dir / f"shot_{index:03d}.json"
                record = _loads(sidecar.read_text(encoding="utf-8")
                                if sidecar.is_file() else None, {})
                if path.is_file() and not path.is_symlink() and \
                        record.get("source_asset_id") == \
                        asset.get("source_asset_id") and \
                        record.get("downloaded_sha256") == \
                        _sha256_file(path):
                    origin = "cache"
                    sha = record["downloaded_sha256"]
                else:
                    if self._budget_exceeded():
                        raise OpportunityBlocked(
                            "orçamento de tempo antes de baixar o "
                            f"plano {index}; rode de novo p/ retomar "
                            "sem regastar busca/planos já baixados")
                    data = self._download_asset(
                        str(asset.get("download_url") or ""),
                        asset_type)
                    if path.is_symlink() or sidecar.is_symlink():
                        raise OpportunityBlocked(
                            f"plano {index}: destino/sidecar é "
                            "symlink; recusado")
                    tmp = dyn_dir / f".shot_{index:03d}.tmp-{uuid4().hex}"
                    tmp.write_bytes(data)
                    os.replace(tmp, path)
                    sha = _sha256_bytes(data)
                    sidecar.write_text(json.dumps({
                        "file": path.name,
                        "downloaded_sha256": sha,
                        "source_asset_id":
                            asset.get("source_asset_id"),
                        "source": asset.get("source")},
                        ensure_ascii=False, indent=2),
                        encoding="utf-8")
                    origin = "download_url"
                asset = {**asset, "sha256": asset.get("sha256")
                         or sha}
            if hook_overlay_allowed(shot):
                still = self._thumbnail_still(str(path))
                if still is not None:
                    hook_path = dyn_dir / \
                        f"shot_{index:03d}_hook.jpg"
                    if hook_path.is_symlink():
                        raise OpportunityBlocked(
                            f"plano {index}: hook overlay e "
                            "symlink; recusado")
                    hook_path.write_bytes(render_hook_overlay(
                        still, str(shot["on_screen_text"]),
                        str(shot.get("on_screen_disclosure") or "")))
                    path = hook_path
                    sha = _sha256_file(path)
                    asset = {**asset, "asset_type": "image",
                             "sha256": sha}
                    shot["hook_overlay_burned"] = True
                    shot["motion"] = "ken_burns_strong"
                    origin = "hook_overlay"
            _demo_segment = (
                asset.get("source") == "demo_real"
                and shot.get("demo_segment_offset_seconds")
                is not None)
            if sha in downloaded_hashes and not _demo_segment:
                raise OpportunityBlocked(
                    f"plano {index}: arquivo idêntico ao plano "
                    f"{downloaded_hashes[sha]} (dedup SHA256); "
                    "produção recusada sem repetir cena")
            if not _demo_segment:
                downloaded_hashes[sha] = index
            materialized.append({
                **shot, "local_asset_path": str(path),
                "asset_origin": origin,
                "downloaded_sha256": sha,
                "selected_asset": {
                    k: asset.get(k) for k in (
                        "source", "source_asset_id", "asset_type",
                        "page_url", "download_url", "license",
                        "license_url", "author", "attribution",
                        "attribution_required", "width", "height",
                        "sha256", "hash_basis",
                        # Demo real: sem estes campos o crop do
                        # banner se perdia na materializacao e a
                        # barrinha voltava no render (prova 21:26).
                        "crop_top_ratio",
                        "demo_segment_offset_seconds", "demo_kind",
                        "demo_provenance", "demo_zoom")}})
        # Contrato scene-requests (Pipa Gemini web): grava pedido
        # por plano; cena ultra realista ja gerada tem prioridade
        # sobre banco licenciado. Ausente: fallback atual, prova
        # nao bloqueia. Longo segue fail-closed na vetagem.
        _brief = opp.get("brief") or {}
        # Mix anti-monotonia: designa 1-2 Veo destaque + 1 imagem
        # gerada; resto licenciado/grafico. Camera variada por
        # plano (Ken Burns ciclico nas imagens licenciadas).
        _mix_plan = plan_scene_mix(materialized)
        for m in materialized:
            _role = _mix_plan.get(int(m.get("index") or 0), {})
            m["mix_role"] = ("demo" if m.get("kind") == "demo"
                             else _role.get("mix_role",
                                            "licensed"))
            m["camera_motion"] = _role.get("camera_motion", "cut")
            if m.get("hook_overlay_burned"):
                # Still do hook: motion real de render e Ken
                # Burns forte; mix nao sobrescreve (quebrava a
                # isencao do gate: fotos 6/10 na prova mix).
                m["motion"] = "ken_burns_strong"
            elif m["mix_role"] == "licensed" and \
                    (m.get("selected_asset") or {}).get(
                        "asset_type") == "image":
                m["motion"] = m["camera_motion"]
        _scene_req = write_scene_requests(
            production_dir,
            title=str(opp.get("title_final")
                      or opp.get("title_suggested") or ""),
            theme=str(_brief.get("theme") or _brief.get("angle")
                      or ""),
            shots=materialized,
            intents={str(m.get("beat")): beat_visual_intent(
                str(m.get("beat"))) for m in materialized},
            video_job_id=opp.get("id"))
        self._scene_requests = _scene_req
        _pipa_shas = {}
        for m in materialized:
            if m.get("kind") == "demo" or (
                    m.get("selected_asset") or {}).get(
                    "source") == "demo_real":
                continue
            _found = _scene_req["fulfilled"].get(
                int(m.get("index") or 0))
            if not _found:
                continue
            _path = Path(_found["path"])
            _sha = _sha256_file(_path)
            if _sha in _pipa_shas:
                raise OpportunityBlocked(
                    f"plano {m.get('index')}: cena Pipa identica "
                    f"ao plano {_pipa_shas[_sha]} (dedup SHA256)")
            _pipa_shas[_sha] = m.get("index")
            if hook_overlay_allowed(m) and \
                    _found["asset_type"] == "image":
                _still = self._thumbnail_still(str(_path))
                if _still is not None:
                    _hook = dyn_dir / (
                        f"shot_{int(m.get('index') or 0):03d}"
                        "_pipa_hook.jpg")
                    if _hook.is_symlink():
                        raise OpportunityBlocked(
                            "hook Pipa e symlink; recusado")
                    _hook.write_bytes(render_hook_overlay(
                        _still, str(m["on_screen_text"]),
                        str(m.get("on_screen_disclosure") or "")))
                    _path, _sha = _hook, _sha256_file(_hook)
                    m["hook_overlay_burned"] = True
                else:
                    # Sem still p/ queimar texto: nao herda flag
                    # do asset licenciado substituido.
                    m["hook_overlay_burned"] = False
            elif str(m.get("beat") or "") == "hook":
                m["hook_overlay_burned"] = False
            m["local_asset_path"] = str(_path)
            m["downloaded_sha256"] = _sha
            m["asset_origin"] = SCENE_PROVENANCE
            m["provenance"] = SCENE_PROVENANCE
            m["motion"] = (m.get("camera_motion")
                           if _found["asset_type"] == "image"
                           else m.get("motion"))
            if m.get("hook_overlay_burned"):
                m["motion"] = "ken_burns_strong"
            m["selected_asset"] = {
                "source": SCENE_PROVENANCE,
                "source_asset_id": (
                    f"pipa-scene-{m.get('beat')}-{m.get('index')}"),
                "asset_type": _found["asset_type"],
                "page_url": None, "download_url": None,
                "license": "generated_pipa_gemini_web",
                "license_url": None, "author": "Pipa (Gemini web)",
                "attribution": None, "attribution_required": False,
                "width": _found.get("width"),
                "height": _found.get("height"),
                "sha256": _sha, "hash_basis": "bytes"}
        # JPG estatico = static_fallback declarado, pedido de
        # VIDEO segue pending. So usa se o asset licenciado nao
        # for video (video licenciado tem movimento real e
        # vence still); nunca substitui video por foto.
        _static_used = 0
        for m in materialized:
            if m.get("kind") == "demo" or (
                    m.get("selected_asset") or {}).get(
                    "source") == "demo_real":
                continue
            _fb = (_scene_req.get("static_fallback") or {}).get(
                int(m.get("index") or 0))
            if not _fb:
                continue
            m["scene_request_status"] = "pending_pipa"
            m["static_fallback_available"] = True
            if (m.get("selected_asset") or {}).get(
                    "asset_type") == "video":
                continue
            _path = Path(_fb["path"])
            _sha = _sha256_file(_path)
            if _sha in _pipa_shas:
                continue
            _pipa_shas[_sha] = m.get("index")
            # Hook: queima o texto sobre o jpg (mesmo caminho da
            # cena cumprida) ou zera a flag herdada do asset
            # licenciado substituido; sem isso o plano perde o
            # STOP WASTING/7 WAYS e o gate isenta foto sem texto.
            if str(m.get("beat") or "") == "hook":
                m["hook_overlay_burned"] = False
                if hook_overlay_allowed(m):
                    _still = self._thumbnail_still(str(_path))
                    if _still is not None:
                        _hook = dyn_dir / (
                            f"shot_{int(m.get('index') or 0):03d}"
                            "_pipa_hook.jpg")
                        if _hook.is_symlink():
                            raise OpportunityBlocked(
                                "hook Pipa e symlink; recusado")
                        _hook.write_bytes(render_hook_overlay(
                            _still, str(m["on_screen_text"]),
                            str(m.get("on_screen_disclosure") or "")))
                        _path, _sha = _hook, _sha256_file(_hook)
                        m["hook_overlay_burned"] = True
            m["local_asset_path"] = str(_path)
            m["downloaded_sha256"] = _sha
            m["asset_origin"] = SCENE_PROVENANCE
            m["provenance"] = SCENE_PROVENANCE
            m["motion"] = m.get("camera_motion") or "ken_burns_zoom_in"
            if m.get("hook_overlay_burned"):
                m["motion"] = "ken_burns_strong"
            m["static_fallback"] = True
            m["selected_asset"] = {
                "source": SCENE_PROVENANCE,
                "source_asset_id": (
                    f"pipa-scene-{m.get('beat')}-{m.get('index')}"),
                "asset_type": "image", "page_url": None,
                "download_url": None,
                "license": "generated_pipa_gemini_web",
                "license_url": None, "author": "Pipa (Gemini web)",
                "attribution": None, "attribution_required": False,
                "width": _fb.get("width"), "height": _fb.get("height"),
                "sha256": _sha, "hash_basis": "bytes"}
            _static_used += 1
        for m in materialized:
            if m.get("mix_role") in ("generated_video",
                                     "generated_image") and \
                    int(m.get("index") or 0) not in \
                    _scene_req["fulfilled"]:
                m["scene_request_status"] = "pending_pipa"
        _scene_req["static_fallback_used"] = _static_used
        if _scene_req["fulfilled_count"] or _scene_req["pending_count"]:
            self._emit(
                f"mix anti-monotonia {_scene_req.get('mix_counts')}: "
                f"{_scene_req.get('video_count', 0)} Veo gerado(s), "
                f"{_scene_req.get('image_count', 0)} imagem(ns) "
                f"gerada(s), {_static_used} static_fallback jpg, "
                f"{_scene_req['pending_count']} pedido(s) pendente(s) "
                "no scene-requests (resto licenciado/grafico)")
        if vetting.get("status") != "ok":
            _pb = list(vetting.get("problem_beats") or [])
            _beats = sorted({str(m.get("beat")) for m in materialized
                             if m.get("beat")})
            for _b in vetting.get("not_vetted_beats") or []:
                if not any(x.get("beat") == _b for x in _pb):
                    _pb.append({"beat": _b, "status": "NOT_VETTED",
                                "kind": "not_vetted",
                                "detail": "batida sem vetagem "
                                          "completa"})
            if not _pb:
                _detail = "; ".join(
                    str(e) for e in vetting.get("errors") or [])[:300] \
                    or "evidencia de vetagem incompleta"
                _pb = [{"beat": _b, "status": "PARTIAL",
                        "kind": "incomplete_evidence",
                        "detail": _detail} for _b in _beats]
            vetting["problem_beats"] = _pb
            vetting["long_production_auto_approval_blocked"] = True
        if len(materialized) != len(shots):
            # Nunca encolher silenciosamente (prova 30/12:
            # 15 planos -> 3 licensed, demo sumiu).
            raise OpportunityBlocked(
                f"materializacao incompleta: {len(materialized)}"
                f"/{len(shots)} planos; recusado sem render",
                diagnostic={"materialized_shots": len(materialized),
                            "planned_shots": len(shots)})
        gate = rhythm_gate(materialized)
        self._dynamic_info = {
            "format": MANUAL_FORMAT, "shots": len(materialized),
            "relevance_floor": MIN_RELEVANCE_SCORE,
            "cache_rejected_irrelevant": cache_rejected_irrelevant,
            "cache_rejected_blocked": cache_rejected_blocked,
            "search_vetoed_blocked": search_vetoed_blocked,
            "blocklist_vetoes": sum(
                int(m.get("blocklist_vetoes") or 0)
                for m in materialized),
            "graphic_fallbacks": len(graphic_fallbacks),
            "rescue": getattr(self, "_dynamic_rescue", {}),
            "relevance_by_shot": [{
                "index": m.get("index"), "beat": m.get("beat"),
                "query": m.get("query"), "kind": m.get("kind"),
                "relevance_score": m.get("relevance_score"),
                "relevance_fallback_graphic": bool(
                    m.get("relevance_fallback_graphic")),
                "blocklist_vetoes": int(
                    m.get("blocklist_vetoes") or 0),
                "asset_origin": m.get("asset_origin")}
                for m in materialized],
            "search_calls_used": search_calls,
            "search_max_calls":
                self.pconfig.dynamic_search_max_calls,
            "vision_vetting": {
                k: v for k, v in vetting.items()
                if k != "approved_ids"},
            "visual_theme_counts": {
                theme: sum(1 for m in materialized
                           if m.get("visual_theme") == theme)
                for theme in sorted({
                    str(m.get("visual_theme"))
                    for m in materialized
                    if m.get("visual_theme")})},
            "scene_narration_map": [{
                "index": m.get("index"), "beat": m.get("beat"),
                "start_seconds": m.get("start_seconds"),
                "duration_seconds": m.get("duration_seconds"),
                "narration_excerpt": m.get("narration_excerpt"),
                "query": m.get("query"), "kind": m.get("kind"),
                "visual_theme": m.get("visual_theme"),
                "theme_relaxed": bool(m.get("theme_relaxed")),
                "graphic_style": m.get("graphic_style"),
                "relevance_score": m.get("relevance_score"),
                "asset_type": (m.get("selected_asset") or {})
                    .get("asset_type"),
                "static_fallback": bool(m.get("static_fallback")),
                "mix_role": m.get("mix_role"),
                "camera_motion": m.get("camera_motion"),
                "scene_request_status": m.get(
                    "scene_request_status"),
                "asset": {
                    k: (m.get("selected_asset") or {}).get(k)
                    for k in ("source", "source_asset_id",
                              "license", "page_url")},
                "vision_vetting_approved": (
                    None if not isinstance(
                        vetting.get("approved_ids"), dict)
                    else (
                        f"{(m.get('selected_asset') or {}).get('source')}"
                        f":{(m.get('selected_asset') or {}).get('source_asset_id')}"
                        in (vetting["approved_ids"].get(
                            str(m.get("beat"))) or set())))}
                for m in materialized],
            "scene_requests": {k: _scene_req.get(k) for k in (
                "status", "pending_count", "fulfilled_count",
                "video_count", "image_count", "mix_counts",
                "static_fallback_count",
                "static_fallback_used",
                "request_json", "request_md")},
            "rhythm_gate": gate}
        if not gate["ok"]:
            raise OpportunityBlocked(
                "gate de ritmo reprovou antes do render: "
                + "; ".join(gate["reasons"])
                + " — diagnostico por plano no --output-file",
                diagnostic={**_diagnostic(materialized, missing),
                            "rhythm_gate": gate})
        self._emit(
            f"cenas dinâmicas prontas: {len(materialized)} planos "
            f"únicos, corte 5-8s, gate de ritmo ok "
            f"(mix {gate.get('mix_counts')}, "
            f"video_scenes {gate.get('video_scenes', 0)}, "
            f"static_scenes {gate.get('static_scenes', 0)}, "
            f"fotos {gate['photos']}/{gate['licensed']}, "
            f"gráficos {gate['graphics']})")
        return materialized


    def _write_contact_sheet(self, production_dir, materialized,
                             proof=False):
        """Contact sheet da prova (homologacao P0.20).

        Grade rotulada dos stills materializados; sem still
        utilizavel registra indisponivel, nunca inventa imagem."""
        from PIL import Image, ImageDraw
        name = ("contact-sheet-proof.jpg" if proof
                else "contact-sheet.jpg")
        path = production_dir / name
        if path.is_symlink() or production_dir.is_symlink():
            raise OpportunityBlocked(
                "contact sheet/producao e symlink; recusado")
        thumbs = []
        for m in materialized[:24]:
            still = self._thumbnail_still(
                str(m.get("local_asset_path") or ""))
            if still is None:
                continue
            thumbs.append((m.get("index"), m.get("beat"),
                           still.resize((320, 180))))
        if not thumbs:
            self._contact_sheet = {
                "status": "unavailable", "path": None,
                "shots_included": 0,
                "note": "nenhum still extraivel dos assets "
                        "materializados; contact sheet nao inventada"}
            return self._contact_sheet
        cols = 3
        rows = (len(thumbs) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * 320, rows * 210),
                          (10, 10, 10))
        draw = ImageDraw.Draw(sheet)
        for i, (index, beat, thumb) in enumerate(thumbs):
            x, y = (i % cols) * 320, (i // cols) * 210
            sheet.paste(thumb, (x, y + 30))
            draw.text((x + 8, y + 6), f"{index} {beat}",
                      fill=(255, 255, 0))
        sheet.save(path, "JPEG", quality=85)
        self._contact_sheet = {
            "status": "generated", "path": str(path),
            "shots_included": len(thumbs),
            "sha256": _sha256_file(path)}
        return self._contact_sheet

    # -- thumbnail ---------------------------------------------------------
    @staticmethod
    def _thumbnail_still(path: str):
        """Still de asset licenciado (foto ou frame de vídeo).

        A prova de 60s caía no gradiente genérico porque os planos
        são vídeo (.mp4) e a base só aceitava foto. Extrai frame
        via OpenCV ou ffmpeg local (sem rede/custo); None se falhar.
        """
        from PIL import Image
        lower = str(path).lower()
        if lower.endswith((".jpg", ".jpeg", ".png", ".webp")):
            try:
                with Image.open(path) as src:
                    return src.convert("RGB").copy()
            except Exception:
                return None
        if not lower.endswith((".mp4", ".mov", ".webm", ".mkv")):
            return None
        try:
            if os.path.getsize(path) < 10240:
                return None  # arquivo minusculo nao e video real
        except OSError:
            return None
        try:
            import cv2  # opcional no pipeline local
            cap = cv2.VideoCapture(str(path))
            try:
                total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                if total > 10:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, total // 4)
                ok, frame = cap.read()
            finally:
                cap.release()
            if ok and frame is not None:
                return Image.fromarray(
                    cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        except Exception:
            pass
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None
        try:
            proc = subprocess.run(
                [ffmpeg, "-v", "error", "-ss", "1", "-i", str(path),
                 "-frames:v", "1", "-f", "image2pipe",
                 "-vcodec", "mjpeg", "-"],
                capture_output=True, timeout=30)
            if proc.returncode == 0 and proc.stdout:
                with Image.open(io.BytesIO(proc.stdout)) as src:
                    return src.convert("RGB").copy()
        except Exception:
            return None
        return None

    def _local_thumbnail_variant(
            self, letter: str, text: str,
            materialized: List[Dict[str, Any]],
            thumb_dir: Path, title: str = "",
            language_code: str = "en") -> Dict[str, Any]:
        """Variante local chamativa v2 (Pillow), original, sem cópia.

        Derik (2026-12-16): fundo escuro + moeda $ ficou genérico.
        Agora: still licenciado em tela cheia (pessoa/cartão/
        dinheiro do próprio plano, frame de vídeo incluído),
        saturação/contraste altos, gradiente só atrás do texto,
        texto de curiosidade curtíssimo gigante levemente inclinado
        (STOP WASTING $$$ / REAL COST? / 7 WAYS), sem valores
        fictícios nem decorativos disputando atenção (v4/P0.20).
        Gradiente puro só quando nenhum still licenciado existe.
        """
        from PIL import Image, ImageDraw, ImageEnhance, ImageFont
        hook_text = thumbnail_variant_texts(
            text, title, language_code).get(letter, text)
        emotion_words = ("person", "shocked", "frustrated",
                         "worried", "surprised", "looking",
                         "camera", "card", "invoice",
                         "receipt", "money", "wallet", "bill")

        def rank(m):
            query = str(m.get("query") or "").lower()
            # Base limpa: hook tem texto queimado no still
            # (prova 2026-12-21 duplicou STOP WASTING $$$).
            return (1 if m.get("beat") == "hook" else 0,
                    -sum(w in query for w in emotion_words),
                    -float(m.get("relevance_score") or 0))

        candidates = [m for m in materialized
                      if m.get("kind") != "graphic"
                      and not m.get("hook_overlay_burned")
                      and m.get("asset_origin") != "hook_overlay"
                      and "_hook" not in Path(str(
                          m.get("local_asset_path") or "")
                          ).name.lower()
                      and not blocked_candidate_reason({
                          **(m.get("selected_asset") or {}),
                          "tags_text": " ".join(str(x or "") for x in (
                              m.get("query"),
                              (m.get("selected_asset") or {})
                              .get("tags_text")))})
                      and (m.get("selected_asset") or {}).get(
                          "source") != "local_graphic"
                      and "_graphic" not in str(
                          m.get("local_asset_path") or "").lower()
                      and m.get("local_asset_path")]
        candidates.sort(key=rank)
        accents = {"A": (255, 210, 0), "B": (255, 64, 64),
                   "C": (0, 229, 255)}
        accent = accents[letter]
        index = "ABC".index(letter)
        image = None
        base_asset = None
        # Rotaciona o still preferido por variante; tenta os
        # próximos se o frame falhar (nunca gráfico/texto).
        for offset in range(len(candidates)):
            cand = candidates[(index + offset) % len(candidates)] \
                if candidates else None
            if cand is None:
                break
            still = self._thumbnail_still(
                str(cand["local_asset_path"]))
            if still is not None and min(still.size) >= 200:
                # Layout dividido (Derik 2026-12-19: texto na frente
                # da imagem): still so no painel direito, texto so
                # na zona livre esquerda; nunca sobre o sujeito.
                panel_w = THUMBNAIL_W - THUMB_TEXT_ZONE_W
                scale = max(panel_w / still.width,
                            THUMBNAIL_H / still.height)
                resized = still.resize(
                    (max(panel_w, int(still.width * scale)),
                     max(THUMBNAIL_H, int(still.height * scale))))
                left = max(0, (resized.width - panel_w) // 2)
                top = max(0, (resized.height - THUMBNAIL_H) // 2)
                panel = resized.crop(
                    (left, top, left + panel_w, top + THUMBNAIL_H))
                image = Image.new(
                    "RGB", (THUMBNAIL_W, THUMBNAIL_H), (10, 12, 34))
                image.paste(panel, (THUMB_TEXT_ZONE_W, 0))
                base_asset = cand
                break
        if image is None:
            image = Image.new("RGB", (THUMBNAIL_W, THUMBNAIL_H),
                              (12, 10, 40))
            grad = ImageDraw.Draw(image)
            for x in range(THUMBNAIL_W):
                shade = int(60 * x / THUMBNAIL_W)
                grad.line([(x, 0), (x, THUMBNAIL_H)],
                          fill=(12 + shade, 10, 40 + shade))
            # Sem still: disco de acento no painel direito mantem
            # contraste/bordas do gate de legibilidade.
            grad.ellipse([760, 110, 1160, 510], fill=accent,
                         outline=(255, 255, 255), width=14)
            grad.ellipse([830, 180, 1090, 440],
                         fill=(10, 12, 34))
        else:
            image = ImageEnhance.Color(image).enhance(1.35)
            image = ImageEnhance.Contrast(image).enhance(1.15)
            image = ImageEnhance.Sharpness(image).enhance(1.4)
        # Painel de texto solido na zona livre esquerda; nenhum
        # gradiente/texto sobre o still do painel direito.
        shade = Image.new("RGBA", (THUMBNAIL_W, THUMBNAIL_H),
                          (0, 0, 0, 0))
        shade_draw = ImageDraw.Draw(shade)
        shade_draw.rectangle(
            [0, 0, THUMB_TEXT_ZONE_W, THUMBNAIL_H],
            fill=(10, 12, 34, 255))
        shade_draw.rectangle(
            [THUMB_TEXT_ZONE_W - 8, 0, THUMB_TEXT_ZONE_W,
             THUMBNAIL_H], fill=(245, 197, 66, 255))
        image = Image.alpha_composite(
            image.convert("RGBA"), shade).convert("RGB")
        draw = ImageDraw.Draw(image)

        def font(size: int):
            for name in ("C:/Windows/Fonts/arialbd.ttf",
                         "/usr/share/fonts/truetype/dejavu/"
                         "DejaVuSans-Bold.ttf", "arialbd.ttf"):
                try:
                    return ImageFont.truetype(name, size)
                except Exception:
                    continue
            return ImageFont.load_default()

        # v4 (P0.20): uma ideia so — STOP WASTING. Sem valores
        # ficticios, sem notas decorativas, sem badge/
        # seta disputando atencao e sem cobrir o rosto (texto na
        # esquerda, still focal a direita).
        # Texto gigante inclinado em camada própria (sem sobrepor
        # badge; caixa esquerda x<=860).
        # Chamativa (Derik 2026-12-19): texto GIGANTE ocupando o
        # painel inteiro, cada linha auto-ajustada p/ encher a
        # largura, sem metade vazia. Seta/badge no rodape do
        # painel de texto, nunca sobre o rosto.
        words = hook_text.split()
        lines = words if len(words) <= 3 else [
            " ".join(words[:-1]), words[-1]]
        box_w = THUMB_TEXT_ZONE_W - 56
        box_h = THUMBNAIL_H - 150
        line_sizes = []
        for line in lines:
            size = 300
            while size > 60 and draw.textlength(
                    line, font=font(size)) > box_w:
                size -= 6
            if set(line) == {"$"}:
                size = min(size, 150)  # $$$ nao domina a mensagem
            line_sizes.append(size)
        total_h = sum(int(sz * 1.02) for sz in line_sizes)
        if total_h > box_h:
            scale = box_h / total_h
            line_sizes = [max(60, int(sz * scale))
                          for sz in line_sizes]
            total_h = sum(int(sz * 1.02) for sz in line_sizes)
        # Margem p/ rotacao nao invadir o painel do still.
        layer = Image.new(
            "RGBA", (THUMB_TEXT_ZONE_W - 28, THUMBNAIL_H),
            (0, 0, 0, 0))
        layer_draw = ImageDraw.Draw(layer)
        y = max(18, (box_h - total_h) // 2 + 10)
        text_top = y
        for i, line in enumerate(lines):
            size = line_sizes[i]
            _v3 = [(255, 40, 40), (255, 255, 255), (0, 220, 80)]
            fill = _v3[i % 3] if letter == "A" and len(lines) == 3 \
                else (accent if i == len(lines) - 1
                      else (255, 255, 255))
            layer_draw.text(
                (28, y), line, font=font(size), fill=fill + (255,),
                stroke_width=max(7, size // 14),
                stroke_fill=(0, 0, 0, 255))
            y += int(size * 1.02)
        # Seta apontando p/ o sujeito + badge, dentro do painel.
        arrow_y = THUMBNAIL_H - 92
        layer_draw.polygon(
            [(40, arrow_y), (THUMB_TEXT_ZONE_W - 158, arrow_y),
             (THUMB_TEXT_ZONE_W - 158, arrow_y - 26),
             (THUMB_TEXT_ZONE_W - 72, arrow_y + 22),
             (THUMB_TEXT_ZONE_W - 158, arrow_y + 70),
             (THUMB_TEXT_ZONE_W - 158, arrow_y + 44),
             (40, arrow_y + 44)],
            fill=(245, 197, 66, 255), outline=(0, 0, 0, 255))
        layer = layer.rotate(2, resample=Image.BICUBIC, expand=False)
        image.paste(layer, (0, 0), layer)
        text_occupancy = round(
            min(1.0, total_h / float(THUMBNAIL_H)), 3)
        path = thumb_dir / f"variante_{letter}.jpg"
        if path.is_symlink():
            raise OpportunityBlocked(
                "destino de variante de thumbnail é symlink; recusado")
        image.save(path, "JPEG", quality=92)
        return {"variant": letter, "path": str(path),
                "text": hook_text, "brief_text": text,
                "source": "local_pillow",
                "composition": "original_local_pillow_punchy_v4",
                "base": ("licensed_scene_still" if base_asset
                         else "gradient"),
                "base_source_asset_id": (
                    (base_asset.get("selected_asset") or {}).get(
                        "source_asset_id") if base_asset else None),
                "width": THUMBNAIL_W, "height": THUMBNAIL_H,
                "layout": {"text_zone": [0, 0, THUMB_TEXT_ZONE_W,
                                         THUMBNAIL_H],
                           "subject_zone": [THUMB_TEXT_ZONE_W, 0,
                                            THUMBNAIL_W,
                                            THUMBNAIL_H],
                           "layout_verified": True,
                           "text_overlaps_subject": False,
                           "text_occupancy": text_occupancy,
                           "line_font_sizes": line_sizes},
                "sha256": _sha256_file(path),
                "legibility": thumbnail_legibility(path.read_bytes())}



    def _write_thumb_request(self, opp, brief, title,
                             production_dir, language_code,
                             video_job_id=None, status="pending_pipa",
                             invalid_reason=None):
        """Contrato factory -> Pipa (Gemini/ChatGPT web).

        Derik ja paga as assinaturas web; API de imagem cobrada
        nao e o caminho principal. A factory grava o pedido com
        tema/hook/prompt e a Pipa salva thumb-gerada.jpg no
        caminho esperado. Sem secrets no arquivo.
        """
        def _safe(value, limit=300):
            cleaned = _clean(value, limit)
            cleaned = re.sub(r"https?://\S+", "[url removida]",
                             cleaned)
            cleaned = re.sub(
                r"(?i)(api[_-]?key|token|secret|password)"
                r"\s*[:=]\s*\S+", r"\1=[removido]", cleaned)
            return cleaned
        title = _safe(title, 200)
        text = thumbnail_exact_text(brief)
        _align = thumbnail_alignment(
            title, str(brief.get("theme") or ""), text,
            language_code)
        if not _align["aligned"]:
            # Arte antiga de outro tema invalidada: request pede
            # LOST LEADS = LOST SALES (PVC 29/12), nunca STOP
            # WASTING $$$ em video de leads.
            text = _align["requested_text"]
        variant_texts = thumbnail_variant_texts(
            text, title, language_code)
        prompts = build_thumbnail_prompts(
            title=title, brief=brief, text=text,
            language_code=language_code,
            strategy=self._thumbnail_strategy(opp))
        profile_key = str(opp.get("profile_key") or "")
        country = {"us": "US", "de": "DE", "es": "ES",
                   "fr": "FR", "br": "BR"}.get(
                       profile_key[:2].lower(), profile_key[:2].upper())
        now_iso = datetime.now(timezone.utc).isoformat()
        expected = production_dir / "thumb-gerada.jpg"
        # Preserva o pedido que invalidou a arte antiga: regravar
        # requested_at/invalidated_sha a cada run envenenava a
        # thumb nova (hash dela virava o invalidado e mtime
        # sempre anterior ao pedido novo; prova 30/12).
        _prev_req = {}
        _prev_path = production_dir / "thumb-request.json"
        if _prev_path.is_file() and not _prev_path.is_symlink():
            try:
                _prev_req = json.loads(
                    _prev_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _prev_req = {}
        if not isinstance(_prev_req, dict):
            _prev_req = {}
        _prev_invalid_sha = _prev_req.get("invalidated_sha256")
        _cur_sha = (_sha256_file(expected)
                    if expected.is_file()
                    and not expected.is_symlink() else None)
        _keep_prev = bool(
            invalid_reason and _prev_req.get("invalid_reason")
            and _prev_invalid_sha
            and _prev_invalid_sha != _cur_sha)
        # requested_at original sempre preservado em invalidacao
        # repetida: re-salvar a arte nova atualiza o mtime p/
        # depois dele e ela passa a ser aceita.
        _requested_at = (
            _prev_req.get("requested_at")
            if invalid_reason
            and _prev_req.get("invalid_reason")
            and _prev_req.get("requested_at") else now_iso)
        _prev_fulfilled = (
            _prev_req.get("status")
            == "fulfilled_pipa_gemini_web"
            or (_prev_req.get("fulfilled_sha256")
                and _prev_req.get("fulfilled_sha256")
                == _cur_sha))
        _invalidated_sha = (
            _prev_invalid_sha if _keep_prev or _prev_fulfilled
            else _cur_sha if invalid_reason else None)
        # Arte aceita (fulfilled): grava o sha p/ runs seguintes
        # nao invalidarem de novo (sem invalid_reason o is_new
        # voltava False e o fallback STOP WASTING exportava).
        _fulfilled_sha = (
            _cur_sha if status == "fulfilled_pipa_gemini_web"
            else _prev_req.get("fulfilled_sha256"))
        request = {
            "contract": "thumb-request/v1",
            "status": status,
            "requested_at": _requested_at,
            "updated_at": now_iso,
            "video_job_id": str(video_job_id) if video_job_id else None,
            "opportunity_id": str(opp.get("id") or "") or None,
            "title": title,
            "theme": _safe(brief.get("theme") or "general", 80),
            "angle": _safe(brief.get("angle"), 300),
            "hook": variant_texts["A"],
            "language_code": language_code,
            "country": country,
            "profile_key": profile_key,
            "thumbnail_text": variant_texts["A"],
            "variant_texts": variant_texts,
            "prompt": prompts["A"],
            "prompts": prompts,
            "expected_path": str(expected),
            "expected_filename": "thumb-gerada.jpg",
            "dimensions": "1280x720",
            "generator": "pipa_gemini_or_chatgpt_web",
            "invalid_reason": invalid_reason,
            "invalidated_sha256": _invalidated_sha,
            "fulfilled_sha256": _fulfilled_sha,
            "note": "Pipa: gerar no Gemini/ChatGPT web do Derik "
                    "com o prompt, salvar como thumb-gerada.jpg "
                    "nesta pasta e rerodar a prova/producao; a "
                    "factory usa com proveniencia pipa_gemini_web. "
                    "Sem thumb-gerada.jpg valida, fallback local "
                    "limpo e status pending_pipa."}
        for _name in ("thumb-request.json", "thumb-request.md"):
            if (production_dir / _name).is_symlink():
                raise OpportunityBlocked(
                    f"{_name} e symlink; recusado")
        for name, content in (
                ("thumb-request.json", json.dumps(
                    request, ensure_ascii=False, indent=2)),
                ("thumb-request.md",
                 "# Pedido de thumbnail p/ Pipa\n\n"
                 f"- Status: {status}\n"
                 f"- Titulo: {title}\n"
                 f"- Tema: {request['theme']}\n"
                 f"- Hook/texto: {variant_texts['A']}\n"
                 f"- Idioma/pais: {language_code}/{country}\n"
                 f"- VideoJob: {request['video_job_id']}\n"
                 f"- Salvar em: {expected}\n\n"
                 "## Prompt (Gemini/ChatGPT web)\n\n"
                 f"{prompts['A']}\n")):
            target = production_dir / name
            target.write_text(content, encoding="utf-8")
        return request

    def _pipa_thumb_state(self, production_dir):
        path = production_dir / "thumb-gerada.jpg"
        if path.is_symlink():
            return None, "thumb-gerada.jpg e symlink; recusado"
        if not path.exists():
            return None, None
        if not path.is_file():
            return None, "thumb-gerada.jpg nao e arquivo regular"
        try:
            if not (0 < path.stat().st_size
                    <= THUMBNAIL_MAX_IMAGE_BYTES):
                return None, "thumb-gerada.jpg vazia/acima do teto"
            raw = path.read_bytes()
            from PIL import Image as _Image
            with _Image.open(io.BytesIO(raw)) as _img:
                _w, _h = _img.size
            if _w < 960 or _h < 540 or not (1.5 <= _w / _h <= 2.0):
                return None, (
                    f"thumb-gerada.jpg {_w}x{_h} fora do "
                    "contrato (min 960x540, paisagem ~16:9; "
                    "retrato/pequena cortaria o texto)")
            normalized = normalize_thumbnail_image(raw)
        except Exception as exc:
            return None, f"thumb-gerada.jpg invalida: {exc}"
        legibility = thumbnail_legibility(normalized)
        if not legibility.get("pass"):
            return None, ("thumb-gerada.jpg reprovada na "
                          "legibilidade 320x180/168x94")
        return (normalized, legibility), None

    def _pipa_thumb_is_new(self, production_dir):
        """True se thumb-gerada.jpg e posterior ao request que
        invalidou a arte antiga (ou hash difere do invalidado)."""
        path = production_dir / "thumb-gerada.jpg"
        req_path = production_dir / "thumb-request.json"
        if not path.is_file() or path.is_symlink() or \
                not req_path.is_file() or req_path.is_symlink():
            return False
        try:
            req = json.loads(req_path.read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(req, dict):
            return False
        if req.get("status") == "fulfilled_pipa_gemini_web":
            return True
        if req.get("fulfilled_sha256") and \
                _sha256_file(path) == req["fulfilled_sha256"]:
            return True
        requested = req.get("requested_at") or req.get(
            "updated_at")
        if requested and req.get("invalid_reason"):
            try:
                _req_ts = datetime.fromisoformat(
                    str(requested).replace("Z", "+00:00")
                ).timestamp()
                if path.stat().st_mtime >= _req_ts:
                    return True
            except ValueError:
                pass
        invalid_sha = req.get("invalidated_sha256")
        if invalid_sha:
            return _sha256_file(path) != invalid_sha
        if not requested or not req.get("invalid_reason"):
            return False
        try:
            req_ts = datetime.fromisoformat(
                str(requested).replace("Z", "+00:00")
            ).timestamp()
        except ValueError:
            return False
        return path.stat().st_mtime >= req_ts

    def _thumbnail(self, opp: Dict[str, Any], brief: Dict[str, Any],
                   title: str, materialized: List[Dict[str, Any]],
                   production_dir: Path,
                   allow_paid: bool = True,
                   language_code: str = "en",
                   video_job_id=None) -> Dict[str, Any]:
        plan = self._thumbnail_plan(
            opp, production_dir=production_dir, brief=brief)
        thumb_dir = production_dir / "thumbnail"
        if thumb_dir.is_symlink() or production_dir.is_symlink():
            raise OpportunityBlocked(
                "diretório de thumbnail/produção é symlink; recusado")
        thumb_dir.mkdir(parents=True, exist_ok=True)
        if plan["status"] == "approved" and plan.get("variant_file"):
            selected = thumb_dir / \
                f"variante_{plan['approved_variant']}_aprovada.jpg"
            if selected.is_symlink():
                raise OpportunityBlocked(
                    "destino da thumbnail aprovada é symlink; recusado")
            if plan.get("source") == "manual_ai_approved":
                # Thumb aprovada por Derik (IA manual): normaliza
                # 1280x720, proveniencia registrada, zero gasto.
                try:
                    _ofile = Path(plan["variant_file"])
                    if _ofile.stat().st_size > \
                            THUMBNAIL_MAX_IMAGE_BYTES:
                        raise OpportunityBlocked(
                            "OPP_THUMBNAIL_APPROVED_FILE acima "
                            "do teto de bytes")
                    normalized = normalize_thumbnail_image(
                        _ofile.read_bytes())
                except Exception as exc:
                    raise OpportunityBlocked(
                        "OPP_THUMBNAIL_APPROVED_FILE ilegivel: "
                        f"{exc}") from exc
                selected.write_bytes(normalized)
                _req = self._write_thumb_request(
                    opp, brief, title, production_dir,
                    language_code, video_job_id=video_job_id,
                    status="not_needed_manual_approved")
                return {"status": "approved",
                        "thumb_request": _req,
                        "thumb_request_status":
                            "not_needed_manual_approved",
                        "approved_variant": "manual",
                        "source": "manual_ai_approved",
                        "provenance": "manual_ai_approved",
                        "generated_by_factory": False,
                        "selected_path": str(selected),
                        "variants": [],
                        "sha256": _sha256_bytes(normalized),
                        "legibility": thumbnail_legibility(
                            normalized),
                        "openrouter": {
                            "calls_made": 0,
                            "cost_committed_usd": 0.0,
                            "cost_actual_usd": None,
                            "reason": "thumb manual aprovada por "
                                      "Derik via "
                                      "OPP_THUMBNAIL_APPROVED_FILE; "
                                      "nenhuma chamada paga"}}
            shutil.copy2(plan["variant_file"], selected)
            _req = self._write_thumb_request(
                opp, brief, title, production_dir,
                language_code, video_job_id=video_job_id,
                status="not_needed_vci_approved")
            return {"status": "approved",
                    "thumb_request": _req,
                    "thumb_request_status":
                        "not_needed_vci_approved",
                    "approved_variant": plan["approved_variant"],
                    "source": "vci_package_remodelled",
                    "provenance": "vci_package_remodelled",
                    "generated_by_factory": False,
                    "selected_path": str(selected), "variants": [],
                    "openrouter": {
                        "calls_made": 0,
                        "cost_committed_usd": 0.0,
                        "cost_actual_usd": None,
                        "reason": "variante VCI já aprovada por "
                                  "Derik; nenhuma chamada paga"}}
        if plan.get("source") == \
                "manual_ai_approved_file_missing":
            raise OpportunityBlocked(
                "OPP_THUMBNAIL_APPROVED_FILE definido mas "
                f"invalido: {plan.get('invalid_reason')}. "
                "Caminho esperado: "
                f"{plan.get('expected_path') or plan.get('variant_file')}")
        # Contrato thumb-request: sempre grava pedido p/ Pipa;
        # thumb-gerada.jpg valida tem prioridade sobre API/local.
        pipa, pipa_invalid = self._pipa_thumb_state(production_dir)
        if pipa:
            _req_text = thumbnail_exact_text(brief)
            _al = thumbnail_alignment(
                title, str(brief.get("theme") or ""), _req_text,
                language_code)
            _variante = production_dir / "thumbnail" / \
                "variante_pipa.jpg"
            _previously_accepted = bool(
                _variante.is_file()
                and not _variante.is_symlink()
                and _sha256_file(_variante)
                == _sha256_bytes(pipa[0]))
            if not _al["aligned"] and not _previously_accepted \
                    and not self._pipa_thumb_is_new(
                        production_dir):
                # thumb-gerada.jpg existente e de tema antigo:
                # nao reusar silencioso; pedir arte alinhada.
                # Arquivo novo (mtime apos o request anterior ou
                # hash diferente do invalidado) e a arte pedida:
                # aceitar, senao nenhuma thumb nova passaria.
                pipa = None
                pipa_invalid = (
                    "thumbnail antiga invalidada pelo PVC: "
                    + _al["reason"] + "; gerar '"
                    + _al["requested_text"] + "'")
        thumb_request = self._write_thumb_request(
            opp, brief, title, production_dir, language_code,
            video_job_id=video_job_id,
            status=("fulfilled_pipa_gemini_web" if pipa
                    else "pending_pipa"),
            invalid_reason=pipa_invalid)
        if pipa:
            normalized, legibility = pipa
            selected = thumb_dir / "variante_pipa.jpg"
            if selected.is_symlink():
                raise OpportunityBlocked(
                    "destino da thumb da Pipa e symlink; recusado")
            selected.write_bytes(normalized)
            self._emit("thumbnail da Pipa (Gemini/ChatGPT web) "
                       "encontrada em thumb-gerada.jpg; usando "
                       "com proveniencia pipa_gemini_web")
            return {"status": "pending_derik",
                    "approved_variant": None,
                    "source": "pipa_gemini_web",
                    "provenance": "pipa_gemini_web",
                    "generated_by_factory": False,
                    "generated_by_pipa": True,
                    "selected_path": str(selected),
                    "provisional_path": str(selected),
                    "provisional": False, "partial": False,
                    "text": thumb_request["thumbnail_text"],
                    "variants": [],
                    "sha256": _sha256_bytes(normalized),
                    "legibility": legibility,
                    "thumb_request": thumb_request,
                    "thumb_request_status":
                        "fulfilled_pipa_gemini_web",
                    "openrouter": {"calls_made": 0,
                                   "cost_committed_usd": 0.0,
                                   "cost_actual_usd": None,
                                   "reason": "thumb gerada pela "
                                             "Pipa via web; "
                                             "nenhuma API paga"}}
        if pipa_invalid:
            self._emit(f"thumb-gerada.jpg invalida ({pipa_invalid}); "
                       "fallback local limpo, aguardando Pipa")
        # Pendente: aguardando Pipa; API paga so opt-in, local
        # limpo como fallback declarado.
        text = thumbnail_exact_text(brief)
        strategy = self._thumbnail_strategy(opp)
        prompts = build_thumbnail_prompts(
            title=title, brief=brief, text=text,
            language_code=language_code, strategy=strategy)
        cache = self._thumbnail_cache_state(production_dir)
        variants: Dict[str, Dict[str, Any]] = {}
        # Cache válido (mesmo texto, arquivo íntegro, legível): reusa
        # sem gastar; gasto prévio continua contando no teto.
        for letter, cached in cache["cached_variants"].items():
            path = thumb_dir / f"variante_{letter}.jpg"
            if cached.get("text") not in (
                    text, thumbnail_variant_texts(
                        text, title, language_code).get(letter)) or path.is_symlink() \
                    or not path.is_file():
                continue
            # Prompt mudou (ex.: fotorealista pos-icone): variante
            # antiga nao reaproveita; gasto previo segue no teto.
            if cached.get("prompt") and \
                    cached.get("prompt") != prompts[letter]:
                continue
            if cached.get("sha256") != _sha256_file(path):
                continue
            legibility = thumbnail_legibility(path.read_bytes())
            if not legibility.get("pass"):
                continue
            variants[letter] = {
                "variant": letter, "path": str(path),
                "text": cached.get("text"), "brief_text": text,
                "source": cached.get("source") or "openrouter",
                "from_cache": True,
                "model": cached.get("model"),
                "generation_id": cached.get("generation_id"),
                "cost_usd": cached.get("cost_usd"),
                "cost_source": cached.get("cost_source"),
                "prompt": cached.get("prompt") or prompts[letter],
                "width": THUMBNAIL_W, "height": THUMBNAIL_H,
                # Cache/OpenRouter nao tem layout dividido
                # garantido: nao declarar sem sobreposicao.
                "layout": {"layout_verified": False,
                           "text_overlaps_subject": None},
                "sha256": cached["sha256"],
                "legibility": legibility}
        # Ordem: Gemini API -> OpenRouter -> local limpo.
        # Provider injetado (testes) = legado openrouter.
        order = ["openrouter"]
        blockers = {}
        for name in order:
            b = None
            if self._thumbnail_provider:
                b = self.pconfig.thumbnail_openrouter_blocker()
            elif not self.pconfig.thumbnail_paid_api_enabled:
                b = ("API de imagem paga desligada; aguardando "
                     "Pipa gerar thumb-gerada.jpg via "
                     "Gemini/ChatGPT web (thumb-request)")
            else:
                b = self.pconfig.thumbnail_provider_blocker(name)
            if not allow_paid and not b:
                b = ("thumbnail paga desligada nesta chamada; "
                     "variante local provisoria")
            if (cache["corrupt"] or cache["prior_spend_unknown"]) \
                    and not b:
                b = ("manifest de thumbnail anterior ilegiveis/"
                     "symlink ou gasto previo desconhecido; "
                     "nenhuma chamada paga (fallback local)")
            if not b:
                b = self._thumbnail_resume_blocker(cache, name)
            if b:
                blockers[name] = b
        blocker = blockers.get(order[0]) if len(blockers) == len(order) else None
        estimate = self.pconfig.thumbnail_estimated_cost_usd_per_call
        budget = ThumbnailBudget(
            self.pconfig.thumbnail_max_cost_usd,
            estimate or 0.0,
            prior_committed_usd=cache["prior_committed_usd"]
            if not cache["corrupt"] else 0.0)
        errors: List[str] = []
        for name, b in blockers.items():
            errors.append(f"{name}: {b}")
        providers = {}
        if self._thumbnail_provider:
            providers["openrouter"] = self._thumbnail_provider
        else:
            providers["openrouter"] = OpenRouterThumbnailProvider(
                self.pconfig)
        dead_providers = set(blockers)
        stop_paid = False
        for letter in "ABC":
            if letter in variants or stop_paid:
                continue
            for name in order:
                if letter in variants or stop_paid \
                        or name in dead_providers:
                    continue
                provider = providers[name]
                prov_estimate = (estimate if self._thumbnail_provider
                                 else self.pconfig
                                 .thumbnail_provider_estimate(name))
                model_name = self.pconfig.thumbnail_model
                for attempt in range(
                        1, self.pconfig
                        .thumbnail_max_attempts_per_variant + 1):
                    if self._budget_exceeded():
                        errors.append(
                            "orcamento de tempo antes da thumbnail "
                            f"{letter}; fallback local")
                        stop_paid = True
                        break
                    record = budget.reserve(
                        letter, attempt,
                        estimate_usd=prov_estimate, provider=name)
                    if record is None:
                        errors.append(
                            f"teto US$ {budget.cap_usd:.2f} atingido "
                            f"antes da variante {letter} via {name} "
                            f"(comprometido US$ "
                            f"{budget.committed_usd:.2f}); "
                            "fallback local")
                        stop_paid = True
                        break
                    self._emit(
                        f"thumbnail {letter} via {name} "
                        f"({model_name}, tentativa {attempt}, "
                        f"reserva US$ {prov_estimate:.4f}, "
                        f"teto US$ {budget.cap_usd:.2f})")
                    prompt_used = prompts[letter] if attempt == 1 \
                        else prompts[letter] + (
                            " Retry: make the exact text even "
                            "larger, bolder and higher contrast, "
                            "simpler background, fewer details.")
                    try:
                        outcome = provider(prompt_used, letter)
                        raw = outcome.get("image_bytes") \
                            if isinstance(outcome, dict) else None
                        if not isinstance(raw, (bytes, bytearray)):
                            raise ThumbnailProviderError(
                                "no_image",
                                "provider sem bytes de imagem",
                                cost_usd=outcome.get("cost_usd")
                                if isinstance(outcome, dict) else None)
                        normalized = normalize_thumbnail_image(
                            bytes(raw))
                    except ThumbnailProviderError as exc:
                        budget.settle(record, f"error:{exc.kind}",
                                      exc.cost_usd)
                        errors.append(
                            f"variante {letter} via {name} "
                            f"tentativa {attempt}: {exc.detail}")
                        if not exc.retryable:
                            # Auth/credito/modelo: este provedor
                            # morre, o proximo ainda pode gerar.
                            dead_providers.add(name)
                            break
                        continue
                    except Exception as exc:
                        budget.settle(record, "error:provider")
                        errors.append(
                            f"variante {letter} via {name} "
                            f"tentativa {attempt}: provider falhou "
                            f"({type(exc).__name__})")
                        continue
                    legibility = thumbnail_legibility(normalized)
                    cost = outcome.get("cost_usd") \
                        if isinstance(outcome, dict) else None
                    if not legibility.get("pass"):
                        budget.settle(record, "rejected_legibility",
                                      cost)
                        rejected_dir = thumb_dir / "rejected"
                        if not rejected_dir.is_symlink():
                            rejected_dir.mkdir(exist_ok=True)
                            rejected = rejected_dir / (
                                f"variante_{letter}_{name}_"
                                f"tentativa{attempt}.jpg")
                            if not rejected.is_symlink():
                                rejected.write_bytes(normalized)
                        errors.append(
                            f"variante {letter} via {name} "
                            f"tentativa {attempt} reprovada na "
                            "legibilidade 320x180/168x94; retry/"
                            "proximo provedor contando no teto")
                        continue
                    budget.settle(record, "generated", cost)
                    if budget.committed_usd > budget.cap_usd + 1e-9:
                        errors.append(
                            "provedor cobrou acima do teto "
                            f"US$ {budget.cap_usd:.2f} (comprometido "
                            f"US$ {budget.committed_usd:.2f}); "
                            "nenhuma chamada paga adicional")
                        stop_paid = True
                    path = thumb_dir / f"variante_{letter}.jpg"
                    if path.is_symlink():
                        raise OpportunityBlocked(
                            "destino de variante de thumbnail e "
                            "symlink; recusado")
                    path.write_bytes(normalized)
                    variants[letter] = {
                        "variant": letter, "path": str(path),
                        "text": thumbnail_variant_texts(
                            text, title, language_code)[letter],
                        "brief_text": text, "source": name,
                        "provenance": "generated_by_factory",
                        "from_cache": False,
                        "model": outcome.get("model") or model_name,
                        "generation_id": outcome.get("generation_id"),
                        "cost_usd": record["actual_cost_usd"],
                        "cost_source": record["cost_source"],
                        "reserved_usd": record["reserved_usd"],
                        "prompt": prompt_used,
                        "width": THUMBNAIL_W, "height": THUMBNAIL_H,
                        "layout": {"layout_verified": False,
                                   "text_overlaps_subject": None},
                        "sha256": _sha256_bytes(normalized),
                        "legibility": legibility}
                    break
        fallback_letters = []
        for letter in "ABC":
            if letter not in variants:
                variants[letter] = self._local_thumbnail_variant(
                    letter, text, materialized, thumb_dir,
                    title=title, language_code=language_code)
                fallback_letters.append(letter)
        ordered = [variants[letter] for letter in "ABC"]
        paid_variants = [v for v in ordered
                         if v["source"] in ("gemini", "openrouter")]
        openrouter_variants = paid_variants
        if len(paid_variants) == 3:
            source = "openrouter_variants"
        elif paid_variants:
            source = "mixed_openrouter_local"
        else:
            source = "local_variants"
        summary = budget.summary()
        if cache.get("prior_attempts"):
            summary["attempts"] = list(
                cache["prior_attempts"]) + list(summary["attempts"])
            summary["prior_attempts_preserved"] = len(
                cache["prior_attempts"])
        if estimate is None:
            summary["estimated_cost_usd_per_call"] = None
        summary["prior_spend_unknown"] = bool(
            cache["corrupt"] or cache["prior_spend_unknown"])
        summary.update({
            "provider_order": order,
            "blockers": blockers,
            "model": self.pconfig.thumbnail_model,
            "endpoint": THUMBNAIL_OPENROUTER_ENDPOINT,
            "variants_generated": len(
                [v for v in openrouter_variants
                 if not v.get("from_cache")]),
            "variants_from_cache": len(
                [v for v in openrouter_variants
                 if v.get("from_cache")]),
            "fallback_local_variants": fallback_letters,
            "partial": bool(fallback_letters) or bool(
                summary.get("cap_exceeded_by_provider")),
            "blocker": blocker,
            # Dedupe preservando ordem: retomadas repetidas não
            # acumulam o mesmo blocker/erro a cada execução.
            "errors": list(dict.fromkeys(
                list(cache.get("prior_errors") or []) + errors)),
            "strategy_source": strategy["source"],
        })
        variant_texts = thumbnail_variant_texts(
            text, title, language_code)
        manifest = {
            "status": "pending_derik", "variants": ordered,
            "text": text, "variant_texts": variant_texts,
            "source": source,
            "provenance": ("generated_by_factory"
                           if len(paid_variants) == 3
                           else "mixed_openrouter_local"
                           if paid_variants
                           else "local_fallback_not_generated"),
            "generated_by_factory": (
                len(openrouter_variants) == 3),
            "thumbnail_paid": summary,
            "openrouter": summary,
            "thumb_request": thumb_request,
            "thumb_request_status": "pending_pipa",
            "note": "variantes originais remodeladas da estratégia "
                    "VCI; nenhuma copia a thumbnail de referência "
                    "(sem imagem de referência enviada); escolha/"
                    "aprovação de Derik pendente, variante "
                    "provisória marcada não é seleção; render não "
                    "bloqueado"}
        if (thumb_dir / "manifest.json").is_symlink():
            raise OpportunityBlocked(
                "manifest de thumbnail é symlink; recusado")
        (thumb_dir / "manifest.json").write_text(json.dumps(
            manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        # Pacote manual (plano B de Derik): prompt pronto p/ outra
        # IA, com texto exato por variante e anti-cópia.
        for name, content in (
                ("prompt.md",
                 "# Thumbnail manual — plano B\n\n"
                 f"Título: {title}\n\n"
                 + "\n\n".join(
                     f"## Variante {letter} — texto exato "
                     f"\"{variant_texts[letter]}\"\n\n"
                     f"{prompts[letter]}" for letter in "ABC")
                 + "\n"),
                ("prompt.json", json.dumps({
                    "title": title, "brief_text": text,
                    "variant_texts": variant_texts,
                    "prompts": prompts,
                    "negative": "no copied thumbnail, no real "
                                "person likeness, no logos, no "
                                "watermark, no extra text"},
                    ensure_ascii=False, indent=2))):
            target = thumb_dir / name
            if target.is_symlink():
                raise OpportunityBlocked(
                    "pacote manual de thumbnail é symlink; recusado")
            target.write_text(content, encoding="utf-8")
        provisional = ordered[0]
        return {"status": "pending_derik", "approved_variant": None,
                "source": source,
                "provenance": (
                    "generated_by_factory"
                    if provisional["source"] == "openrouter"
                    else "local_fallback_not_generated"),
                "generated_by_factory":
                    provisional["source"] == "openrouter",
                "selected_path": None,
                "provisional_path": provisional["path"],
                "provisional_variant": provisional["variant"],
                "provisional": True,
                "partial": bool(fallback_letters),
                "text": text, "variants": ordered,
                "thumbnail_paid": summary,
                "thumb_request": thumb_request,
                "thumb_request_status": "pending_pipa",
                "openrouter": summary}

    def _qr(self, affiliate: Dict[str, Any],
            production_dir: Path) -> Dict[str, Any]:
        # QR final: padrao landing ChamaLead (Derik 28/12);
        # OPP_QR_TARGET=affiliate so explicito fora do padrao.
        qr_target = os.environ.get(
            "OPP_QR_TARGET", "landing").strip().lower()
        if qr_target not in ("affiliate", "landing"):
            return {"status": "qr_pending", "path": None,
                    "target": qr_target,
                    "note": "OPP_QR_TARGET invalido (use "
                            "affiliate|landing); QR nao gerado"}
        qr_url = ("https://chamalead.shop/us"
                  if qr_target == "landing"
                  else affiliate.get("url"))
        if not qr_url:
            return {"status": "affiliate_pending", "path": None,
                    "target": qr_target}
        path = production_dir / "affiliate_qr.png"
        if path.is_symlink():
            return {"status": "qr_pending", "path": None,
                    "install_command": None,
                    "note": "destino do QR é symlink; QR recusado"}
        writer = self._qr_writer
        if writer is None:
            def writer(url: str, target: Path) -> bool:
                try:
                    import qrcode  # opcional; ausente = qr_pending
                except Exception:
                    try:
                        import segno
                    except Exception:
                        return False
                    segno.make(url).save(str(target), scale=8)
                    return True
                qrcode.make(url).save(str(target))
                return True
        try:
            ok = bool(writer(qr_url, path))
        except Exception:
            ok = False
        return {"status": "generated" if ok else "qr_pending",
                "path": str(path) if ok else None,
                "target": qr_target, "url": qr_url,
                "install_command": None if ok else
                "pip install segno",
                "note": None if ok else
                "lib qrcode/segno ausente; rode 'pip install "
                "segno' e rerode; link na descrição/comentário, "
                "QR pendente declarado (nunca prometido)"}

    # -- descrição/metadata ------------------------------------------------
    @staticmethod
    def _description(title: str, brief: Dict[str, Any],
                     scenes: List[Dict[str, Any]],
                     affiliate: Dict[str, Any],
                     language_code: str = "en") -> str:
        # Idioma do perfil (en/de/es/fr/pt); desconhecido = en.
        lang = str(language_code or "en")[:2].lower()
        texts = _DESCRIPTION_TEXTS.get(
            lang, _DESCRIPTION_TEXTS["en"])
        theme = brief.get("theme") or "general"
        label = texts["themes"].get(theme) or THEME_LABELS.get(
            theme, texts["themes"].get("general", "AI business"))
        lines = [
            # Review #81: landing tambem na descricao legada
            # (architect desligado so p/ diagnostico).
            "ChamaLead: https://chamalead.shop/us",
            texts["intro"].format(title=title, label=label),
            "",
            texts["no_income"],
            texts["ai_disclosure"],
            "", texts["chapters"]]
        cursor = 0.0
        seen = set()
        for scene in scenes:
            section = scene.get("section")
            if section not in seen:
                seen.add(section)
                if str(section).startswith("way_"):
                    try:
                        n = int(str(section).split("_")[1])
                        way_titles = texts["way_titles"] or [
                            way["title"] for way in WAYS]
                        label_section = (
                            f"{texts['way']} {n}: "
                            f"{way_titles[n - 1]}")
                    except Exception:
                        label_section = str(section)
                else:
                    label_section = texts["sections"].get(
                        section, section)
                lines.append(f"{_timestamp(cursor)} {label_section}")
            duration = scene.get("duration_seconds")
            if not duration:
                words = len(re.findall(
                    r"\S+", str(scene.get("narration") or "")))
                duration = words / NARRATION_WORDS_PER_SECOND \
                    if words else 60
            cursor += float(duration)
        if affiliate.get("url"):
            lines += ["",
                      texts["tool"].format(
                          product=affiliate.get("product_name")),
                      affiliate["url"],
                      (affiliate.get("disclosure")
                       if str(language_code or "en")[:2].lower()
                       == "en" else None)
                      or texts["affiliate"]]
        lines += ["", texts["comment"]]
        return "\n".join(lines)

    @staticmethod
    def _pinned_comment(affiliate: Dict[str, Any],
                        language_code: str = "en") -> Optional[str]:
        """Comentário fixado com disclosure no idioma do perfil.

        Review PR #47: descrição foi localizada, mas o pinned
        continuava em inglês p/ DE/ES/FR/PT.
        """
        lang = str(language_code or "en")[:2].lower()
        texts = _DESCRIPTION_TEXTS.get(
            lang, _DESCRIPTION_TEXTS["en"])
        pinned = "ChamaLead: https://chamalead.shop/us"
        if affiliate.get("url"):
            pinned += " | " + texts["pinned"].format(
                url=affiliate["url"])
        return pinned


    def _enforce_long_vetting_gate(self, production_dir,
                                   materialized, warnings,
                                   now=None):
        """P0.22 fail-closed: producao longa so com vetagem ok.

        skipped/desligada/teto 0/parcial/falha/sem evidencia
        individual bloqueia. Override so por registro auditavel
        completo (quem, batidas dispensadas, motivo, data, hashes
        dos ativos selecionados) em vetting-override.json na pasta
        de producao ou OPP_VETTING_OVERRIDE_FILE; env generico
        OPP_ALLOW_NOT_VETTED_LONG nao libera mais nada.
        """
        vetting = (self._dynamic_info or {}).get(
            "vision_vetting") or {}
        licensed = [m for m in materialized
                    if m.get("kind") == "licensed"]
        asset_hashes = sorted({
            str(m.get("downloaded_sha256") or
                (m.get("selected_asset") or {}).get("sha256") or "")
            for m in licensed} - {""})
        # Evidencia vale p/ a batida em que foi vetada: aprovado
        # p/ way_1 nao prova correspondencia em way_3. Decisao,
        # descricao, modelo e SHA256 sao revalidados no gate
        # (defesa em profundidade contra cache/registro adulterado).
        evidence_keys = {
            (str(e.get("beat")), str(e.get("candidate_id")))
            for e in vetting.get("candidate_evidence") or []
            if valid_vetting_evidence(e)}
        unevidenced = [m for m in licensed
                       if (str(m.get("beat")),
                           f"{(m.get('selected_asset') or {}).get('source')}"
                           f":{(m.get('selected_asset') or {}).get('source_asset_id')}")
                       not in evidence_keys]
        problems = []
        if vetting.get("status") != "ok":
            problems.append(
                f"vision_vetting.status={vetting.get('status')!r} "
                "(exigido 'ok')")
        if vetting.get("not_vetted_beats"):
            problems.append("batidas NOT_VETTED: " + ", ".join(
                vetting["not_vetted_beats"]))
        if unevidenced:
            problems.append(
                f"{len(unevidenced)} plano(s) licenciado(s) sem "
                "evidência semântica individual")
        if not problems:
            return
        problem_beats = sorted(
            set(vetting.get("not_vetted_beats") or [])
            | {str(m.get("beat")) for m in unevidenced}
            | (set(vetting.get("beats") or [])
               if vetting.get("status") == "skipped" else set()))
        if vetting.get("status") != "ok" and not problem_beats:
            # Parcial sem batida nomeada (ex.: aprovado nao
            # selecionado sem evidencia) nao dispensa com
            # waived_beats vazio: override cobre todas.
            problem_beats = sorted(
                set(vetting.get("beats") or [])
                | {str(m.get("beat")) for m in licensed})
        override_path = Path(os.getenv(
            "OPP_VETTING_OVERRIDE_FILE", "").strip()
            or production_dir / "vetting-override.json")
        record, reasons = None, []
        if override_path.is_symlink():
            reasons.append("arquivo de override é symlink")
        elif override_path.is_file():
            try:
                record = json.loads(override_path.read_text(
                    encoding="utf-8"))
            except Exception as exc:
                reasons.append(f"override ilegível: {exc}")
        else:
            reasons.append(f"sem registro de override em "
                           f"{override_path}")
        if isinstance(record, dict):
            if not str(record.get("authorized_by") or "").strip():
                reasons.append("override sem authorized_by")
            if not str(record.get("reason") or "").strip():
                reasons.append("override sem reason")
            try:
                authorized_at = datetime.fromisoformat(str(
                    record.get("authorized_at") or "").replace(
                        "Z", "+00:00"))
                if authorized_at.tzinfo is None:
                    authorized_at = authorized_at.replace(
                        tzinfo=timezone.utc)
                reference = _aware(now) or datetime.now(
                    timezone.utc)
                # Sem tolerância: qualquer authorized_at posterior
                # ao horário de referência é futuro e bloqueia
                # (P1 reauditoria; relógio do registro não autoriza
                # antes de existir).
                if authorized_at > reference:
                    reasons.append(
                        "override com authorized_at no futuro")
                elif authorized_at < reference - timedelta(days=30):
                    reasons.append(
                        "override expirado (authorized_at há mais "
                        "de 30 dias; revise de novo)")
            except ValueError:
                reasons.append("override sem authorized_at ISO válido")
            if not isinstance(record.get("waived_beats"), list):
                reasons.append("override waived_beats não é lista")
            waived = {str(b) for b in
                      record.get("waived_beats") or []
                      if isinstance(b, str)}
            if not set(problem_beats) <= waived:
                reasons.append(
                    "override não cobre as batidas: " + ", ".join(
                        sorted(set(problem_beats) - waived)))
            if not isinstance(record.get("asset_hashes"), list):
                reasons.append("override asset_hashes não é lista")
            hashes = {str(h) for h in
                      record.get("asset_hashes") or []
                      if isinstance(h, str)}
            if licensed and not asset_hashes:
                reasons.append(
                    "ativos licenciados sem hash p/ o override "
                    "cobrir; recusa honesta")
            if not set(asset_hashes) <= hashes:
                reasons.append(
                    "override não cobre os hashes dos ativos "
                    "selecionados")
        elif record is not None:
            reasons.append("override não é objeto JSON")
        if reasons:
            raise OpportunityBlocked(
                "produção longa bloqueada (fail-closed P0.22): "
                + "; ".join(problems)
                + ". Corrija a vetagem (teste isolado "
                "cloud_hub.vision_vetting; suba "
                "OPP_DYNAMIC_VISION_MAX_CALLS se foi teto) ou "
                "registre override auditável completo em "
                f"{override_path} (authorized_by, waived_beats, "
                "reason, authorized_at, asset_hashes). "
                "OPP_ALLOW_NOT_VETTED_LONG não libera mais. "
                "Override: " + "; ".join(reasons),
                diagnostic={"vision_vetting": vetting,
                            "problem_beats": problem_beats,
                            "asset_hashes": asset_hashes,
                            "override_path": str(override_path),
                            "override_reasons": reasons,
                            "dynamic": self._dynamic_info})
        self._dynamic_info["vetting_override"] = {
            "authorized_by": record.get("authorized_by"),
            "waived_beats": record.get("waived_beats"),
            "reason": record.get("reason"),
            "authorized_at": record.get("authorized_at"),
            "asset_hashes": record.get("asset_hashes"),
            "problems_waived": problems,
            "path": str(override_path)}
        warnings.append(
            "produção longa liberada por override auditável de "
            f"vetagem ({record.get('authorized_by')}: "
            f"{record.get('reason')})")

    # -- fluxo principal ----------------------------------------------------
    def produce(self, profile_key: str = "us_aibusinessus", *,
                rank: Optional[int] = None,
                opportunity_id: Optional[str] = None,
                dry_run: bool = False, allow_partial: bool = False,
                job_only: bool = False, force_render: bool = False,
                proof_seconds: Optional[float] = None,
                now: Optional[datetime] = None) -> Dict[str, Any]:
        self._started = self._monotonic()
        self._playbook = None
        self._demo_assets = {}
        # Fail-fast: override de thumb invalido bloqueia em
        # segundos, antes de carregar oportunidade, buscar,
        # vetar (minutos de llava) ou renderizar. Dry-run nao
        # bloqueia: e diagnostico somente-leitura e o plano ja
        # reporta invalid_reason/expected_path (review #46).
        # Job-only mantem o bloqueio: materializa cenas/vetagem.
        if not dry_run:
            self._validate_thumbnail_override_fail_fast()
        now = _aware(now) or datetime.now(timezone.utc)
        if proof_seconds is not None and not (
                15.0 <= float(proof_seconds) <= 120.0):
            raise OpportunityBlocked(
                "prova de ritmo só entre 15s e 120s (ex.: 60); "
                "prova maior renderizaria o vídeo cheio pulando o "
                "QC de duração")
        if rank is None and not opportunity_id:
            raise OpportunityBlocked(
                "informe --produce-approved-rank N ou "
                "--produce-approved <id>")
        opp, resolved_rank = self._load_opportunity(
            profile_key, rank, opportunity_id, now)
        scenes = self._validate_opportunity(
            opp, allow_partial=allow_partial)
        profile = self._profile(profile_key)
        language_code = _LANGUAGE_CODES.get(
            (profile.language or "en")[:2], "en-US")
        brief = opp.get("brief") or {}
        affiliate = self._affiliate(opp, profile)
        self._architect_rank = resolved_rank
        # Titulo do content_architect (SEO do pilar); "7 Ways"
        # so no legado OPP_CONTENT_ARCHITECT=0.
        title = self._architect_title(
            opp, brief, affiliate, language_code,
            rank=resolved_rank)
        self._title_final = title
        plan = self._plan(opp, resolved_rank, scenes, profile,
                          proof_seconds=proof_seconds)
        if dry_run:
            return plan
        production_dir = self._production_dir(opp)
        if production_dir.is_symlink():
            raise OpportunityBlocked(
                "diretório de produção é symlink; escrita recusada")
        production_dir.mkdir(parents=True, exist_ok=True)
        self._emit(
            f"piloto #{resolved_rank or '-'} {title!r} · cenas "
            f"{len(scenes)}/{plan['scenes_total']} · afiliado "
            f"{affiliate['status']} · thumbnail "
            f"{plan['thumbnail']['status']} · upload DESLIGADO · "
            f"render estimado ~{plan['render']['estimated_range_minutes'][0]}"
            f"-{plan['render']['estimated_range_minutes'][1]} min")
        job, created = self._ensure_job(
            opp, profile, affiliate, title, language_code, now,
            idempotency_key=(f"opp-pilot-proof:{opp['id']}"
                             if proof_seconds else None))
        job_id = job.id
        warnings: List[str] = []
        if job.topic and job.topic != title:
            warnings.append(
                f"título do job existente ({job.topic!r}) difere do "
                f"título final atual ({title!r}); job idempotente "
                "preservado sem duplicar")
        claim = self._claim_job(
            job_id, force_render=force_render or bool(proof_seconds),
            now=now)
        if claim == "awaiting":
            # No-op idempotente NÃO sobrescreve production-report/
            # metadata da produção anterior com um resumo vazio.
            return self._result(
                opp, resolved_rank, job_id, DB_STATUS_AWAITING,
                "awaiting_derik_review", affiliate,
                plan["thumbnail"], {"source": "cached_job",
                                    "llm_calls_used": 0, "cached": True},
                [], production_dir, warnings + [
                    "job já estava AWAITING_APPROVAL; no-op "
                    "idempotente, relatório anterior preservado "
                    "(use --force-render p/ renderizar de novo sem "
                    "duplicar job)"],
                created=False, idempotent=True,
                partial_scenes=plan["partial"])
        if claim == "busy":
            raise OpportunityBlocked(
                "piloto já está em produção (job PROCESSING) em "
                "outra execução; nada duplicado — aguarde terminar "
                "ou, se travou há mais de 4h, rode de novo p/ retomar")
        try:
            return self._produce_claimed(
                opp, resolved_rank, job, job_id, created, warnings,
                brief, scenes, title, affiliate, language_code,
                profile, production_dir, job_only=job_only,
                proof_seconds=proof_seconds, now=now)
        except Exception:
            # Falha/budget não deixa o job preso em PROCESSING:
            # volta p/ QUEUED retomável sem regastar cache.
            try:
                self._update_job(job_id, status="QUEUED")
            except Exception:
                pass
            raise

    def _produce_claimed(self, opp, resolved_rank, job, job_id,
                         created, warnings, brief, scenes, title,
                         affiliate, language_code, profile,
                         production_dir, *, job_only,
                         proof_seconds=None, now=None):
        # Job já claimado (PROCESSING) pelo chamador; os retornos
        # job_only/budget devolvem p/ QUEUED explicitamente.
        cached_script = (job.script_data or {}).get("script")
        script, script_info = self._build_script(
            opp, brief, scenes, title, affiliate, language_code,
            cached_script if isinstance(cached_script, dict) else None)
        estimated_seconds = estimate_script_duration_seconds(script)
        script_info = {**script_info,
                       "words": script_word_count(script),
                       "estimated_duration_seconds":
                           round(estimated_seconds, 1),
                       "qc_min_duration_seconds":
                           QC_MIN_DURATION_SECONDS}
        if estimated_seconds < SCRIPT_MIN_ESTIMATED_SECONDS:
            raise OpportunityBlocked(
                f"roteiro bloqueado antes do render: "
                f"{script_info['words']} palavras ≈ "
                f"{estimated_seconds:.0f}s estimados, abaixo do "
                f"mínimo de {SCRIPT_MIN_ESTIMATED_SECONDS:.0f}s "
                f"(QC STANDARD_10MIN exige "
                f"{QC_MIN_DURATION_SECONDS:.0f}s); nada renderizado")
        self._emit(f"roteiro pronto ({script_info['source']}, "
                   f"{script_info['llm_calls_used']} chamada(s) LLM "
                   f"local, custo 0, {script_info['words']} palavras "
                   f"≈ {estimated_seconds:.0f}s estimados)")
        self._script_audit = audit_manual_script(
            script, title=title,
            affiliate_configured=bool(affiliate.get("url")),
            guarantee_reason=_guarantee_reason,
            script_info=script_info)
        script_info = {**script_info, "audit": self._script_audit}
        _audit_name = ("script-audit-proof.json" if proof_seconds
                       else "script-audit.json")
        _full_name = ("script-full-proof.txt" if proof_seconds
                      else "script-full.txt")
        for _name in (_audit_name, _full_name):
            if (production_dir / _name).is_symlink():
                raise OpportunityBlocked(
                    f"{_name} e symlink; escrita recusada")
        (production_dir / _audit_name).write_text(json.dumps(
            self._script_audit, ensure_ascii=False, indent=2),
            encoding="utf-8")
        (production_dir / _full_name).write_text(
            "\n\n".join(
                f"[{sc.get('section')}] "
                f"{sc.get('narration') or ''}"
                for sc in script.get("scenes") or []) + "\n",
            encoding="utf-8")
        shots = build_shot_list(script)
        full_shots = shots
        render_script = script
        self._playbook = playbook_report(
            opp=opp, brief=brief, profile_key=opp["profile_key"],
            language=(profile.language or "en"),
            handle=profile.channel_handle, title=title,
            affiliate=affiliate, shots=full_shots,
            production_dir=production_dir,
            proof_seconds=proof_seconds,
            bofu_plan=self._bofu_plan(profile), script=script,
            now=now)
        _demo = self._playbook.get("demo") or {}
        if not _demo.get("ok"):
            _msg = ("missing_demo: demo real da ferramenta "
                    f"{_demo.get('tool')!r} ausente/invalida; "
                    f"{_demo.get('error') or ''}; "
                    "request da Pipa em "
                    f"{(_demo.get('pipa_request') or {}).get('request_json')}; "
                    "B-roll generico nao substitui")
            warnings.append(_msg)
            self._emit(_msg)
            if True:  # missing_demo bloqueia prova e longo (28/12)
                raise OpportunityBlocked(
                    _msg + "; render bloqueado antes de "
                    "materializar/renderizar",
                    diagnostic={"playbook": self._playbook,
                                "demo": _demo})
        if proof_seconds:
            render_script, shots = proof_slice(
                script, full_shots, float(proof_seconds),
                include_demo=bool(_demo.get("ok")))
            self._emit(
                f"prova de {float(proof_seconds):.0f}s: "
                f"{len(shots)} planos dinâmicos p/ Derik aprovar "
                "o ritmo antes do render cheio; upload DESLIGADO"
                + ("; trecho demo real incluído"
                   if render_script.get("proof_demo_included")
                   else ""))
        if script.get("format") == ARCHITECT_FORMAT:
            _arch_shots = shots if proof_seconds else full_shots
            self._architect_report = architect_proof_report(
                render_script if proof_seconds else script,
                _arch_shots)
            self._playbook["content_architect"] = \
                self._architect_report
            self._emit(
                "content_architect: pilar="
                f"{self._architect_report.get('pilar')} "
                f"demo={self._architect_report.get('demo_ratio'):.0%} "
                "capitulos="
                f"{self._architect_report.get('chapters')}")
            if proof_seconds and not \
                    self._architect_report.get("ok"):
                raise OpportunityBlocked(
                    "architect_proof_gate: prova fora da "
                    "estrutura nova: " + "; ".join(
                        self._architect_report.get("errors")
                        or []),
                    diagnostic={
                        "content_architect":
                            self._architect_report,
                        "playbook": self._playbook})
        # Demo validada entra de verdade nos planos way_4 (sem
        # isto o gate passava e o render usava B-roll licenciado).
        if _demo.get("ok") and not proof_seconds:
            # Demo-first 60-70% no longo; prova mantem fatia
            # diagnostica com trecho demo (proof_slice).
            allocate_demo_first(full_shots)
            _retention = retention_report(
                script, full_shots, demo_expected=True,
                title=title)
            self._playbook["retention"] = _retention
            if not _retention.get("ok"):
                raise OpportunityBlocked(
                    "retention_gate: " + "; ".join(
                        _retention.get("errors") or []),
                    diagnostic={"playbook": self._playbook,
                                "retention": _retention})
        self._demo_assets = apply_demo_assets(
            shots, _demo, production_dir)
        materialized = self._materialize_dynamic_shots(
            opp, shots, production_dir, language_code)
        if proof_seconds and \
                script.get("format") == ARCHITECT_FORMAT:
            # Review #79: gate final sobre planos materializados
            # (asset demo_real presente, sem substituicao).
            self._architect_report = architect_proof_report(
                render_script, materialized, require_assets=True)
            self._playbook["content_architect"] = \
                self._architect_report
            if not self._architect_report.get("ok"):
                raise OpportunityBlocked(
                    "architect_proof_gate pos-materializacao: "
                    + "; ".join(self._architect_report.get(
                        "errors") or []),
                    diagnostic={
                        "content_architect":
                            self._architect_report,
                        "playbook": self._playbook})
        self._write_contact_sheet(
            production_dir, materialized, proof=bool(proof_seconds))
        thumbnail = self._thumbnail(
            opp, brief, title, materialized, production_dir,
            allow_paid=True,
            language_code=language_code, video_job_id=job_id)
        _music = write_music_request(
            production_dir, title=title,
            theme=str(brief.get("theme") or brief.get("angle") or ""),
            language=language_code, video_job_id=job_id)
        self._music_request = _music
        if _music.get("fulfilled"):
            self._emit(
                "trilha Pipa (Gemini web) encontrada; mix "
                f"audivel volume {MUSIC_MIX['volume']} "
                f"({MUSIC_MIX['volume_db']}dB) ducking suave "
                f"ratio {MUSIC_MIX['sidechain_ratio']} sob "
                "narracao, loudnorm TP=-1.5, proveniencia "
                "pipa_gemini_web_music")
        else:
            warnings.append(
                "sem trilha Pipa ainda (music-request pending_pipa); "
                "render sem trilha, declarado")
        qr = self._qr(affiliate, production_dir)
        _arch_pkg = (script.get("content_architect") or {})
        description = (_arch_pkg.get("description")
                       if script.get("format")
                       == ARCHITECT_FORMAT else None) or \
            self._description(
                title, brief, script.get("scenes") or scenes,
                affiliate, language_code=language_code)
        tags = ["AI business", "AI tools", "make money with AI",
                "AI costs", "beginner AI", "AI automation"]
        script_scenes = []
        cursor = 0.0
        for shot in materialized:
            duration = float(shot.get("duration_seconds") or 6.5)
            script_scenes.append({
                "index": shot.get("index"),
                "section": shot.get("section"),
                "way_number": shot.get("way_number"),
                "timestamp": f"{_timestamp(cursor)}-"
                             f"{_timestamp(cursor + duration)}",
                "duration_seconds": duration,
                "narration": shot.get("narration_excerpt"),
                "b_roll_visual": shot.get("query"),
                "b_roll_query": shot.get("query"),
                "on_screen_text": shot.get("on_screen_text"),
                "kind": shot.get("kind"),
                "graphic_style": shot.get("graphic_style"),
                "card_body": card_keywords(
                    str(shot.get("narration_excerpt") or ""))
                if shot.get("kind") == "graphic" else "",
                "local_asset_path": shot["local_asset_path"],
                "asset_origin": shot["asset_origin"],
                "downloaded_sha256": shot["downloaded_sha256"],
                "selected_asset": shot["selected_asset"],
                "mix_role": shot.get("mix_role"),
                "camera_motion": shot.get("camera_motion"),
                "motion": shot.get("motion"),
                "demo_crop_top_ratio": (
                    (shot.get("selected_asset") or {}).get(
                        "crop_top_ratio")
                    if (shot.get("selected_asset") or {}).get(
                        "crop_top_ratio") is not None
                    else (shot.get("demo_asset") or {}).get(
                        "crop_top_ratio")),
                "demo_first": bool(shot.get("demo_first")),
                "proof_demo_excerpt": bool(
                    shot.get("proof_demo_excerpt")),
                "demo_segment_offset_seconds": (
                    (shot.get("selected_asset") or {}).get(
                        "demo_segment_offset_seconds")
                    if (shot.get("selected_asset") or {}).get(
                        "demo_segment_offset_seconds") is not None
                    else shot.get(
                        "demo_segment_offset_seconds")),
                "pattern_interrupt": bool(
                    shot.get("pattern_interrupt")),
                "hook_overlay_burned": bool(
                    shot.get("hook_overlay_burned"))})
            cursor += duration
        script_data = {
            "opportunity_pilot": True, "opportunity_id": opp["id"],
            "pilot_version": PILOT_VERSION, "title": title,
            "brief": {k: brief.get(k) for k in (
                "angle", "promise", "audience", "structure", "format",
                "thumbnail_text", "risks", "theme", "intent", "line")},
            "script": script, "script_info": script_info,
            "editorial_format": script.get("format")
            or MANUAL_FORMAT,
            "content_architect": getattr(
                self, "_architect_report", None),
            "playbook": getattr(self, "_playbook", None),
            "dynamic": self._dynamic_info,
            "scene_requests": (self._dynamic_info or {}).get(
                "scene_requests"),
            "music_request": {
                k: (getattr(self, "_music_request", {}) or {}).get(k)
                for k in ("status", "provenance", "request_json",
                          "request_md", "invalid_reason")},
            "music": (
                {"status": "fulfilled_pipa_gemini_web",
                 "provenance": MUSIC_PROVENANCE,
                 "path": ((getattr(self, "_music_request", {})
                           or {}).get("fulfilled") or {})
                 .get("path"),
                 "mix": MUSIC_MIX,
                 "volume": MUSIC_MIX["volume"],
                 "volume_db": MUSIC_MIX["volume_db"]}
                if (getattr(self, "_music_request", {}) or {})
                .get("fulfilled") else
                {"status": "pending_pipa_no_music",
                 "provenance": None, "path": None}),
            "proof_seconds": proof_seconds,
            "script_full": "\n\n".join(
                str(s.get("narration") or "")
                for s in render_script["scenes"]),
            "scenes": script_scenes, "description": description,
            "tags": tags,
            "affiliate": {k: v for k, v in affiliate.items()
                          if k != "url"},
            "affiliate_url_present": bool(affiliate.get("url")),
            "upload_enabled": False}
        self._update_job(
            job_id, status="PROCESSING",
            topic=(title if script.get("format")
                   == ARCHITECT_FORMAT else job.topic or title),
            script_data=script_data,
            thumbnail_data={k: v for k, v in thumbnail.items()},
            injected_affiliate_url=affiliate.get("url"),
            error_message=None)
        _vet = (self._dynamic_info or {}).get("vision_vetting") or {}
        if _vet.get("status") != "ok":
            # Prova com vetagem parcial/timeout NUNCA e aprovacao
            # silenciosa: aviso no relatorio + console, longo
            # segue bloqueado pelo gate fail-closed.
            _msg = ("VETAGEM VISUAL NAO OK "
                    f"(status={_vet.get('status')!r}, "
                    f"not_vetted={_vet.get('not_vetted_beats')}); "
                    "prova e so diagnostico, render longo "
                    "BLOQUEADO ate vetagem ok/override auditavel")
            warnings.append(_msg)
            self._emit(_msg)
        if not proof_seconds:
            self._enforce_long_vetting_gate(
                production_dir, materialized, warnings, now=now)
        if job_only:
            self._update_job(job_id, status="QUEUED")
            result = self._result(
                opp, resolved_rank, job_id, "QUEUED", "job_created",
                affiliate, thumbnail, script_info, materialized,
                production_dir, warnings, created=created,
                qr=qr, description=description, tags=tags,
                partial_scenes=len(scenes) < 7,
                proof_seconds=proof_seconds,
                language_code=language_code)
            self._write_report(production_dir, result,
                               proof=bool(proof_seconds))
            return result
        if self._budget_exceeded():
            self._update_job(job_id, status="QUEUED")
            result = self._result(
                opp, resolved_rank, job_id, "QUEUED",
                "partial_time_budget", affiliate, thumbnail,
                script_info, materialized, production_dir,
                warnings + ["orçamento de tempo esgotado antes do "
                            "render; rode o mesmo comando p/ retomar "
                            "(roteiro/cenas em cache, sem regastar)"],
                created=created, qr=qr, description=description,
                tags=tags, language_code=language_code)
            self._write_report(production_dir, result,
                               proof=bool(proof_seconds))
            return result
        # PVC V2 pre-render: slide demais/sem cena real bloqueia
        # ANTES de gastar render (missing_scene), nunca depois.
        _pre = evaluate_pvc(
            shots=materialized, title=title,
            theme=str((opp.get("brief") or {}).get("theme") or ""),
            thumbnail_text=str(thumbnail.get("text") or ""),
            hook_text=str((render_script["scenes"][0].get("narration")
                           if render_script.get("scenes") else "")),
            language_code=language_code,
            planned_seconds=float(proof_seconds or
                script.get("estimated_seconds") or 60),
            actual_seconds=float(proof_seconds or
                script.get("estimated_seconds") or 60),
            proof=bool(proof_seconds),
            vision_vetting_status="ok", cta_text=description)
        _scene_codes = {"GRAPHIC_EXCESS", "GRAPHIC_RUN_LONG",
                        "REAL_SCENES_INSUFFICIENT", "DEMO_MISSING"}
        _missing_scene = [i for i in _pre["issues"]
                          if i["code"] in _scene_codes]
        if _missing_scene:
            raise OpportunityBlocked(
                "missing_scene: cenas reais/demo insuficientes "
                "antes do render — "
                + "; ".join(i["evidence"] for i in _missing_scene)
                + "; scene-request gravado, gerar/buscar cena "
                "real contextual e rerodar (sem slide substituto)")
        # Render existente (desktop_node.render_video): narração,
        # legendas amarelas, montagem 1080p30, loudnorm true-peak,
        # Quality Gate + ValidatorAgent, metadata p/ revisão.
        # Upload não existe neste caminho: nenhuma flag liga.
        self._update_job(job_id, status="PROCESSING")
        self._emit("render piloto iniciado (1080p30, legendas "
                   "amarelas, QC existente; sem upload/publicação)")
        pilot_result: Dict[str, Any] = {}
        _qr_windows = (
            (landing_qr_windows(
                 script_scenes,
                 (script.get("proof_actual_seconds")
                  if proof_seconds else None)
                 or proof_seconds)
             if qr.get("target") == "landing"
             else affiliate_qr_windows(script_scenes,
                                       proof_seconds))
            if qr.get("status") == "generated" else [])
        job_data = {
            "job_id": str(job_id), "topic": title,
            "language": language_code, "script_data": script_data,
            "thumbnail_data": thumbnail,
            "injected_affiliate_url": affiliate.get("url"),
            "niche": profile.niche, "type": "LONG",
            "channel_identifier": language_code,
            "production_profile": ("PROOF_60S" if proof_seconds
                                   else "STANDARD_10MIN"),
            "proof_seconds": proof_seconds,
            "dynamic_shots": True,
            # Desktop le job_data["scenes"] p/ nao aplicar zoom/
            # crop sobre card/demo; sem isto texto cortava e
            # demo perdia a direita (prova 29/12).
            "scenes": script_scenes,
            "opportunity_pilot": True, "upload_enabled": False,
            "render_width": 1920, "render_height": 1080,
            "skip_shorts": True,
            "skip_background_music": not bool(
                (getattr(self, "_music_request", {}) or {})
                .get("fulfilled")),
            "pipa_music_path": (
                ((getattr(self, "_music_request", {}) or {})
                 .get("fulfilled") or {}).get("path")),
            "music_mix": MUSIC_MIX,
            "music_provenance": (
                MUSIC_PROVENANCE if (getattr(
                    self, "_music_request", {}) or {})
                .get("fulfilled") else None),
            # QR so entra no render com janela de CTA final real;
            # prova truncada sem CTA: sem QR, sem rotulo.
            "affiliate_qr_windows": _qr_windows,
            "affiliate_qr_path": (qr.get("path") if _qr_windows
                                  else None),
            "affiliate_qr_end_card": bool(
                _qr_windows and qr.get("target") == "landing"),
            "affiliate_qr_label": (
                affiliate_qr_label(language_code)
                if _qr_windows else None),
            "thumbnail_path": thumbnail.get("selected_path")
            or thumbnail.get("provisional_path"),
            "_pilot_result": pilot_result}
        render_fn = self._render_fn
        if render_fn is None:
            import desktop_node  # só no notebook do Derik (render real)
            render_fn = desktop_node.render_video
        try:
            outcome = render_fn(job_data)
        except Exception as exc:
            outcome = False
            pilot_result.setdefault(
                "error", f"render exceção ({type(exc).__name__})")
        # PVC: ultimo gate editorial, independente do QC tecnico.
        self._pvc = evaluate_pvc(
            shots=materialized, title=title,
            theme=str((opp.get("brief") or {}).get("theme") or ""),
            thumbnail_text=str(thumbnail.get("text") or ""),
            hook_text=str((render_script["scenes"][0].get("narration")
                           if render_script.get("scenes") else "")),
            language_code=language_code,
            planned_seconds=float(
                script.get("proof_actual_seconds")
                or proof_seconds
                or script.get("estimated_seconds") or 0),
            actual_seconds=float(pilot_result.get("video_seconds")
                or pilot_result.get("duration_seconds") or 0),
            rendered_video_seconds=pilot_result.get("video_seconds"),
            rendered_audio_seconds=pilot_result.get("audio_seconds"),
            video_path=pilot_result.get("final_video_path"),
            qr_status=str(pilot_result.get(
                "affiliate_qr_label_status") or ""),
            qr_present=bool(_qr_windows) if qr.get("status")
                == "generated" else False,
            # "not ok" contem "ok": so o prefixo exato do
            # sync_gate aprova; ausente = sem evidencia.
            sync_ok=(True if str(pilot_result.get("sync_gate")
                                 or "").lower().startswith(
                                     "sync ok")
                     else False if pilot_result.get("sync_gate")
                     else None),
            black_frame_samples=int(
                pilot_result.get("black_frame_samples") or 0),
            proof=bool(proof_seconds),
            vision_vetting_status=str(_vet.get("status") or ""),
            cta_text=description)
        if not self._pvc["ok"]:
            warnings.append("PVC NO-GO editorial: "
                            + "; ".join(self._pvc["reasons"]))
            self._emit(warnings[-1])
        if outcome is True and not self._pvc["ok"]:
            # PVC e o ultimo gate tambem no longo: NO-GO nao
            # vira awaiting review so porque renderizou.
            self._update_job(job_id, status="QUEUED",
                             error_message="PVC NO-GO editorial")
            status = ("proof_editorial_no_go" if proof_seconds
                      else "editorial_no_go")
            db_status = "QUEUED"
        elif outcome is True and proof_seconds:
            # Prova de ritmo: não é o vídeo final, não entra em
            # AWAITING_APPROVAL nem publica; job volta retomável.
            self._update_job(job_id, status="QUEUED",
                             error_message=None)
            status, db_status = "proof_ready_for_derik", "QUEUED"
        elif outcome is True:
            # Mesmo encadeamento do execute_claimed_job existente.
            for next_status in ("RENDERED", "QC_PENDING",
                                "QC_APPROVED", DB_STATUS_AWAITING):
                self._update_job(job_id, status=next_status)
            status, db_status = "awaiting_derik_review", \
                DB_STATUS_AWAITING
        elif outcome == DB_STATUS_FAILED_QC:
            self._update_job(
                job_id, status=DB_STATUS_FAILED_QC,
                error_message="Quality Gate/Validator reprovou o "
                              "piloto (FAILED_QC); não publicar")
            status, db_status = "failed_qc", DB_STATUS_FAILED_QC
        else:
            self._update_job(
                job_id, status="FAILED",
                error_message=str(pilot_result.get("error")
                                  or f"render retornou {outcome!r}"))
            status, db_status = "render_failed", "FAILED"
        result = self._result(
            opp, resolved_rank, job_id, db_status, status, affiliate,
            thumbnail, script_info, materialized, production_dir,
            warnings, created=created, qr=qr,
            description=description, tags=tags,
            render_outcome=pilot_result,
            proof_seconds=proof_seconds,
            partial_scenes=len(scenes) < 7,
            language_code=language_code)
        self._write_report(production_dir, result,
                               proof=bool(proof_seconds))
        self._emit(f"piloto concluído: {status} · job {job_id} · "
                   f"relatório {result['qc_report_path']}")
        return result

    def _result(self, opp, rank, job_id, db_status, status, affiliate,
                thumbnail, script_info, materialized, production_dir,
                warnings, *, created, idempotent=False, qr=None,
                description=None, tags=None, render_outcome=None,
                partial_scenes=None, proof_seconds=None,
                language_code="en") -> Dict[str, Any]:
        render_outcome = render_outcome or {}
        return {
            "status": status, "pilot_version": PILOT_VERSION,
            "profile_key": opp["profile_key"], "rank": rank or None,
            "opportunity_id": opp["id"], "score": opp.get("score"),
            "title_final": getattr(self, "_title_final", None)
            or manual_title(opp.get("brief") or {}),
            "title_approved_original": opp.get("title_final")
            or opp.get("title_suggested"),
            "editorial_format": (
                ARCHITECT_FORMAT if self._architect_enabled()
                else MANUAL_FORMAT),
            "content_architect": getattr(
                self, "_architect_report", None),
            "playbook": getattr(self, "_playbook", None),
            "dynamic_shots": {
                "target_shot_seconds": [5, 8],
                "expected_shots_full": [80, 100],
                "search_max_calls":
                    self.pconfig.dynamic_search_max_calls,
                "vision_vetting_max_calls":
                    self.pconfig.dynamic_vision_max_calls,
                "photo_max_ratio": 0.20,
                "rhythm_gate": "plano >10s, asset repetido ou "
                               "foto >20% reprova antes do render"},
            "proof_seconds": proof_seconds,
            "dynamic": self._dynamic_info,
            "video_job_id": str(job_id), "job_created": created,
            "idempotent": idempotent,
            "idempotency_key": (
                f"opp-pilot-proof:{opp['id']}" if proof_seconds
                else f"opp-pilot:{opp['id']}"),
            "db_status": db_status, "review_status": REVIEW_STATUS,
            "partial_scenes": partial_scenes if partial_scenes
            is not None else (
                len(materialized) < len(
                    (opp.get("visual_plan") or {}).get("scenes") or [])
                if materialized else False),
            "scenes": materialized,
            "script": script_info,
            "thumbnail": thumbnail,
            "affiliate": {k: v for k, v in affiliate.items()
                          if k != "url"},
            "affiliate_pending": affiliate.get("affiliate_pending"),
            "affiliate_url_present": bool(affiliate.get("url")),
            "qr": qr or {"status": "affiliate_pending"
                         if not affiliate.get("url") else "qr_pending",
                         "path": None},
            "description": description, "tags": tags or [],
            "pinned_comment": (
                getattr(self, "_architect_pinned", None)
                if self._architect_enabled() else None)
            or self._pinned_comment(
                affiliate, language_code=language_code),
            "video_path": render_outcome.get("final_video_path"),
            "metadata_path": render_outcome.get("metadata_path"),
            "thumbnail_path": render_outcome.get("thumbnail_path")
            or thumbnail.get("selected_path")
            or thumbnail.get("provisional_path"),
            "failure_stage": render_outcome.get("failure_stage"),
            "failure_detail": render_outcome.get("failure_detail"),
            "render_error": render_outcome.get("error"),
            "qc": {"outcome": status,
                   "gate": render_outcome.get("qc_gate"),
                   "failure_stage": render_outcome.get(
                       "failure_stage"),
                   "note": "Quality Gate cena-preta/legenda + "
                           "ValidatorAgent do desktop_node; "
                           "FAILED_QC nunca é sucesso"},
            "production_dir": str(production_dir),
            "qc_report_path": str(production_dir / (
                "production-report-proof.json" if proof_seconds
                else "production-report.json")),
            "production_metadata_path": str(
                production_dir / "metadata.txt"),
            "elapsed_seconds": round(
                self._monotonic() - self._started, 1),
            "time_budget_seconds": self.pconfig.time_budget_seconds,
            "quota_units": 0,
            "openrouter_calls": (thumbnail.get("openrouter") or {})
            .get("calls_made", 0),
            "openrouter_cost_committed_usd":
                (thumbnail.get("openrouter") or {}).get(
                    "cost_committed_usd"),
            "openrouter_cost_actual_usd":
                (thumbnail.get("openrouter") or {}).get(
                    "cost_actual_usd"),
            "homologation": {
                "contact_sheet": self._contact_sheet,
                "script_audit": self._script_audit,
                "scene_manifest": (self._dynamic_info or {}).get(
                    "scene_narration_map"),
                "visual_inspection": (self._dynamic_info or {}).get(
                    "vision_vetting"),
                "audio": {
                    "sync_gate": render_outcome.get("sync_gate"),
                    "note": "loudness/true-peak do render; escuta "
                            "humana continua pendente"},
                "automatic_validation": {
                    "script_audit_ok": bool(
                        (self._script_audit or {}).get("ok")),
                    "professional_video_critic": getattr(self, "_pvc", None),
                    "rhythm_gate_ok": bool(
                        ((self._dynamic_info or {}).get(
                            "rhythm_gate") or {}).get("ok")),
                    "vision_vetting_status": (
                        (self._dynamic_info or {}).get(
                            "vision_vetting") or {}).get("status"),
                    "qc_outcome": status},
                "human_validation": {
                    "required": True,
                    "status": "pending_derik",
                    "items": ["thumbnail definitiva",
                              "escuta da narracao/trilha",
                              "qualidade visual sustentada",
                              "aprovacao do roteiro completo"]}},
            "upload_enabled": False, "publishes": False,
            "warnings": warnings,
            "note": "piloto local p/ revisão de Derik; nada foi "
                    "publicado e não há flag de upload neste caminho.",
        }

    @staticmethod
    def _write_report(production_dir: Path,
                      result: Dict[str, Any],
                      proof: bool = False) -> None:
        # Prova escreve arquivos próprios: nunca sobrescreve o
        # relatório/metadata do vídeo cheio aguardando revisão.
        report_name = ("production-report-proof.json" if proof
                       else "production-report.json")
        metadata_name = ("metadata-proof.txt" if proof
                         else "metadata.txt")
        if production_dir.is_symlink():
            raise OpportunityBlocked(
                "diretório de produção é symlink; escrita recusada")
        production_dir.mkdir(parents=True, exist_ok=True)
        for name in (report_name, metadata_name):
            if (production_dir / name).is_symlink():
                raise OpportunityBlocked(
                    f"{name} é symlink; escrita recusada")
        (production_dir / report_name).write_text(
            json.dumps(result, ensure_ascii=False, indent=2,
                       default=str), encoding="utf-8")
        lines = [build_metadata_text(title=str(result.get("title_final") or ""), description=str(result.get("description") or ""), tags=result.get("tags") or [], pinned_comment=str(result.get("pinned_comment") or "")), "=" * 40,
                 "DESCRIPTION:", result.get("description") or "",
                 "=" * 40,
                 f"TAGS: {', '.join(result.get('tags') or [])}",
                 "=" * 40,
                 f"STATUS: {result.get('status')} "
                 f"(db={result.get('db_status')}, "
                 f"review={result.get('review_status')})",
                 f"VIDEO_JOB: {result.get('video_job_id')}",
                 f"VIDEO: {result.get('video_path')}",
                 f"THUMBNAIL: {result.get('thumbnail')}",
                 f"AFFILIATE: {result.get('affiliate')} "
                 f"url_present={result.get('affiliate_url_present')} "
                 f"qr={result.get('qr')}",
                 f"PINNED COMMENT: {result.get('pinned_comment')}",
                 "UPLOAD: disabled (pilot path has no upload flag)",
                 "", "SCENES (licensed provenance):"]
        for scene in result.get("scenes") or []:
            asset = scene.get("selected_asset") or {}
            lines.append(
                f"- {scene.get('index')} {scene.get('section')} "
                f"{asset.get('source')} {asset.get('license')} "
                f"{asset.get('page_url')} sha256={asset.get('sha256')} "
                f"file={scene.get('local_asset_path')}")
        (production_dir / metadata_name).write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
