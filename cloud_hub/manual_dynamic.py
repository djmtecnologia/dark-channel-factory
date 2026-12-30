"""Formato manual "7 maneiras" + cenas dinâmicas (sprint 2026-12-15).

Derik rejeitou o piloto de 591s: 7 assets/~84s cada, repetindo e
chato, e pediu conteúdo que agregue na vida da pessoa — transformar
o viral num manual "7 maneiras de resolver seu problema".

Este módulo é a camada editorial/visual nova, pura e testável:

- título manual ``7 Ways to [problema] Without [dor]``;
- roteiro template honesto: problema -> 7 maneiras numeradas (passo
  a passo, exemplo, custo, erro a evitar) -> checklist aplicável
  -> CTA com disclosure; sem promessa garantida, sem número
  inventado como fato (exemplo rotulado hipotético);
- shot list a partir da narração: corte a cada 5-8s, 80-100 planos
  únicos num vídeo de ~570s, busca em lote por batida semântica,
  vídeo primeiro, foto com teto, gráfico local a cada ~35s;
- seleção com dedup duro (source_asset_id + SHA256) e vetagem por
  visão em folha de contato por batida, dentro de teto;
- gate de ritmo: reprova plano longo, asset repetido ou foto demais
  ANTES de declarar sucesso;
- prova de 60s: fatia inicial p/ Derik aprovar o ritmo antes do
  render cheio.

Nenhuma rede aqui: busca/download/visão são transportes injetados
pelo chamador (fontes licenciadas do opportunity_engine). Upload
não existe neste caminho.
"""
from __future__ import annotations

import hashlib
import io
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

MANUAL_FORMAT = "bofu_tutorial_v1"
LEGACY_MANUAL_FORMAT = "manual_7_ways_v1"
# Cache de roteiro: template/validacao mudou -> cache velho nao
# reaproveita (hook quebrado persistiu na prova 26/12 22:28).
# Bump manual + hash do template/validacao no carimbo.
SCRIPT_CACHE_VERSION = 2
SHOT_MIN_SECONDS = 5.0
SHOT_MAX_SECONDS = 8.0
SHOT_TARGET_SECONDS = 6.5
RHYTHM_MAX_SHOT_SECONDS = 10.0
PHOTO_MAX_RATIO = 0.20
GRAPHIC_EVERY_SECONDS = 35.0
WORDS_PER_SECOND = 3.15
# Piso de relevância (auditoria prova 60s 2026-12-16): plano com
# relevance_score 0 é cena genérica sem relação com a narração;
# nunca entra silencioso — rebusca ou gráfico local/recusa.
MIN_RELEVANCE_SCORE = 1.0
GRAPHIC_MAX_RATIO = 0.25
# Faixa WAY no topo (x0,y0,x1,y1) em 1920x1080: fora da zona da
# legenda inferior, sem sobrepor o texto queimado.
# Lower-third discreto dentro da area visivel do Ken Burns
# (zoom ate 1.5 centro: x320-1600, y180-900) e acima da
# legenda (y>=820): faixa no topo saia do quadro no zoom.
OVERLAY_BAND = (360, 44, 1560, 146)  # dentro da area segura do zoom 1.6x; borda cortava card (30/12)
# Versao da blocklist: manifest de candidatos de versao antiga
# (ou sem versao) e invalidado inteiro e rebuscado — asset
# selecionado sob regra antiga (logo realtor visivel) nunca
# reaproveita silencioso.
BLOCKLIST_VERSION = 10  # v10: kanban/task-board + aluguel ficticio (prova 26/12 22:28)
HOOK_OPENING_SECONDS = 7.0
HOOK_OPENING_SHOTS = 3
SUBTITLE_ZONE_TOP = 820


OUTPUT_TIMEZONE = "America/Sao_Paulo"


def output_date_folder(job_data=None, is_pilot=False, now=None):
    """Pasta videos_finais/DD-MM-YYYY na data local de Sao Paulo.

    Piloto/prova (upload desligado) usa HOJE local, nunca amanha nem
    UTC. scheduled_at explicito converte p/ America/Sao_Paulo.
    Legado sem agendamento mantem amanha (fluxo de publicacao)."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(OUTPUT_TIMEZONE)
    job_data = job_data or {}
    if job_data.get("scheduled_at"):
        try:
            iso = str(job_data["scheduled_at"]).replace("Z", "+00:00")
            parsed = datetime.fromisoformat(iso)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=tz)
            return parsed.astimezone(tz).strftime("%d-%m-%Y")
        except Exception:
            pass
    base = now or datetime.now(tz)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    local = base.astimezone(tz)
    if is_pilot or job_data.get("proof_seconds"):
        return local.strftime("%d-%m-%Y")
    return (local + timedelta(days=1)).strftime("%d-%m-%Y")



def graphic_fallback_budget(total_shots: int,
                            planned_graphics: int) -> int:
    """Fallbacks gráficos permitidos sem passar de 25% do total.

    Gráficos planejados (card a cada ~35s) já contam no teto:
    somar teto de fallback por cima viraria vídeo ~43% gráfico.
    """
    return max(0, int(total_shots * GRAPHIC_MAX_RATIO)
               - int(planned_graphics))

# As 7 maneiras do manual de custo (tema make_money/cost). Cada uma:
# título, passo a passo, exemplo, custo, erro a evitar, query visual.
WAYS: List[Dict[str, Any]] = [
    {"title": "Define the job before you buy any tool",
     "query": "person defining task software screen demonstration",
     "steps": ["Write the exact task in one sentence",
               "Describe what a finished result looks like",
               "Count how often the task really happens"],
     "example": "a weekly report you already produce by hand",
     "cost": "zero; this step is paper and honesty",
     "mistake": "buying a subscription to discover what you needed"},
    {"title": "Start with the smallest stack that finishes work",
     "query": "minimal workspace laptop coffee",
     "steps": ["Pick one main AI assistant",
               "Keep files and notes in one place you control",
               "Add a second tool only after a full week of use"],
     "example": "one assistant plus a folder beats five overlapping apps",
     "cost": "one subscription instead of a stack of them",
     "mistake": "stacking tools that all promise the same automation"},
    {"title": "Price the real usage, not the entry plan",
     "query": "calculator bills budgeting desk",
     "steps": ["Check credits, generations and seat limits",
               "Read the renewal price, not the intro discount",
               "Ask what happens when you hit the ceiling mid-month"],
     "example": "a cheap tier that blocks you at your busiest moment",
     "cost": "the second month is the honest price",
     "mistake": "budgeting only the advertised first-tier price"},
    {"title": "Automate only what already works by hand",
     "query": "workflow automation flowchart screen",
     "steps": ["Run the process manually once, end to end",
               "Time yourself and write down every step",
               "Automate the boring middle, keep human review"],
     "example": "a lead list cleaned by hand before any automation",
     "cost": "automation operations grow with every run",
     "mistake": "automating a broken process at higher speed"},
    {"title": "Cap the experiment and set a judgment date",
     "query": "calendar planning deadline desk",
     "steps": ["Decide the maximum you will spend to learn",
               "Put a review date on the calendar today",
               "Change one variable at a time until that date"],
     "example": "a thirty-day test with a written spending cap",
     "cost": "a capped experiment cannot quietly become rent",
     "mistake": "letting an experiment drift while it keeps billing"},
    {"title": "Count cost per finished result, including your hours",
     "query": "spreadsheet numbers analysis laptop",
     "steps": ["Add subscriptions, usage charges and renewals",
               "Add your hours for prompting, review and rework",
               "Divide by finished outputs people actually used"],
     "example": "fifty-five in cash costs over four finished pieces",
     "cost": "your time is usually the largest line on the bill",
     "mistake": "counting drafts and views as if they were results"},
    {"title": "Cancel what did not earn its place",
     "query": "person closing laptop tidy desk",
     "steps": ["Review every subscription once a month",
               "Cancel first and resubscribe only if you miss it",
               "Keep your documented process, it outlives any tool"],
     "example": "a tool absent from every finished piece gets cut",
     "cost": "small renewals accumulate into a second rent",
     "mistake": "never cancelling and forgetting what you pay for"},
]

CHECKLIST = [
    "Name the job and the finished output in one sentence each",
    "List every cost line with real prices from official pages",
    "Check the usage ceiling and the renewal price",
    "Set a spending cap and a judgment date",
    "Run the workflow by hand once before automating",
    "Divide full cost, including hours, by finished outputs",
    "Cancel or downgrade anything that did not earn its place",
]


# P0.22 (auditoria ChatGPT): prompt da folha era generico de
# "custos" p/ todas as batidas. Intencao narrativa especifica de
# cada maneira; a vetagem julga correspondencia com ISTO.
BEAT_VISUAL_INTENT = {
    "hook": ("small business owner missing a customer: phone "
             "ringing unanswered, unanswered messages piling up, "
             "customer waiting for a reply that never comes"),
    "way_1": ("lead arrives and gets a fast first reply: owner "
              "answering customer phone message right away, "
              "follow-up reminder, team closing the job"),
    "way_2": ("follow-up that actually happens: owner checking "
              "phone messages, calling customer back, reminder "
              "so no lead is forgotten"),
    "way_3": ("comparing manual replies versus a system: missed "
              "calls and waiting customers on one side, answered "
              "messages and booked jobs on the other"),
    "way_4": ("owner answering customers while working: phone in "
              "hand on the job, quick reply between tasks, "
              "customer message answered in minutes"),
    "way_5": ("reactivating quiet customers: owner messaging past "
              "customers, phone conversation, customer returning"),
    "way_6": ("measuring response time: owner reviewing answered "
              "messages and booked jobs, numbers on laptop"),
    "way_7": ("no lead left behind: tidy inbox, every customer "
              "message answered, owner closing the day calm"),
    "checklist": ("applying a checklist today: marking checklist "
                  "items, whiteboard plan, organized next steps"),
    "cta_affiliate": ("deciding the first step: owner picking up "
                      "the phone, answering the waiting customer"),
}


def beat_visual_intent(beat: str) -> str:
    return BEAT_VISUAL_INTENT.get(
        str(beat or ""),
        "practical demonstration matching the narration of this "
        "beat: real work on screen, documents, planning or results")


def manual_title(brief: Dict[str, Any]) -> str:
    """Título manual a partir do tema/dor; nunca copia a referência."""
    theme = str((brief or {}).get("theme") or "")
    if theme in ("make_money", "cost_pricing", "transparency_ethics",
                 "beginners", "general", ""):
        return ("7 Ways to Make Money With AI Without Burning "
                "Money on Tools")
    label = re.sub(r"[^A-Za-z ]+", " ", theme.replace("_", " ")).strip()
    label = " ".join(label.split()).title() or "AI Business"
    return f"7 Ways to Fix {label} Without Wasting Money on Tools"


def _words(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


# Loop de retenção (direção editorial 24/12): cada maneira termina
# abrindo a próxima — o espectador fica porque a próxima resolve o
# vazamento que esta deixou. Way 7 abre o checklist.
RETENTION_LOOPS = {
    1: "But a defined job still leaks money if your stack overlaps. "
       "Way two fixes that.",
    2: "But a small stack still burns you if the real usage price is "
       "hidden. Way three exposes it.",
    3: "But knowing the price is not enough if you automate chaos. "
       "Way four shows what to automate, with a real example.",
    4: "But automation running is not automation controlled. Way five "
       "caps the experiment before it becomes rent.",
    5: "But a capped test still needs a verdict number. Way six gives "
       "you the cost-per-result formula.",
    6: "But the formula will accuse some subscriptions. Way seven is "
       "the cancel decision, without guilt.",
    7: "But now put all seven in order: the checklist turns this manual "
       "into one sitting of work today.",
}

TODAY_ACTIONS = {
    1: "Do this today: write that one sentence before opening any "
       "pricing page.",
    2: "Do this today: list every AI subscription and mark the "
       "duplicates.",
    3: "Do this today: open the billing page and write the renewal "
       "price down.",
    4: "Do this today: time the manual process once, start to finish.",
    5: "Do this today: put the judgment date in your calendar.",
    6: "Do this today: divide last month's full cost by finished "
       "outputs.",
    7: "Do this today: cancel the one tool absent from every result.",
}


MEASUREMENTS = {
    1: "Measure it like this: if you cannot name the finished "
       "output, the frequency, and who uses it, you are not ready "
       "to price any tool yet. That one sentence protects every "
       "later decision in this manual.",
    2: "Measure it like this: count how many tools touched last "
       "week's finished work. The ones with zero touches are not a "
       "stack, they are rent. Keep the smallest set that ships.",
    3: "Measure it like this: write the entry price, the renewal "
       "price, and the usage ceiling in one line. If any of the "
       "three is missing, the real price is still unknown.",
    4: "Measure it like this: manual minutes per run, runs per "
       "month, error rate before and after. Automation earns its "
       "place only when those three numbers improve together.",
    5: "Measure it like this: cap, judgment date, and one variable "
       "changed at a time. Without those three written down, an "
       "experiment is just a subscription with hope attached.",
    6: "Measure it like this: cash costs plus your hours, divided "
       "by outputs people actually used. Drafts, views, and "
       "experiments do not count in the denominator.",
    7: "Measure it like this: a tool that appears in zero finished "
       "outputs for a full month gets cancelled first. You can "
       "always resubscribe; you cannot recover silent renewals.",
}


def _affiliate_demo(product: str, qr_available: bool = True) -> str:
    """Demonstração honesta do produto afiliado como UMA maneira.

    Problema -> antes/depois -> como funciona -> para quem vale e
    não vale -> custo comparado -> objeção -> CTA com disclosure.
    Sem promessa de renda, sem número inventado como fato.
    """
    name = product or "the linked tool"
    return (
        f"Demonstration with {name}. Before: copying data between "
        "apps by hand, weekly, errors included. After: a trigger "
        "runs the steps and you only review the finished output. "
        "How it works: connect the apps once, map the fields, keep "
        "human approval. It is worth it if the task repeats weekly "
        "and your manual hour costs more than the operations. "
        "Skip it if the task is monthly or still changing weekly. "
        "Cost compared: manual hours against a plan priced by "
        "operations; check current official pricing yourself. "
        "Objection: another subscription. Fair, so only add it if "
        "it replaces hours or another tool. Link in the "
        "description and pinned comment"
        + (", QR code on screen. " if qr_available else ". ")
        + "Disclosure: affiliate link, the channel may earn a "
        "commission at no extra cost to you. ")


def _way_narration(index: int, way: Dict[str, Any],
                   affiliate_product: Optional[str] = None,
                   qr_available: bool = True) -> str:
    steps = ". ".join(
        f"Step {n}: {step}" for n, step in enumerate(way["steps"], 1))
    demo = ""
    if index == 4 and affiliate_product is not None:
        demo = _affiliate_demo(affiliate_product, qr_available)
    elif index == 4:
        demo = ("Demonstrate it on paper first: before, every step "
                "lives in your head and changes each run; after, the "
                "steps are written, timed, and repeatable by someone "
                "else. Run it twice more exactly as written, note "
                "where you hesitate, where data is missing, and "
                "where a human decision is truly required. Those "
                "three notes are the real specification: inputs, "
                "exceptions, and approval points. Only a process "
                "that survives that test deserves automation money "
                "later, and by then you will know precisely which "
                "boring middle to automate and which judgment to "
                "keep human. ")
    return (
        f"Way number {index}: {way['title']}. {steps}. "
        f"Here is a concrete example: {way['example']}. "
        f"Now the cost side, because every way in this manual has a "
        f"price: {way['cost']}. "
        f"And the mistake to avoid here is {way['mistake']}. "
        + demo
        + f"{MEASUREMENTS[index]} {TODAY_ACTIONS[index]} "
        f"Write down what you spent in money and hours, and only "
        f"move on when this way is finished work, not a draft. "
        f"Say the result out loud in one plain sentence; if it "
        f"needs hype to sound impressive, it is not finished yet. "
        f"{RETENTION_LOOPS[index]}")


def _clean_product(product: Optional[str]) -> str:
    name = re.sub(r"[^\w .+&-]", " ", str(product or ""), flags=re.UNICODE)
    name = " ".join(name.split())[:40].strip()
    # Marca minuscula quebra o hook ("Watch make Finish..."):
    # nome todo minusculo alfabetico vira Capitalizado (Make);
    # marcas com digito/simbolo (n8n) ficam como estao.
    if name and name == name.lower() and any(c.isalpha() for c in name) \
            and not any(c.isdigit() for c in name):
        name = name[0].upper() + name[1:]
    return name or "the linked tool"


# Blueprint ChamaLead (Derik 28/12): dor -> telas ChamaLead Web
# ficticias -> resultado ilustrativo -> CTA chamalead.shop/us.
CHAMALEAD_BLUEPRINT = [
    {"chapter": "hook_pain", "demo_step": "show_stopped_leads_panel_fictional_data"},
    {"chapter": "import_list", "demo_step": "import_fictional_customer_list"},
    {"chapter": "instant_reply", "demo_step": "turn_on_instant_reply_new_leads"},
    {"chapter": "follow_up", "demo_step": "set_follow_up_unanswered_quotes"},
    {"chapter": "reactivation", "demo_step": "turn_on_reactivation_past_customers"},
    {"chapter": "review", "demo_step": "set_review_request_after_finished_job"},
    {"chapter": "conversation", "demo_step": "show_fictional_conversation_answered_seconds"},
    {"chapter": "results", "demo_step": "show_results_panel_and_opt_out"},
    {"chapter": "verdict_cta", "demo_step": "cta_chamalead_shop_us_qr"},
]
CHAMALEAD_DEMO_RECORDING_CHECKLIST = [
    "dados 100% ficticios, rotulados na tela",
    "sem e-mail, chat, banner de agente ou notificacao na tela",
    "gravar um trecho por capitulo do blueprint, na ordem",
    "zoom em conversa, painel de resultados e CTA",
]
# Aliases legados (imports antigos) apontam p/ ChamaLead.
MAKE_TUTORIAL_BLUEPRINT = CHAMALEAD_BLUEPRINT
MAKE_DEMO_RECORDING_CHECKLIST = CHAMALEAD_DEMO_RECORDING_CHECKLIST
MAKE_TUTORIAL_WAYS = [
    ("Open the stopped-leads panel first",
     "fictional customers waiting for a reply",
     "count your own stopped leads before judging",
     "starting with settings instead of the pain"),
    ("Import a fictional customer list",
     "invented names and numbers only",
     "check fields before turning anything on",
     "testing with real customer data on camera"),
    ("Turn on the instant reply",
     "a new fictional lead answered in seconds",
     "consent and opt-out stay visible",
     "sending without permission"),
    ("Set follow-up for unanswered quotes",
     "the reminder leaves on schedule",
     "timing beats pressure",
     "the same text at any hour"),
    ("Reactivate past customers with a reason",
     "a fictional customer replies back",
     "illustrative result, never a guarantee",
     "blasting everyone with no context"),
    ("Ask for the review after finished work",
     "the request follows a real job",
     "only happy, real work earns reviews",
     "buying or faking reviews"),
    ("Read the results panel weekly",
     "conversations and opt-outs in one place",
     "your numbers decide, not the panel",
     "turning it on and never looking again"),
]


def correct_subtitle_text(text, known_text=None, product=None):
    """Corrige legenda Whisper usando o roteiro conhecido.

    Causa raiz 26/12 23:30: roteiro correto ("Watch Make finish
    one..."), Whisper transcreveu "Watch make Finish 1...".
    Marca conhecida volta a capitalizada, verbo apos marca volta
    a minusculo e "1 repeated/task" volta a "one" quando o
    roteiro conhecido diz "one"."""
    out = str(text or "")
    prod = _clean_product(product) if product else ""
    if not prod and known_text:
        m = re.search(r"\bWatch\s+([A-Z][\w&.-]*)\s+finish\s+one\b",
                      str(known_text))
        prod = m.group(1) if m else ""
    # Marca: Whisper ouve Chamolid/Chamalee/chama lead (28-30/12).
    # Variantes foneticas EN/ES/FR/DE da marca falada.
    brand = (r"(?:camelat|chamalegh|chamolid|chamalid|chamalee|"
             r"chamali|chamal[ií]|shamalead|schamalead|tchamalead|"
             r"xamalead|kamalead|chamalead|chama\s+lead|"
             r"shama\s+lead|kama\s+lead)")
    # URL primeiro: camelat.shop/us nao pode virar ChamaLead.shop.
    # Forma falada: dot/punto/point/Punkt shop slash/barra us.
    out = re.sub(r"(?i)\b" + brand +
                 r"(?:\.|\s+(?:dot|punto|point|punkt)\s+)shop"
                 r"(?:/us|\.?\s*(?:slash|barra)\s*us|slashus|barraus)\b",
                 "chamalead.shop/us", out)
    out = re.sub(r"\b" + brand + r"\b(?!\.shop)",
                 "ChamaLead", out, flags=re.I)
    # "by I form" (Whisper insere o pronome): so corrige com o
    # roteiro conhecido dizendo "a form"/"by form"; "I form a
    # team" (verbo) nunca e tocado.
    if known_text and re.search(r"\ba\s+form\b", str(known_text), re.I):
        out = re.sub(r"\bI\s+form\b", "a form", out)
    elif known_text and re.search(r"\bby\s+form\b",
                                   str(known_text), re.I):
        out = re.sub(r"\bby\s+I\s+form\b", "by form", out, flags=re.I)
    verbs = ("Finish|Start|Save|Cut|Build|Automate|Run|Stop|Pay|"
             "Use|Try|Get|See|Learn|Avoid|Replace|Turn|Send|Create")
    if prod:
        low = re.escape(prod.lower())
        # So posicao de marca (watch/try/use/see): "in make money"
        # e verbo comum, nao pode virar "in Make money".
        out = re.sub(r"\b([Ww]atch|[Tt]ry|[Uu]se|[Ss]ee)\s+"
                     + low + r"\b", lambda m: m.group(1) + " " + prod, out)
        # So verbo conhecido volta a minusculo: nome proprio apos a
        # marca ("Make Google Forms") nao pode ser rebaixado.
        out = re.sub(r"\b" + re.escape(prod) + r"\s+(" + verbs + r")\b",
                     lambda m: prod + " " + m.group(1).lower(), out)
    # Whisper pode partir o hook em segmentos ("Watch make" /
    # "Finish 1 repeated..."): segmento comecando no verbo
    # capitalizado tambem corrige quando o roteiro diz o verbo
    # minusculo.
    if known_text:
        m = re.match(r"^(" + verbs + r")\b", out)
        if m and re.search(r"\b" + m.group(1).lower() + r"\s+one\b",
                           str(known_text)):
            out = m.group(1).lower() + out[m.end(1):]
    if known_text and re.search(r"\bone\s+(repeated|task)\b",
                                 str(known_text), re.I):
        out = re.sub(r"\b1\s+(repeated|task)\b", r"one \1", out)
    return out


def subtitle_hook_gate_reasons(text):
    """Gate fail-closed: hook quebrado na legenda bloqueia render."""
    reasons = []
    # "click/press Run once" e ingles correto (botao): nao barrar.
    if re.search(r"\b(?!(?:click|press|tap|hit|choose|select)\s)"
                 r"[a-z]{2,}\s+(Finish|Start|Save|Cut|Build|"
                 r"Automate|Run|Stop|Pay|Use|Try|Get|See|Learn|"
                 r"Avoid|Replace|Turn|Send|Create)\b", str(text or "")):
        reasons.append("legenda hook com verbo capitalizado no meio")
    if re.search(r"^Finish\s+(one|1)\b", str(text or "")):
        reasons.append("legenda hook partida com verbo capitalizado")
    if re.search(r"\b1\s+(repeated|task)\b", str(text or "")):
        reasons.append("legenda hook com numeral '1'")
    return reasons


def script_template_hash() -> str:
    """Hash do template+validacao atuais (fonte das funcoes).

    Mudou build/validate/WAYS -> hash muda -> cache antigo
    regenera em vez de narrar hook de template velho."""
    import inspect
    parts = [str(SCRIPT_CACHE_VERSION), MANUAL_FORMAT]
    # _way_narration/CHECKLIST sao a maior parte da narracao:
    # fora do hash, mudanca neles reaproveitava cache velho.
    for obj in (build_manual_script, validate_manual_script,
                _clean_product, _way_narration):
        try:
            parts.append(inspect.getsource(obj))
        except (OSError, TypeError):
            parts.append(getattr(obj, "__name__", "?"))
    parts.append(repr(WAYS))
    parts.append(repr(CHECKLIST))
    parts.append(repr(MAKE_TUTORIAL_BLUEPRINT))
    parts.append(repr(MAKE_TUTORIAL_WAYS))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def stamp_script_cache(script: Dict[str, Any]) -> Dict[str, Any]:
    script["cache_version"] = SCRIPT_CACHE_VERSION
    script["template_hash"] = script_template_hash()
    return script


def script_cache_current(script: Any) -> bool:
    return (isinstance(script, dict)
            and script.get("cache_version") == SCRIPT_CACHE_VERSION
            and script.get("template_hash") == script_template_hash())


def build_manual_script(*, title: str, brief: Dict[str, Any],
                        affiliate_configured: bool,
                        language_code: str = "en-US",
                        affiliate_product: Optional[str] = None,
                        next_video_topic: Optional[str] = None,
                        qr_available: bool = True
                        ) -> Dict[str, Any]:
    """Roteiro manual determinístico (~570s estimados a 3,15 p/s)."""
    scenes: List[Dict[str, Any]] = []
    # Auditoria 2026-12-16: hook de ~41s atrasava a Way 1.
    # Estrutura: 0-5s problema, 5-12s promessa, 12-20s exemplo,
    # disclosure curto; Way 1 comeca ~20-25s.
    product = _clean_product(affiliate_product) if affiliate_configured else "one workflow"
    # Hook documentario (26/12): resultado visivel + pergunta
    # aberta + promessa especifica; payoff so no final.
    hook = (
        f"Watch {product} finish one repeated task end to end. "
        "But which step actually saves money first, and which "
        "one quietly burns it? By the end: real cost, real "
        "limits, and a verdict you can apply today.")
    scenes.append({"index": 1, "section": "hook", "way_number": None,
                   "narration": hook,
                   "on_screen_text": "REAL WORKFLOW - REAL COST",
                   "on_screen_disclosure": "AI-assisted; affiliate link in description" if affiliate_configured else "AI-assisted production"})
    for i, way in enumerate(WAYS, 1):
        scenes.append({
            "index": i + 1, "section": f"way_{i}", "way_number": i,
            "narration": _way_narration(
                i, ({"title": MAKE_TUTORIAL_WAYS[i-1][0],
                     "steps": [MAKE_TUTORIAL_WAYS[i-1][0],
                               "Follow the demo step on screen",
                               "Check the output before moving on"],
                     "example": MAKE_TUTORIAL_WAYS[i-1][1],
                     "cost": MAKE_TUTORIAL_WAYS[i-1][2],
                     "mistake": MAKE_TUTORIAL_WAYS[i-1][3]}
                    if product.lower() == "make" else way),
                affiliate_product=(
                    _clean_product(affiliate_product)
                    if affiliate_configured else None),
                qr_available=qr_available),
            "on_screen_text": f"STEP {i}/7"})
    checklist_text = ". ".join(
        f"Check {n}: {item}" for n, item in enumerate(CHECKLIST, 1))
    scenes.append({
        "index": 9, "section": "checklist", "way_number": None,
        "narration": (
            "Payoff time: here is the answer the hook promised, "
            "as a checklist you can apply today, in order. "
            + checklist_text + ". "
            "Run it before you buy, renew, or copy anyone else's "
            "stack. Example numbers here are hypothetical "
            "arithmetic, not a result or a promise. Costs can be "
            "measured this week; income depends on audience, offer, "
            "timing, and work not done yet. Let the checklist, not "
            "the hype, decide the next purchase. That is how a "
            "viral topic adds real value instead of becoming "
            "another subscription you forget to cancel."),
        "on_screen_text": "CHECKLIST - APPLY TODAY"})
    next_topic = (" ".join(re.sub(
        r"https?://\S+|<[^>]*>", " ",
        str(next_video_topic or "")).split())[:80]
                  or "the real monthly cost of an AI stack, measured "
                     "line by line")
    if re.search(r"guaranteed|get rich|secret trick|make money fast",
                 next_topic, re.I):
        next_topic = ("the real monthly cost of an AI stack, "
                      "measured line by line")
    if affiliate_configured:
        product = _clean_product(affiliate_product)
        cta = (
            "Verdict: worth it only if it replaces manual hours; "
            "skip it if the task is rare. Your move today: run the checklist, pick the one way "
            "that attacks your biggest leak, and finish it this "
            "week. "
            + (f"If this workflow is your leak, {product} is the "
               if product.lower() == "make" else
               f"If way four is your leak, {product} is the ")
            + "tool demonstrated in this video for that repeated "
            "manual task, with human review kept in the loop. "
            "The link is in the description and in the pinned "
            "comment"
            + (", with a QR code on screen" if qr_available else "")
            + ". Disclosure: it is "
            + "an affiliate link, the channel may earn a commission "
            "at no extra cost to you. Compare the current price "
            "and limits yourself, and only buy if it replaces "
            "manual hours or another tool. Which of the seven ways "
            "will you run first, and what is your cost per finished "
            "result? Tell me in the comments. Next video on this "
            f"channel: {next_topic}. Subscribe so it finds you "
            "before your next renewal date does.")
    else:
        cta = (
            "Verdict: worth it only if it replaces manual hours; "
            "skip it if the task is rare. "
            "There is no product link in this description, on "
            "purpose: the recommendation is the manual, not a "
            "checkout page. Your move today: run the checklist, "
            "pick the one way that attacks your biggest leak, and "
            "finish it this week with your own numbers. Bring the "
            "receipts, the hours, and the finished output, because "
            "that comparison is the whole point of this channel, "
            "and it is what separates a manual from another "
            "opinion video. "
            "Which step "
            "will you run first, and what is your "
            "cost per finished result? Tell me in the comments. "
            f"Next video on this channel: {next_topic}. Subscribe "
            "so it finds you before your next renewal date does, "
            "and we will compare methods, not hype.")
    scenes.append({"index": 10, "section": "cta_affiliate",
                   "way_number": None, "narration": cta,
                   "on_screen_text": "WHICH WAY FIRST?"})
    return stamp_script_cache({"source": "template_bofu_tutorial", "format": MANUAL_FORMAT,
            "language": language_code, "title": title,
            "scenes": scenes,
            "tutorial_blueprint": CHAMALEAD_BLUEPRINT,
            "demo_steps_expected": [b["demo_step"] for b in
                                    CHAMALEAD_BLUEPRINT],
            "demo_recording_checklist":
                CHAMALEAD_DEMO_RECORDING_CHECKLIST,
            "disclosure": "AI-assisted production; no income promise; "
                          "costs must be verified by the viewer.",
            "editorial": {
                "value_promise": "one tool demonstrated end to end + "
                                 "same criteria + worth/skip verdict",
                "affiliate_demo_way": 4 if affiliate_configured
                else None,
                "next_video_topic": next_topic,
                "retention": {
                    "format": "documentary_help_curiosity",
                    "hook_open_loop": True,
                    "chapters": [s["section"] for s in scenes],
                    "cliffhanger_each_chapter": True,
                    "payoff_section": "checklist",
                    "verdict_section": "cta_affiliate",
                    "demo_target_ratio": 0.15, "demo_max_ratio": 0.15}}})


# ----------------------------------------------------------------------
# Content Architect ligado ao caminho real (Derik 27/12: "não mudou
# nada" — o pacote do PR #78 existia mas a prova seguia template
# 7 Ways/B-roll). As seções do pacote viram as 10 cenas do pipeline
# (hook + 7 capítulos + erros + CTA) p/ preservar demo way_4, QR e
# gates, mas narração/planos são demo/diagrama/card — zero B-roll.
# ----------------------------------------------------------------------

ARCHITECT_FORMAT = "content_architect_v1"
_GENERIC_BROLL_TERMS = (
    "calculator", "rent", "lease", "candlestick", "trading chart",
    "wireframe", "kanban", "trello", "meeting room", "paperwork",
    "sticky notes", "whiteboard meeting")
_RETENTION_LINES = {
    "en": {
        "hook_q": "But which step actually saves money first, and "
                  "which one quietly burns it?",
        "cliff": "But chapter {n} is where most people lose "
                 "money without noticing.",
        "payoff": "Payoff time: here is the answer the hook "
                  "promised, as a checklist you can apply today.",
        "next": "Next video on this channel: the real monthly "
                "cost of an AI stack, measured line by line. "
                "Which step will you run first? Tell me in the "
                "comments."},
    "es": {
        "hook_q": "¿Pero qué paso ahorra dinero primero y cuál "
                  "lo quema en silencio?",
        "cliff": "Pero el capítulo {n} es donde la mayoría "
                 "pierde dinero sin notarlo.",
        "payoff": "Momento del payoff: aquí está la respuesta "
                  "prometida, como checklist para aplicar hoy.",
        "next": "Próximo vídeo del canal: el coste real mensual "
                "de una stack de IA, línea por línea. ¿Qué paso "
                "vas a ejecutar primero? Cuéntame en comentarios."},
    "fr": {
        "hook_q": "Mais quelle étape économise d'abord, et "
                  "laquelle brûle l'argent en silence ?",
        "cliff": "Mais le chapitre {n} est celui où la plupart "
                 "perdent de l'argent sans le voir.",
        "payoff": "Moment du payoff : voici la réponse promise, "
                  "en checklist applicable aujourd'hui.",
        "next": "Prochaine vidéo de la chaîne : le coût mensuel "
                "réel d'une stack IA, ligne par ligne. Quelle "
                "étape allez-vous lancer en premier ? Dites-le "
                "en commentaire."},
    "de": {
        "hook_q": "Aber welcher Schritt spart zuerst Geld, und "
                  "welcher verbrennt es leise?",
        "cliff": "Aber Kapitel {n} ist der Schritt, bei dem die "
                 "meisten unbemerkt Geld verlieren.",
        "payoff": "Payoff-Zeit: hier ist die versprochene "
                  "Antwort als Checkliste für heute.",
        "next": "Nächstes Video auf diesem Kanal: die echten "
                "monatlichen Kosten eines KI-Stacks, Zeile für "
                "Zeile. Welchen Schritt startest du zuerst? "
                "Schreib es in die Kommentare."},
}


def _sentences(text: str) -> List[str]:
    # Dominio nao e fim de frase: chamalead.shop/us quebrava o
    # mid-roll da prova em fragmentos (~3s, prova 28/12).
    protected = str(text or "").replace(
        "chamalead.shop/us", "chamalead\u0001shop/us")
    return [s.strip().replace("chamalead\u0001shop/us",
                              "chamalead.shop/us")
            for s in re.findall(r"[^.!?]+[.!?]", protected)
            if s.strip()]


def build_architect_script(package: Dict[str, Any], *,
                           language_code: str = "en-US",
                           affiliate_configured: bool = False,
                           qr_available: bool = True
                           ) -> Dict[str, Any]:
    """Pacote content_architect -> roteiro renderizável (10 cenas).

    hook = resultado+demo+pergunta (<=12s de narração; resto do
    hook do pacote abre o capítulo do mapa), way_1 = mapa lógico
    (diagrama), way_2..way_7 = capítulos demo agrupados em ordem,
    checklist = erros/otimização, cta = veredito+blueprint.
    """
    lang = str(language_code or "en")[:2].lower()
    lines = _RETENTION_LINES.get(lang, _RETENTION_LINES["en"])
    sections = [s for s in package.get("sections") or []
                if isinstance(s, dict)]
    by_beat = {str(s.get("beat")): s for s in sections}
    demo_sections = [s for s in sections if str(s.get("beat"))
                     not in ("hook", "mapa_logico",
                             "midroll_chamalead",
                             "erros_otimizacao", "veredito_cta",
                             "end_card_qr")]
    if not by_beat.get("hook") or not demo_sections:
        raise ValueError("pacote architect sem hook/demo")
    tool = str(package.get("ferramenta_foco") or "the tool")
    # Hook curto: primeiras frases até ~30 palavras + pergunta.
    hook_sentences = _sentences(by_beat["hook"].get("narration"))
    hook_parts, hook_words = [], 0
    for sentence in hook_sentences:
        if hook_parts and hook_words + _words(sentence) > 30:
            break
        hook_parts.append(sentence)
        hook_words += _words(sentence)
    hook_rest = " ".join(hook_sentences[len(hook_parts):])
    hook_text = " ".join(hook_parts + [lines["hook_q"]])
    scenes: List[Dict[str, Any]] = [{
        "index": 1, "section": "hook", "way_number": None,
        "architect_beat": "hook", "visual_kind": "licensed",
        "narration": hook_text,
        "screen": "business owner looking at unanswered phone "
        "messages notifications waiting customer",
        "on_screen_text": "THE COST OF SILENCE",
        "on_screen_disclosure": (
            "AI-assisted; affiliate link in description"
            if affiliate_configured else "AI-assisted production")}]
    mapa = by_beat.get("mapa_logico") or {}
    scenes.append({
        "index": 2, "section": "way_1", "way_number": 1,
        "architect_beat": "mapa_logico", "visual_kind": "diagram",
        # Mapa e diagrama curto (~45s no longo, ~15s na prova);
        # resto do hook abre o primeiro capitulo demo, senao a
        # prova vira 80% diagrama parado.
        "narration": " ".join(
            _sentences(mapa.get("narration"))[:2]
            + [lines["cliff"].format(n=2)]),
        "screen": mapa.get("screen") or
        "diagram: trigger -> AI -> action",
        "on_screen_text": "LEAD > REPLY > CLOSE"})
    # Capítulos demo em 6 baldes ordenados (way_2..way_7); way_4
    # segue sendo capítulo demo narrado (contrato demo/QR).
    buckets: List[List[Dict[str, Any]]] = [[] for _ in range(6)]
    for i, section in enumerate(demo_sections):
        buckets[min(5, i * 6 // max(1, len(demo_sections)))] \
            .append(section)
    # Sem repetir narracao: capitulo faltante = metade do mais
    # longo (comparativo tem 5 criterios p/ 6 capitulos).
    while any(not b for b in buckets):
        longest = max(buckets, key=lambda b: sum(
            _words(str(x.get("narration") or "")) for x in b))
        section = longest[-1]
        sentences = _sentences(section.get("narration"))
        half = max(1, len(sentences) // 2)
        longest[-1] = {**section, "narration":
                       " ".join(sentences[:half])}
        empty = next(b for b in buckets if not b)
        empty.append({**section,
                      "beat": str(section.get("beat")) + "_b",
                      "narration": " ".join(sentences[half:])})
    for n, bucket in enumerate(buckets, start=2):
        narration = " ".join(
            str(s.get("narration") or "") for s in bucket)
        if n == 2 and hook_rest:
            narration = hook_rest + " " + narration
        if n < 7:
            narration = (narration + " " + lines["cliff"]
                         .format(n=n)).strip()
        scenes.append({
            "index": n + 1, "section": f"way_{n}",
            "way_number": n,
            "architect_beat": "+".join(
                str(s.get("beat")) for s in bucket),
            # Valor primeiro + PVC V2: capitulos alternam cena
            # real licenciada contextual e diagrama/card; tela
            # ChamaLead so mid-roll curto + QR final. Slide
            # 86% reprovou editorial (29/12).
            "visual_kind": "licensed" if n % 2 == 0 else "diagram",
            "narration": narration,
            "screen": ("small business owner answering customer "
                       "phone messages laptop desk"
                       if n % 2 == 0 else
                       "; ".join(str(s.get("screen") or "")
                                 for s in bucket)),
            "on_screen_text": f"STEP {n - 1}/6 - APPLY IT"})
        if n == 3:
            _mid = str((by_beat.get("midroll_chamalead") or {})
                       .get("narration") or "")
            if _mid:
                scenes.append({
                    "index": 0, "section": "midroll_chamalead",
                    "way_number": None,
                    "architect_beat": "midroll_chamalead",
                    "visual_kind": "demo", "narration": _mid,
                    "screen": "ChamaLead VSL screens for this "
                              "country (afiliado/vsl-chamalead), "
                              "fictional data, quick comment only",
                    "on_screen_text": "CHAMALEAD.SHOP/US"})
    erros = by_beat.get("erros_otimizacao") or {}
    scenes.append({
        "index": 9, "section": "checklist", "way_number": None,
        "architect_beat": "erros_otimizacao",
        "visual_kind": "card",
        "narration": (lines["payoff"] + " "
                      + str(erros.get("narration") or "")),
        "screen": erros.get("screen") or
        "checklist card: mistakes that burn operations",
        "on_screen_text": "MISTAKES THAT BURN TRUST"})
    cta_section = by_beat.get("veredito_cta") or {}
    cta_text = str(cta_section.get("narration") or "")
    if affiliate_configured and qr_available and \
            "qr" not in cta_text.lower():
        cta_text += (" The QR code on screen opens the same "
                     "blueprint link.")
    _end = str((by_beat.get("end_card_qr") or {})
               .get("narration") or "")
    cta_text = (cta_text + " " + lines["next"]).strip()
    if _end and qr_available:
        # Lembrete QR e a ultima fala (Peter Jordan): nada depois.
        cta_text = (cta_text + " " + _end).strip()
    scenes.append({
        "index": 10, "section": "cta_affiliate",
        "way_number": None, "architect_beat": "veredito_cta",
        "visual_kind": "card", "narration": cta_text,
        "screen": cta_section.get("screen") or
        f"{tool} finished workflow; blueprint CTA",
        "on_screen_text": "CHAMALEAD.SHOP/US"})
    for _i, _scene in enumerate(scenes, 1):
        _scene["index"] = _i
    titles = ((package.get("seo") or {}).get("titles") or [])
    # Review #79: capitulos da descricao do pacote seguiam a
    # spec (hook 0:45, total 12min), nao o roteiro renderizavel
    # (~10min, hook curto). Regrava timestamps reais por cena.
    _desc = str(package.get("description") or "")
    if _desc:
        _cursor = 0.0
        _chapter_lines = []
        for _scene in scenes:
            _chapter_lines.append(
                f"{int(_cursor // 60):02d}:{int(_cursor % 60):02d} "
                f"{_scene.get('architect_beat')}")
            _cursor += _words(str(_scene.get("narration") or "")) \
                / WORDS_PER_SECOND
        _lines, _replaced = [], False
        for _line in _desc.splitlines():
            if re.match(r"^\d{2}:\d{2} ", _line):
                if not _replaced:
                    _lines.extend(_chapter_lines)
                    _replaced = True
                continue
            _lines.append(_line)
        if _replaced:
            _desc = "\n".join(_lines)
    script = {
        "source": "content_architect", "format": ARCHITECT_FORMAT,
        "language": language_code,
        "title": titles[0] if titles else tool,
        "scenes": scenes,
        "content_architect": {
            "pilar": package.get("pilar"),
            "idioma_alvo": package.get("idioma_alvo"),
            "ferramenta_foco": tool,
            "tema_video": package.get("tema_video"),
            "moeda": package.get("moeda"),
            "seo_titles": titles,
            "thumbnail_concept": (package.get("seo") or {}).get(
                "thumbnail_concept"),
            "chapters": [s["architect_beat"] for s in scenes],
            "asset_map": package.get("asset_map"),
            "description": _desc or package.get("description"),
            "pinned_comment": package.get("pinned_comment"),
            "affiliate": package.get("affiliate"),
            "stack_status": package.get("stack_status")},
        "tutorial_blueprint": [
            {"beat": s.get("beat"), "screen": s.get("screen")}
            for s in sections],
        "demo_steps_expected": [str(s.get("beat"))
                                for s in demo_sections],
        "disclosure": "AI-assisted production; no income "
                      "promise; costs must be verified.",
        "editorial": {
            "value_promise": "teach pain/practical solution first; ChamaLead quick mid-roll + QR end",
            "affiliate_demo_way": None,
            "retention": {
                "format": "content_architect_documentary",
                "hook_open_loop": True,
                "chapters": [s["section"] for s in scenes],
                "cliffhanger_each_chapter": True,
                "payoff_section": "checklist",
                "verdict_section": "cta_affiliate",
                "demo_target_ratio": 0.15, "demo_max_ratio": 0.15}}}
    return stamp_script_cache(script)


def validate_architect_script(script: Any, *,
                              affiliate_configured: bool = False
                              ) -> List[str]:
    reasons: List[str] = []
    if not isinstance(script, dict) or \
            script.get("format") != ARCHITECT_FORMAT:
        return ["roteiro nao e content_architect_v1"]
    scenes = script.get("scenes") or []
    expected = (["hook", "way_1", "way_2", "way_3",
                 "midroll_chamalead", "way_4", "way_5", "way_6",
                 "way_7", "checklist", "cta_affiliate"])
    if [s.get("section") for s in scenes
            if isinstance(s, dict)] != expected:
        reasons.append("secoes architect divergentes")
    _demo_scenes = [s for s in scenes if isinstance(s, dict)
                    and s.get("visual_kind") == "demo"]
    if [s.get("section") for s in _demo_scenes] != ["midroll_chamalead"]:
        reasons.append("tela ChamaLead fora do mid-roll curto")
    _total_words = sum(_words(str(s.get("narration") or ""))
                       for s in scenes if isinstance(s, dict))
    _demo_words = sum(_words(str(s.get("narration") or ""))
                      for s in _demo_scenes)
    if _total_words and _demo_words / _total_words > 0.15:
        reasons.append("demo ChamaLead acima de 15% do roteiro")
    title = str(script.get("title") or "")
    if re.search(r"(?i)\b7\s+ways\b|seven ways", title):
        reasons.append("titulo 7 Ways no formato architect")
    arch = script.get("content_architect") or {}
    if arch.get("pilar") not in ("dor_mercado",
                                 "tutorial_chamalead",
                                 "sistema_completo"):
        reasons.append("pilar architect ausente/invalido")
    for scene in scenes:
        if scene.get("visual_kind") not in ("demo", "diagram",
                                            "card", "licensed"):
            reasons.append(
                f"{scene.get('section')}: visual_kind "
                f"{scene.get('visual_kind')!r} invalido")
        screen = str(scene.get("screen") or "").lower()
        if any(term in screen for term in _GENERIC_BROLL_TERMS):
            reasons.append(
                f"{scene.get('section')}: tela B-roll generica")
    hook = str((scenes[0] if scenes else {}).get("narration")
               or "")
    if "?" not in hook:
        reasons.append("hook architect sem pergunta aberta")
    if _words(hook) / WORDS_PER_SECOND > 15.0:
        reasons.append("hook architect longo demais (>15s)")
    total = sum(_words(str(s.get("narration") or ""))
                for s in scenes)
    if not 540.0 <= total / WORDS_PER_SECOND <= 700.0:
        reasons.append(
            f"roteiro architect {total} palavras fora da faixa "
            "540-700s estimados")
    text = " ".join(str(s.get("narration") or "")
                    for s in scenes).lower()
    if "chamalead.shop/us" not in text:
        reasons.append("CTA architect sem chamalead.shop/us")
    if re.search(r"make\.com|blueprint", text):
        reasons.append("Make/blueprint no roteiro ChamaLead")
    return reasons


def architect_proof_report(script: Dict[str, Any],
                           shots: Sequence[Dict[str, Any]],
                           *, require_assets: bool = False
                           ) -> Dict[str, Any]:
    """Gate da prova: formato novo visivel ou reprova.

    Prova antiga (7 Ways/demo so no fim) nunca passa: exige
    pilar, demo cedo, cena real contextual (PVC V2) e zero
    B-roll generico.
    """
    total = sum(float(s.get("duration_seconds") or 0)
                for s in shots or [])
    demo = [s for s in shots or []
            if s.get("kind") == "demo" or s.get("demo_first")
            or (s.get("selected_asset") or {}).get("source")
            == "demo_real"]
    demo_seconds = sum(float(s.get("duration_seconds") or 0)
                       for s in demo)
    licensed = [s for s in shots or []
                if s.get("kind") == "licensed"]
    generic = [s for s in shots or [] if any(
        term in str(s.get("query") or "").lower()
        for term in _GENERIC_BROLL_TERMS)]
    cursor, first_demo_start = 0.0, None
    for shot in shots or []:
        if shot in demo and first_demo_start is None:
            first_demo_start = cursor
        cursor += float(shot.get("duration_seconds") or 0)
    arch = (script or {}).get("content_architect") or {}
    errors: List[str] = []
    if (script or {}).get("format") != ARCHITECT_FORMAT:
        errors.append("prova fora do formato content_architect")
    if not arch.get("pilar"):
        errors.append("prova sem pilar content_architect")
    # PVC V2: licenciado contextual e exigido (slide 86%
    # reprovou); generico segue barrado abaixo.
    # Review #79: gate pre-materializacao contava kind=demo sem
    # asset; pos-materializacao exige demo_real de verdade e
    # barra substituicao por cena gerada/licenciada.
    substituted = [s for s in shots or []
                   if s.get("kind") == "demo"
                   and (s.get("selected_asset") or {}).get("source")
                   not in (None, "demo_real")]
    if substituted:
        errors.append(
            f"prova com {len(substituted)} plano(s) demo "
            "substituido(s) por asset nao-demo")
    if require_assets:
        missing_asset = [s for s in shots or []
                         if s.get("kind") == "demo"
                         and (s.get("selected_asset") or {})
                         .get("source") != "demo_real"]
        if missing_asset:
            errors.append(
                f"prova com {len(missing_asset)} plano(s) demo "
                "sem asset demo_real materializado (missing_demo)")
        if not any((s.get("selected_asset") or {}).get("source")
                   == "demo_real" for s in shots or []):
            # Gate nao pode passar vacuamente quando o mid-roll
            # perdeu kind=demo no caminho (prova 30/12: PVC
            # DEMO_MISSING depois do architect ok).
            errors.append(
                "prova sem nenhum asset demo_real materializado "
                "(missing_demo)")
    if generic:
        errors.append("prova com B-roll generico "
                      "(calculadora/papel/aluguel/codigo/...)")
    ratio = round(demo_seconds / total, 3) if total else 0.0
    # Valor primeiro (28/12): demo e comentario rapido no meio,
    # nunca o video inteiro; teto ~15% (folga prova truncada).
    if ratio > 0.20:
        errors.append(f"demo {ratio:.0%} acima do teto de 15%")
    if demo and first_demo_start is not None and total and \
            not 0.15 <= first_demo_start / total <= 0.85:
        errors.append("mid-roll ChamaLead fora do meio do video")
    return {"ok": not errors, "errors": errors,
            "pilar": arch.get("pilar"),
            "idioma_alvo": arch.get("idioma_alvo"),
            "ferramenta_foco": arch.get("ferramenta_foco"),
            "chapters": arch.get("chapters") or [],
            "demo_ratio": ratio,
            "demo_seconds": round(demo_seconds, 1),
            "total_seconds": round(total, 1),
            "first_demo_start_seconds": (
                round(first_demo_start, 1)
                if first_demo_start is not None else None),
            "licensed_shots": len(licensed),
            "shot_kinds": [s.get("kind") for s in shots or []]}


def validate_manual_script(script: Any, *,
                           affiliate_configured: bool,
                           guarantee_reason: Optional[Callable] = None,
                           affiliate_product: Optional[str] = None,
                           qr_available: bool = True,
                           language_code: Optional[str] = None
                           ) -> List[str]:
    """Motivos de rejeição do roteiro manual (LLM ou template)."""
    reasons: List[str] = []
    if not isinstance(script, dict):
        return ["roteiro manual não é objeto"]
    scenes = script.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != 10:
        return ["roteiro manual precisa de 10 seções "
                "(hook + 7 maneiras + checklist + CTA)"]
    sections = [str(s.get("section") or "") for s in scenes
                if isinstance(s, dict)]
    expected = (["hook"] + [f"way_{i}" for i in range(1, 8)]
                + ["checklist", "cta_affiliate"])
    if sections != expected:
        reasons.append(f"seções manuais divergentes: {sections}")
    total = 0
    full = []
    for scene in scenes:
        if not isinstance(scene, dict):
            reasons.append("seção manual inválida")
            continue
        narration = str(scene.get("narration") or "")
        total += _words(narration)
        full.append(narration)
        if scene.get("section") != "hook" and _words(narration) < 40:
            reasons.append(f"{scene.get('section')}: narração curta")
        if "http://" in narration or "https://" in narration \
                or "<" in narration:
            reasons.append(f"{scene.get('section')}: link/HTML")
        on_screen = str(scene.get("on_screen_text") or "")
        if re.search(r"(?i)\b(plano|passo a passo|exemplo|custo|"
                     r"erro a evitar|aplic[aá]vel|verifica[cç][aã]o|"
                     r"maneira|hoje|lista de)\b", on_screen):
            reasons.append(
                f"{scene.get('section')}: texto na tela fora do "
                "idioma do perfil/rótulo interno")
        if str(scene.get("section") or "").startswith("way_"):
            low = narration.lower()
            for marker in ("step", "example", "cost", "mistake"):
                if marker not in low:
                    reasons.append(
                        f"{scene.get('section')}: sem {marker} "
                        "(manual exige passo/exemplo/custo/erro)")
    hook_words = _words(str(scenes[0].get("narration") or "")) \
        if scenes and isinstance(scenes[0], dict) else 0
    if hook_words / WORDS_PER_SECOND > 12.0:
        reasons.append(
            f"hook longo demais: {hook_words} palavras; "
            "hook BoFu precisa caber em 0-12s")
    text = " ".join(full)
    # Direção editorial 24/12: valor real + retenção + persuasão
    # honesta. Marcadores editoriais são do roteiro em inglês;
    # roteiro LLM localizado não é reprovado por não conter
    # "today/next video" em inglês.
    lang = str(language_code or script.get("language")
               or "en")[:2].lower()
    if lang == "en":
        hook_text = str(scenes[0].get("narration") or "").lower() \
            if scenes and isinstance(scenes[0], dict) else ""
        if not re.search(r"finished result|watch|end to end|workflow",
                         hook_text):
            reasons.append("hook sem promessa de valor concreto "
                           "(o que o espectador leva)")
        if "?" not in hook_text:
            reasons.append("hook sem pergunta aberta (open loop)")
        # Ingles quebrado da prova 21:26: "Watch make Finish 1
        # repeated task" (marca minuscula + verbo capitalizado
        # no meio + numeral). Rejeita p/ LLM/template corrigir.
        hook_raw = str(scenes[0].get("narration") or "") \
            if scenes and isinstance(scenes[0], dict) else ""
        if re.search(r"\b[a-z]{2,}\s+(Finish|Start|Save|Cut|"
                     r"Build|Automate|Run|Stop|Pay|Use|Try|Get|"
                     r"See|Learn|Avoid|Replace|Turn|Send|Create)\b",
                     hook_raw):
            reasons.append("hook com verbo capitalizado no meio "
                           "da frase (ingles quebrado)")
        if re.search(r"\b1\s+(repeated|task)\b", hook_raw):
            reasons.append("hook com numeral '1' (usar 'one')")
        _prod = _clean_product(affiliate_product) \
            if affiliate_product else ""
        for _tok in _prod.split():
            # Marca que tambem e verbo comum ("make sure...")
            # nao e erro: so flagra minuscula em posicao de
            # marca (apos watch/try/use/... ou antes de verbo
            # capitalizado). Review PR #75.
            _low = re.escape(_tok.lower())
            if _tok[:1].isupper() and re.search(
                    r"\b(?:[Ww]atch|[Tt]ry|[Uu]se|[Ss]ee|[Oo]pen|inside|"
                    r"with|in|on)\s+" + _low + r"\b"
                    r"|\b" + _low + r"\s+[A-Z][a-z]+\b",
                    hook_raw) and not re.search(
                    r"\b" + re.escape(_tok) + r"\b[^.]*\b"
                    + _low + r"\s+(?:sure|it|money|the|a|one)\b",
                    hook_raw):
                reasons.append(
                    f"hook com marca minuscula ({_tok.lower()!r}; "
                    f"esperado {_tok!r})")
                break
        _tail = " ".join(str(s.get("narration") or "").lower()
                         for s in scenes[-2:] if isinstance(s, dict))
        if "payoff" not in _tail:
            reasons.append("sem payoff no final (promessa do hook)")
        if "verdict" not in _tail:
            reasons.append("sem veredito vale/nao vale no final")
        for scene in scenes:
            if not isinstance(scene, dict):
                continue
            section = str(scene.get("section") or "")
            low = str(scene.get("narration") or "").lower()
            if section.startswith("way_"):
                if "today" not in low:
                    reasons.append(
                        f"{section}: sem ação aplicável hoje")
                spelled = {2: "way two", 3: "way three",
                           4: "way four", 5: "way five",
                           6: "way six", 7: "way seven"}
                n = int(section.split("_")[1]) \
                    if section[-1].isdigit() else 0
                nxt = ("checklist" if section == "way_7"
                       else spelled.get(n + 1, ""))
                if nxt and nxt not in low:
                    reasons.append(f"{section}: sem loop de retenção "
                                   "para a próxima maneira")
        cta_text = str(scenes[-1].get("narration") or "").lower() \
            if scenes and isinstance(scenes[-1], dict) else ""
        if "next video" not in cta_text:
            reasons.append("final sem próximo vídeo sugerido")
        if "comment" not in cta_text or "?" not in cta_text:
            reasons.append("final sem pergunta para comentários")
        if affiliate_configured:
            # Marcadores escopados: demo na way_4, CTA no final —
            # "before/after" genérico em outra maneira não conta,
            # e produto trocado (cache velho) não passa.
            by_section = {
                str(s.get("section") or ""):
                str(s.get("narration") or "").lower()
                for s in scenes if isinstance(s, dict)}
            way4 = by_section.get("way_4", "")
            for marker, label in (
                    ("before", "antes da demonstração do produto"),
                    ("after", "depois da demonstração do produto"),
                    ("worth it", "para quem o produto vale"),
                    ("skip it", "para quem o produto não vale")):
                if marker not in way4:
                    reasons.append(f"afiliado sem {label}")
            for marker, label in (
                    ("pinned comment", "CTA no comentário fixado"),
                    ("description", "CTA com link na descrição")):
                if marker not in cta_text and marker not in way4:
                    reasons.append(f"afiliado sem {label}")
            if qr_available and "qr code" not in cta_text \
                    and "qr code" not in way4:
                reasons.append("afiliado sem CTA com QR na tela")
            if affiliate_product:
                name = _clean_product(affiliate_product).lower()
                if name not in way4 and name not in cta_text:
                    reasons.append(
                        "afiliado: produto configurado não é o "
                        "demonstrado (cache/roteiro velho?)")
    for pattern in (r"guaranteed (income|money|results|profit)",
                    r"get rich", r"passive income guaranteed",
                    r"you will (earn|make) \$",
                    r"secret trick", r"make money fast"):
        # Negação só absolve a ocorrência que ela nega — um
        # "not guaranteed income" cedo não libera hype depois.
        for m in re.finditer(pattern, text, re.I):
            before = text[max(0, m.start() - 40):m.start()]
            if not re.search(r"(?i)\b(no|not|never|without)\b"
                             r"[^.]{0,30}$", before):
                reasons.append("promessa proibida/hype no roteiro")
                break
        else:
            continue
        break
    if "checklist" not in text.lower():
        reasons.append("sem checklist final aplicável")
    if not re.search(r"(?i)\bAI\b|artificial intelligence", text):
        reasons.append("sem declaração de uso de IA")
    if affiliate_configured and not re.search(
            r"(?i)affiliate|commission", text):
        reasons.append("afiliado sem disclosure no roteiro manual")
    if not affiliate_configured and re.search(
            r"(?i)link (is )?below|link in the description", text):
        reasons.append("roteiro promete link sem produto configurado")
    if guarantee_reason is not None:
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            disclaimer = re.search(
                r"(?i)\b(no|not|never|nothing|without)\b[^.]{0,30}"
                r"\b(guarantee[ds]?|promise[ds]?)\b", sentence) and not \
                re.search(r"(?i)not only|\$|\b(earn|make|get)\b[^.]{0,30}"
                          r"(money|income|rich|\d)", sentence)
            if guarantee_reason(sentence) and not disclaimer:
                reasons.append("promessa garantida de renda/resultado")
                break
    estimated = total / WORDS_PER_SECOND
    if estimated < 540.0:
        reasons.append(
            f"roteiro manual curto: {total} palavras ≈ "
            f"{estimated:.0f}s estimados, abaixo de 540s")
    if estimated > 640.0:
        reasons.append(
            f"roteiro manual longo: {total} palavras ≈ "
            f"{estimated:.0f}s estimados, acima de 640s")
    return reasons


# ----------------------------------------------------------------------
# Shot list dinâmica
# ----------------------------------------------------------------------

# Queries específicas ao conteúdo narrado de cada batida (prova de
# 60s mostrou cena genérica de celular sem relação com a narração).
# Cada batida busca variantes próprias dentro do teto de buscas.
_BEAT_QUERIES = {
    "hook": ["worried person reviewing invoice charges office wide shot",
             "person comparing credit card statement calculator office",
             "ai software invoice billing screen laptop",
             "person comparing subscription costs calculator desk",
             "worried person reviewing bank statement charges",
             "person cancelling unused subscriptions laptop"],
    "checklist": ["checklist clipboard checking items pen",
                  "digital checklist dashboard screen demonstration",
                  "checklist review dashboard screen"],
    "cta_affiliate": ["person reviewing automation results dashboard screen",
                      "person comparing software cost report screen",
                      "person planning budget spreadsheet screen"],
}
_WAY_QUERIES = {
    1: ["person presenting weekly report results office meeting",
        "person reviewing weekly report laptop office",
        "person typing task list software laptop office"],
    2: ["single ai assistant software screen demonstration",
        "person working one laptop software dashboard",
        "organized digital files folders screen"],
    3: ["calculator subscription invoice budgeting screen",
        "credit card statement charges calculator close up",
        "person comparing software pricing plans screen"],
    4: ["automation workflow builder screen demonstration",
        "person manual paperwork process then automation",
        "automation dashboard runs results screen"],
    5: ["calendar deadline experiment planning screen",
        "person marking calendar review date pen",
        "budget cap spreadsheet planning screen"],
    6: ["spreadsheet cost per result analysis screen",
        "subscription charges dashboard cost analysis screen",
        "person reviewing budget spreadsheet laptop office"],
    7: ["person cancelling paid plan invoice screen",
        "reviewing subscriptions list cancelling screen",
        "person reviewing monthly invoice billing close up"],
}
_GENERIC_TOKENS = {"phone", "smartphone", "selfie", "city", "street",
                   "walking", "crowd", "party", "beach", "travel"}
# Prova 26/12: calculadora/reuniao/grafico em papel dominaram
# hook/way_1 com narracao de custo/ferramenta/automacao. Generico
# sem tela/dashboard/workflow e rebaixado forte; preferencia e
# dashboard/workflow/produto/demo/card de custo.
_GENERIC_BROLL_TOKENS = {"calculator", "meeting", "whiteboard",
                         "paper", "notebook", "sticky", "boardroom"}
_SCREEN_TOKENS = {"dashboard", "workflow", "automation", "software",
                  "screen", "builder", "demonstration", "app"}
_COST_TOOL_TOKENS = {"cost", "costs", "tool", "tools", "automation",
                     "software", "subscription", "subscriptions",
                     "pricing", "charges", "workflow", "dashboard"}


def generic_broll_penalty(candidate, shot) -> float:
    meta = _tokens(candidate.get("tags_text")) | _tokens(
        str(candidate.get("page_url") or "").replace("-", " "))
    generic = _GENERIC_BROLL_TOKENS & meta
    # "screen/app" generico nao salva calculadora/reuniao; so
    # dashboard/workflow/automation de verdade isenta.
    if not generic or (meta & {"dashboard", "workflow", "automation"}):
        return 0.0
    narr = _tokens(shot.get("narration_excerpt")) | _tokens(
        shot.get("query")) | _tokens(shot.get("beat"))
    if narr & _COST_TOOL_TOKENS or str(
            shot.get("beat") or "") in ("hook", "way_1"):
        return 12.0 * len(generic)
    return 0.0
_STOP = {"person", "people", "close", "up", "shot", "wide", "the",
         "with", "and", "desk", "laptop"}


def _tokens(text: Any) -> set:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


# Armadilha da prova pós-PR #32: query "subscription bills" casou
# tags de animação de botão SUBSCRIBE/green screen (relevância alta
# por palavra, visual irrelevante). Stock social/CTA é veto duro
# antes da relevância, em seleção, cache e busca.
_BLOCKED_TOKENS = {"subscribe", "subscriber", "subscribers",
                   "subscribing", "subscribed", "unsubscribe",
                   "greenscreen", "chroma", "watermark",
                   "followers", "subscribenow", "candlestick", "candlesticks",
                   # Token isolado ja denuncia visual incompativel
                   # com o manual; nao esperar vetagem visual.
                   "ecg", "electrocardiogram", "cartoon", "crowd",
                   "devtools", "cyrillic", "ide", "russian", "trading",
                   "http", "https"}
_BLOCKED_PHRASES = ("subscription button", "subscription channel",
                    "subscribe button", "like button",
                    "notification bell", "bell icon",
                    "follow button", "follow us", "social media",
                    "green screen", "click subscribe",
                    "youtube channel", "instagram icon",
                    "facebook icon", "tiktok icon",
                    "programming code", "source code", "computer code",
                    "coding screen", "matrix code",
                    "digital code", "glitch effect", "data stream",
                    "green characters", "code lines",
                    "hacker terminal", "terminal hacker",
                    "hacker code", "matrix rain",
                    "falling code", "code rain",
                    # Auditoria prova60 2026-12-19: logo de site
                    # imobiliario visivel, tela CAD 3D no disclosure,
                    # jovem lendo em biblioteca e icone animado fraco
                    # nao demonstram relatorio/dashboard/automacao.
                    "real estate website", "real estate logo",
                    "realtor logo", "property listing website",
                    "house hunting website", "cad software",
                    "cad design", "3d modeling", "3d modelling",
                    "3d model screen", "engineering cad",
                    "reading in library", "library reading",
                    "student reading book", "young man reading",
                    "animated icon", "cartoon icon",
                    "shopping cart icon", "laptop icon animation",
                    # Prova 2026-12-19 pos-#41: fumaca azul abstrata,
                    # grafico candlestick/trading e inbox borrado
                    # nao demonstram nada do manual.
                    "blue smoke", "colored smoke", "abstract smoke",
                    "smoke abstract", "smoke cloud", "cloud smoke",
                    "smoke background", "abstract cloud",
                    "trading chart", "stock trading chart",
                    "forex chart", "crypto chart", "bitcoin chart",
                    "candlestick chart", "blurred inbox",
                    "blurry inbox", "blurred email", "blurry email",
                    "blurred screen", "blurry screen",
                    "out of focus screen", "website logo",
                    "brand logo screen", "company logo laptop",
                    # Pos-#42: icone laptop/carrinho, tela CAD e
                    # codigo no laptop passaram (metadado limpo).
                    "line art", "cartoon laptop", "icon animation",
                    "flat icon", "vector illustration",
                    "animated illustration", "cartoon illustration",
                    "cad screen", "3d model", "lines of code",
                    "programming screen", "terminal screen",
                    "code editor", "software code", "coding laptop",
                    "person coding", "developer coding",
                    # Pos-#43: CAD/3D e codigo voltaram via cache
                    # de vetagem antigo; maos borradas 51-57s.
                    "3d rendering", "3d render", "architectural rendering",
                    "engineering drawing", "blueprint screen",
                    "code on screen", "programming on laptop",
                    "software development screen", "developer working code",
                    "blurred hands", "blurry hands",
                    "out of focus hands", "hands blurred",
                    "blurred hand", "blurry hand",
                    # Prova 2026-12-21: grafico de numeros sem
                    # sentido, cartoon de relatorio, coracao ECG
                    # e multidao na rua nao demonstram o manual.
                    "random numbers", "abstract graph",
                    "abstract chart", "animated graph",
                    "numbers graph", "graph numbers animation",
                    "cartoon report", "cartoon character",
                    "animated character", "2d animation",
                    "flat illustration", "medical heart",
                    "heart ecg", "ecg line", "ecg monitor",
                    "electrocardiogram", "heartbeat line",
                    "heart monitor", "heart rate monitor",
                    "crowd street", "street crowd",
                    "crowd protest", "protest crowd",
                    "busy street crowd", "people crowd street",
                    # Prova 2026-12-24 noite: codigo na tela e
                    # logo Trello/ferramenta visivel passaram.
                    "trello", "trello board", "trello logo",
                    "asana logo", "notion logo", "slack logo",
                    "jira logo", "monday logo", "clickup logo",
                    "tool logo screen", "app logo screen",
                    "asana app screen", "notion app screen",
                    "slack app screen", "jira app screen",
                    "trello app screen",
                    "software logo screen", "kanban board screen", "kanban",
                    "task board", "project board", "cards in columns",
                    "column cards", "task cards", "sticky notes",
                    "rent due", "monthly rent", "rent payment",
                    "lease agreement", "lease documents",
                    "rental agreement", "rent bill",
                    "code screen", "screen with code",
                    "laptop with code", "monitor with code",
                    "programming language code",
                    # Prova 2026-12-25: codigo no monitor final,
                    # pessoa de mascara e icones Google/app.
                    "code on monitor", "monitor code",
                    "programming on monitor", "developer monitor code",
                    "masked person", "person wearing mask",
                    "man wearing mask", "woman wearing mask",
                    "face mask person", "medical mask person",
                    "google icons", "google icon", "google logo",
                    "google apps screen", "app icons screen",
                    "app icons on screen",
                    "smartphone app icons", "phone app icons",
                    "application icons screen",
                    "desktop icons screen",
                    # Auditoria externa 25/12: codigo no laptop,
                    # devtools/IDE, tela em russo e candlestick
                    # passaram na vetagem (descricao aprovada).
                    "developer tools", "devtools screen",
                    "ide screen", "programming ide",
                    "integrated development environment",
                    "code editor screen", "coding on laptop",
                    "code on laptop", "laptop code screen",
                    "russian text", "text in russian",
                    "russian language screen", "russian screen",
                    "foreign language screen",
                    "stock chart", "trading screen",
                    "forex trading", "crypto trading",
                    "candlestick graph", "stock market chart",
                    # Prova 26/12: devtools russo e grafico
                    # candlestick voltaram aprovados.
                    "browser console", "console panel",
                    "network tab", "elements panel",
                    "inspect element", "syntax highlighting",
                    "price chart", "financial chart",
                    "market graph", "trading graph",
                    "line graph", "http request screen",
                    "https address bar", "developer console",
                    "console window", "console tab",
                    "console screen", "network panel",
                    "network requests", "syntax highlighted",
                    "non english", "foreign language",
                    "dev tools", "financial graph",
                    "stock graph", "price graph",
                    "market chart", "graph screen",
                    "chart screen")
# P0.22: glitch/matrix/terminal/hacker sozinhos tem falso positivo
# (dashboard "matrix", terminal de aeroporto, arte glitch) e falso
# negativo lexical nao se resolve com mais palavra solta: veta so
# com contexto visual inadequado junto.
_CONTEXTUAL_BLOCK = {
    "glitch": {"effect", "effects", "artifact", "artifacts",
               "distortion", "screen", "code", "digital",
               "static", "corrupted"},
    "matrix": {"code", "characters", "green", "stream", "rain",
               "digital", "falling"},
    "terminal": {"hacker", "code", "command", "screen", "dark",
                 "green", "programming"},
    "hacker": {"terminal", "code", "dark", "hoodie", "screen",
               "programming", "computer"},
    "realtor": {"logo", "website", "com", "screen", "laptop"},
    "cad": {"software", "screen", "design", "engineering", "3d"},
    "library": {"reading", "book", "student", "studying"},
    "smoke": {"blue", "abstract", "cloud", "colored", "background",
              "dark", "purple", "pink"},
    "forex": {"chart", "trading", "graph", "screen"},
    "crypto": {"chart", "trading", "graph", "candlestick"},
    "trading": {"chart", "candlestick", "forex", "screen",
                "graph"},
    "inbox": {"blurred", "blurry", "unreadable"},
    "logo": {"website", "brand", "company", "screen", "laptop",
             "visible"},
    "icon": {"animated", "cartoon", "flat", "shopping",
             "vector"},
    "illustration": {"vector", "flat", "cartoon", "animated"},
    "hands": {"blurred", "blurry", "focus"},
    "coding": {"laptop", "screen", "computer", "person",
               "developer"},
    "cartoon": {"report", "character", "animation", "laptop",
                "icon", "illustration"},
    "animation": {"cartoon", "flat", "2d", "character", "graph"},
    "heart": {"ecg", "medical", "monitor", "heartbeat", "rate"},
    "ecg": {"heart", "line", "monitor", "medical"},
    "crowd": {"street", "protest", "people", "busy"},
    "graph": {"random", "abstract", "animated", "numbers"},
    "numbers": {"random", "graph", "abstract"},
    "mask": {"person", "medical", "wearing"},
    "masked": {"person", "man", "woman", "face"},
    "google": {"icon", "icons", "logo", "apps"},
    "icons": {"app", "application", "google", "desktop"},
    "monitor": {"code", "programming"},
    "code": {"editor", "lines", "programming", "terminal",
             "laptop", "monitor", "screen"},
    "developer": {"tools", "code", "coding"},
    "russian": {"text", "screen", "language"},
    "ide": {"screen", "programming", "code", "developer"},
}


def blocked_candidate_reason(candidate: Dict[str, Any]):
    """Motivo de veto blocklist social/CTA ou None se limpo.

    Olha tags, slug da página e título/nome quando presentes.
    'subscription' sozinho (fatura) não veta; botão/canal sim."""
    meta = " ".join(str(candidate.get(k) or "") for k in
                    ("tags_text", "page_url", "title", "name",
                     "download_url", "preview_url"))
    if re.search(r"[\u0400-\u04ff]", meta):
        return "blocklist:cyrillic"
    # Scheme da URL do proprio asset nao e HTTP na tela: tira
    # so "https://" e mantem slug; http/https em tag/titulo/
    # slug continua vetando.
    meta = re.sub(r"https?://", " ", meta.lower())
    # QR code na tela e afiliado legitimo, nao codigo de programacao
    meta = re.sub(r"\bqr[ -]?code\b", "qrcode", meta.lower())
    tokens = _tokens(meta.replace("-", " "))
    hit = sorted(_BLOCKED_TOKENS & tokens)
    if hit:
        return f"blocklist:{hit[0]}"
    text = " " + " ".join(sorted(tokens)) + " "
    flat = " " + re.sub(r"[^a-z0-9]+", " ", meta.lower()) + " "
    for phrase in _BLOCKED_PHRASES:
        if f" {phrase} " in flat or f" {phrase} " in text:
            return f"blocklist:{phrase}"
    for token, context in _CONTEXTUAL_BLOCK.items():
        if token in tokens and tokens & context:
            # Dashboard/relatorio real com grafico e numeros e
            # demonstracao legitima; so veta grafico abstrato/
            # aleatorio/animado.
            if token in ("graph", "numbers") and \
                    tokens & {"dashboard", "report", "spreadsheet"} and \
                    not tokens & {"random", "abstract", "animated"}:
                continue
            return f"blocklist:{token}+contexto"
    return None


_VETTING_BLOCKED_PHRASES = (
    "realtor", "website logo", "brand logo", "company logo",
    "visible logo", "logo visible", "blue smoke", "smoke",
    "candlestick", "trading chart", "forex", "crypto chart",
    "blurred screen", "blurry screen", "blurred inbox",
    "blurry inbox", "blurred email", "blurry email",
    "blurred text", "unreadable screen", "cad software",
    "3d modeling", "3d modelling", "library reading",
    "reading in a library", "animated icon", "cartoon icon",
    "green screen", "subscribe button", "watermark",
    "cad", "3d model", "lines of code", "code editor",
    "programming code", "terminal screen", "line art",
    "cartoon", "flat icon", "vector illustration",
    "icon of a laptop", "animated icon",
    "blurred hands", "blurry hands", "out of focus hands",
    "hands are blurred", "hands blurred", "blurred hand",
    "3d rendering", "3d render", "architectural rendering",
    "engineering drawing", "blueprint screen",
    "architectural blueprint", "code on screen",
    "code on the screen", "programming code on",
    "software development screen",
    "coding on a laptop",
    "person coding", "developer coding", "computer code",
    "source code",
    "random numbers", "abstract graph", "abstract chart",
    "animated graph", "cartoon report", "cartoon character",
    "animated character", "2d animation", "flat illustration",
    "medical heart", "ecg", "electrocardiogram",
    "heartbeat line", "heart monitor", "street crowd",
    "crowd on the street", "crowd of people on the street",
    "protest crowd", "protest march", "people on the street",
    "trello", "asana logo", "notion logo", "slack logo",
    "jira logo", "tool logo", "app logo", "software logo",
    "kanban board", "kanban", "task board", "project board",
    "cards in columns", "cards arranged in columns",
    "columns of cards", "task cards", "sticky notes board",
    "sticky notes", "columns of sticky notes",
    "rent due", "monthly rent", "rent payment", "lease agreement",
    "lease documents", "lease papers",
    "rental agreement", "rent bill", "rental property papers",
    "code on a laptop", "code on the laptop",
    "screen showing code", "screen with code",
    "laptop showing code", "monitor showing code",
    "programming code on screen", "lines of programming",
    "code on monitor", "monitor with programming code",
    "person wearing a mask", "person wearing mask",
    "masked person", "wearing a face mask", "medical mask",
    "google icons", "google icon", "google logo",
    "app icons", "application icons", "desktop icons",
    "code on laptop", "laptop screen showing code",
    "laptop showing programming code", "developer tools",
    "devtools", "integrated development environment",
    "ide screen", "programming ide", "code editor screen",
    "russian text", "text in russian", "cyrillic",
    "foreign language text", "candlestick chart",
    "stock chart", "trading screen", "forex trading",
    "crypto trading", "stock market chart",
    # Prova 26/12: descricao com qualquer destes denuncia
    # visual incompativel mesmo com APPROVE do llava.
    "http", "https", "devtools", "developer tools",
    "browser console", "console panel", "network tab",
    "elements panel", "inspect element", "debugger",
    "syntax highlighting", "ide", "russian", "cyrillic",
    "foreign language", "non english text",
    "candlestick", "trading", "graph", "chart",
    "stock market", "price chart", "financial chart",
    "developer console", "console window", "console tab",
    "console screen", "network panel", "network requests",
    "syntax highlighted", "dev tools")


def vetting_description_blocked(description: Any,
                                correspondence: Any = "") -> bool:
    """Descricao da vetagem denuncia visual incompativel.

    Logo so aparece nos pixels (metadado limpo): se o llava
    descreve logo/fumaca/candlestick/tela borrada, APPROVE dele
    nao vale. Negacao explicita ("no logo visible") nao veta."""
    text = f"{description or ''} {correspondence or ''}".lower()
    if re.search(r"[\u0400-\u04ff]", text):
        return True  # texto cirilico/russo nos pixels
    text = re.sub(r"\bqr[ -]?code\b", "qrcode", text)
    # Hifen nao esconde frase: non-english/foreign-language/
    # syntax-highlighted vetam igual a forma com espaco.
    text = re.sub(r"[-_]+", " ", text)
    for phrase in _VETTING_BLOCKED_PHRASES:
        for m in re.finditer(r"\b" + re.escape(phrase) + r"\b",
                             text):
            before = text[max(0, m.start() - 24):m.start()]
            # Negacao so vale na mesma clausula: "no logo, but
            # blue smoke" continua vetando a fumaca.
            if re.search(r"\b(no|not|without|never)\b"
                         r"[^.,;]*$", before):
                continue
            return True
    return False


def candidate_relevance(candidate: Dict[str, Any],
                        shot: Dict[str, Any]) -> float:
    """Relevância metadado x batida: tags/slug vs query narrada.

    Candidato genérico (celular/rua/selfie) sem relação com a
    batida perde para candidato específico mesmo com resolução
    menor; seleção nunca é só por tamanho."""
    if blocked_candidate_reason(candidate):
        return -100.0
    query_tokens = _tokens(shot.get("query")) - _STOP
    beat_tokens = set()
    way = shot.get("way_number")
    variants = _WAY_QUERIES.get(int(way), []) if way else \
        _BEAT_QUERIES.get(str(shot.get("beat") or ""), [])
    for variant in variants:
        beat_tokens |= _tokens(variant)
    beat_tokens -= _STOP
    meta = _tokens(candidate.get("tags_text")) | _tokens(
        str(candidate.get("page_url") or "").replace("-", " "))
    score = 3.0 * len(query_tokens & meta) \
        + 1.0 * len(beat_tokens & meta)
    # Scene matching: bonus limitado quando a narracao do plano
    # cita o que o candidato mostra; nunca cria relevancia do
    # nada (query/batida precisam casar antes).
    if score > 0:
        excerpt_tokens = _tokens(
            shot.get("narration_excerpt")) - _STOP \
            - _GENERIC_TOKENS
        score += min(3.0, 0.5 * len(excerpt_tokens & meta))
    generic = _GENERIC_TOKENS & meta
    if generic and not (generic & (query_tokens | beat_tokens)):
        score -= 4.0 * len(generic)
    score -= generic_broll_penalty(candidate, shot)
    # Bonus dashboard/workflow so quando narracao e custo/ferramenta
    _narr = _tokens(shot.get("narration_excerpt")) | _tokens(
        shot.get("query")) | _tokens(shot.get("beat"))
    if (meta & {"dashboard", "workflow", "automation"}
            and (_narr & _COST_TOOL_TOKENS
                 or str(shot.get("beat") or "") in ("hook", "way_1"))):
        score += 4.0
    return score


def evidence_relevance(candidate, shot, evidence):
    """Relevancia da evidencia visual aprovada p/ plano compativel.

    Metadado fraco nao derruba candidato que o llava viu e aprovou
    com descricao/correspondencia compativel com query/intencao da
    batida. Sem compatibilidade textual, nao cria relevancia.
    """
    if not isinstance(evidence, dict):
        return None
    # Bloqueado por metadado (subscribe/codigo/logo) nunca volta
    # pela evidencia: max(meta=-100, ev) ressuscitaria o veto.
    if blocked_candidate_reason(candidate):
        return None
    if str(evidence.get("candidate_id") or "") != (
            f"{candidate.get('source')}:"
            f"{candidate.get('source_asset_id')}"):
        return None
    if str(evidence.get("beat") or "") != str(shot.get("beat") or ""):
        return None
    if not valid_vetting_evidence(evidence):
        return None
    if vetting_description_blocked(evidence.get("description"),
                                   evidence.get("correspondence")):
        return None
    if generic_broll_penalty(candidate, shot) >= 12.0:
        return None
    score = float(evidence.get("relevance_score"))
    if score < 50:
        return None
    seen = _tokens(evidence.get("description")) | _tokens(
        evidence.get("correspondence"))
    direct = (_tokens(shot.get("query")) | _tokens(
        shot.get("narration_excerpt"))) - _STOP - _GENERIC_TOKENS
    intent = _tokens(beat_visual_intent(
        str(shot.get("beat") or ""))) - _STOP - _GENERIC_TOKENS
    # Um token fraco solto ("monthly") nao cria relevancia:
    # exige 2 diretos, ou 1 direto + 2 da intencao, ou 3 da
    # intencao. Descricao compativel de verdade casa varios.
    _d, _i = len(seen & direct), len(seen & intent)
    if not (_d >= 2 or (_d >= 1 and _i >= 2) or _i >= 3):
        return None
    return MIN_RELEVANCE_SCORE + score / 100.0


def rescue_deficit(needed, preapproved, approved, fallback_by_beat):
    """Deficit de resgate: planos em fallback contam mesmo se a
    contagem de aprovados ja cobre a batida (aprovado pode nao
    servir a query do plano que faltou)."""
    def _n(v):
        try:
            return max(0, int(v)) if not isinstance(v, bool) else 0
        except (TypeError, ValueError):
            return 0
    out = {}
    for beat, need in (needed or {}).items():
        _ap = (approved or {}).get(beat)
        count_deficit = max(0, _n(need)
                            - _n((preapproved or {}).get(beat))
                            - (len(_ap) if isinstance(
                                _ap, (set, list, tuple)) else 0))
        out[beat] = max(count_deficit,
                        _n((fallback_by_beat or {}).get(beat)))
    for beat, fb in (fallback_by_beat or {}).items():
        if beat not in out and _n(fb) > 0:
            out[beat] = _n(fb)
    return out


_GRAYSCALE_PHRASES = ("grayscale", "greyscale", "black and white",
                      "black white", "monochrome", "monochromatic")


def grayscale_penalty(candidate: Dict[str, Any]) -> float:
    """Penalidade de ranking p/ cena P&B (prova 23/12 monótona).

    Só ordena: não entra no piso de relevância, então candidato
    P&B continua elegível se for a única opção relevante."""
    meta = " ".join(str(candidate.get(k) or "") for k in
                    ("tags_text", "page_url", "title")).lower()
    meta = re.sub(r"[-_/]+", " ", meta)
    # Fronteira de palavra: "black whiteboard" nao e P&B.
    return 6.0 if any(re.search(r"\b" + re.escape(ph) + r"\b", meta)
                      for ph in _GRAYSCALE_PHRASES) else 0.0


_CLOSEUP_TOKENS = {"hands", "hand", "keyboard", "typing", "fingers",
                   "closeup"}
_PERSON_TOKENS = {"person", "man", "woman", "dashboard", "result",
                  "results", "presenting", "meeting"}


def _candidate_meta_tokens(candidate: Dict[str, Any]) -> set:
    return _tokens(candidate.get("tags_text")) | _tokens(
        str(candidate.get("page_url") or "").replace("-", " ")) | \
        _tokens(candidate.get("title"))


def hands_card_family(candidate: Dict[str, Any]) -> bool:
    """Familia visual maos/cartao/teclado (anti-repeticao).

    Pessoa/dashboard digitando ou comparando fatura de cartao
    e o visual desejado, nao close-up: familia e mao/close-up,
    cartao segurado, ou teclado sem pessoa/dashboard."""
    meta = _candidate_meta_tokens(candidate)
    if meta & {"hands", "hand", "fingers", "closeup"}:
        return True
    if "card" in meta and "holding" in meta:
        return True
    return bool(meta & {"keyboard", "typing"}) and not (
        meta & _PERSON_TOKENS)


def closeup_penalty(candidate: Dict[str, Any]) -> float:
    """Penaliza close-up maos/teclado/cartao repetido (prova 24/12).

    So ranking: continua elegivel se unica opcao relevante.
    Pessoa/dashboard sem familia maos/cartao bonifica."""
    meta = _candidate_meta_tokens(candidate)
    if not hands_card_family(candidate):
        return -2.0 if meta & _PERSON_TOKENS else 0.0
    penalty = 8.0
    if "card" in meta and meta & {"hand", "hands", "holding",
                                  "closeup"}:
        penalty += 6.0
    return penalty


def candidate_rank_score(candidate: Dict[str, Any],
                         shot: Dict[str, Any]) -> float:
    return candidate_relevance(candidate, shot) - \
        grayscale_penalty(candidate) - closeup_penalty(candidate)


def hook_overlay_allowed(shot: Dict[str, Any]) -> bool:
    """Texto queimado só nos planos de abertura do hook (0-7s)."""
    if str(shot.get("beat") or "") != "hook":
        return False
    if shot.get("kind") == "demo":
        # Demo real em movimento no hook: overlay viraria still.
        return False
    if not shot.get("on_screen_text"):
        return False
    try:
        start = float(shot.get("start_seconds"))
    except (TypeError, ValueError):
        return int(shot.get("index") or 99) <= HOOK_OPENING_SHOTS
    return start < HOOK_OPENING_SECONDS


# P0.20 (auditoria 2026-12-16): repeticao visual de pessoas
# escrevendo em caderno entre 25-63s. Tema visual com teto por
# categoria; demonstracao de tela/ferramenta tem prioridade nas
# queries e o teto forca variedade quando ha alternativa relevante.
_THEME_TOKENS = (
    ("notebook_writing", {"notebook", "writing", "pen", "diary",
                          "journal", "handwriting"}),
    ("invoice_cost", {"invoice", "bill", "billing", "receipt",
                      "receipts", "calculator", "statement",
                      "subscription", "pricing", "charges"}),
    ("screen_demo", {"dashboard", "automation", "workflow",
                     "builder", "demonstration", "software"}),
    ("hands_closeup", {"hands", "hand", "keyboard", "typing",
                       "fingers", "closeup"}),
    ("spreadsheet_data", {"spreadsheet", "chart", "numbers",
                          "analysis", "report", "data"}),
    ("money_cash", {"money", "cash", "dollar", "banknotes",
                    "wallet"}),
    ("card_payment", {"card", "payment", "paying", "checkout"}),
    ("planning_board", {"whiteboard", "checklist", "calendar",
                        "sticky", "deadline", "planning"}),
)
THEME_CAPS = {"hands_closeup": 3, "notebook_writing": 3, "money_cash": 4,
              "card_payment": 3,
              "invoice_cost": 3, "spreadsheet_data": 4,
              "screen_demo": 12, "planning_board": 3,
              "workspace_generic": 4}


def visual_theme(candidate: Dict[str, Any]) -> str:
    """Categoria visual dominante do candidato (tags/slug)."""
    meta = _tokens(candidate.get("tags_text")) | _tokens(
        str(candidate.get("page_url") or "").replace("-", " "))
    for theme, tokens in _THEME_TOKENS:
        if meta & tokens:
            return theme
    return "workspace_generic"


def audit_manual_script(script: Dict[str, Any], *, title: str,
                        affiliate_configured: bool,
                        guarantee_reason: Optional[Callable] = None,
                        script_info: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
    """Auditoria automatica do roteiro completo (P0.20).

    Confere as 7 maneiras (passos/exemplo/custo/erro), promessa,
    coerencia com o titulo e registra a origem real: template
    nunca e apresentado como roteiro integral do LLM."""
    info = script_info or {}
    _architect = script.get("format") == ARCHITECT_FORMAT
    reasons = (validate_architect_script(
        script, affiliate_configured=affiliate_configured)
        if _architect else validate_manual_script(
            script, affiliate_configured=affiliate_configured,
            guarantee_reason=guarantee_reason))
    ways = []
    for scene in script.get("scenes") or []:
        section = str(scene.get("section") or "")
        if not section.startswith("way_"):
            continue
        low = "".join(c for c in unicodedata.normalize(
            "NFKD", str(scene.get("narration") or "").lower())
            if not unicodedata.combining(c))
        def _has(*words):
            return any(w in low for w in words)
        ways.append({
            "section": section,
            "way_number": scene.get("way_number"),
            "has_steps": _has("step", "passo", "schritt", "paso",
                              "etape"),
            "has_example": _has("example", "exemplo", "beispiel",
                                "ejemplo", "exemple"),
            "has_cost": _has("cost", "custo", "kosten", "costo",
                             "cout", "preco", "precio", "preis",
                             "prix"),
            "has_mistake": _has("mistake", "erro", "fehler",
                                "error", "erreur"),
            "words": _words(str(scene.get("narration") or ""))})
    words = sum(_words(str(sc.get("narration") or ""))
                for sc in script.get("scenes") or [])
    title_low = (title or "").lower()
    source = str(info.get("source") or script.get("source") or "")
    return {
        "ok": (not reasons if _architect else
               not reasons and len(ways) == 7 and {
                   w["way_number"] for w in ways} == set(range(1, 8))
               and all(w["has_steps"] and w["has_example"]
                       and w["has_cost"] and w["has_mistake"]
                       for w in ways)),
        "format": script.get("format"),
        "content_architect": script.get("content_architect"),
        "reasons": reasons,
        "ways": ways,
        "words": words,
        "estimated_seconds": round(words / WORDS_PER_SECOND, 1),
        "title_coherence": {
            "seven_ways": "7" in title_low or "seven" in title_low,
            "ai": "ai" in title_low.split()
            or "artificial intelligence" in title_low,
            "money_or_cost": any(w in title_low for w in (
                "money", "cost", "wasting", "burning", "paying"))},
        "origin": {
            "source": source,
            "is_template": source.startswith("template"),
            "presented_as_llm": source == "llm_local",
            "llm_calls_used": info.get("llm_calls_used"),
            "llm_errors": info.get("llm_errors") or [],
            "cached": bool(info.get("cached"))},
        "validation": "automatic",
        "human_validation_required": True}


def affiliate_qr_label(language_code: str = "en-US") -> Dict[str, str]:
    """Rotulo curto acima do QR + disclosure afiliado claro.

    So aparece junto do QR na janela CTA; sem QR gerado o
    chamador nao injeta rotulo nenhum."""
    lang = str(language_code or "en")[:2].lower()
    table = {
        "en": ("Try ChamaLead free for 30 days", "chamalead.shop/us"),
        "es": ("Prueba ChamaLead gratis 30 días", "chamalead.shop/us"),
        "fr": ("Essayez ChamaLead gratuit 30 jours", "chamalead.shop/us"),
        "de": ("ChamaLead 30 Tage kostenlos testen", "chamalead.shop/us"),
        "pt": ("ChamaLead — use por 30 dias grátis", "chamalead.shop/us"),
    }
    label, disclosure = table.get(lang, table["en"])
    return {"label": label, "disclosure": disclosure}


def motion_graphic_text(shot: Dict[str, Any],
                        language_code: str = "en-US") -> str:
    """Texto do motion graphic de numeros/comparacao.

    So numeros citados na narracao; sem numero, formula de custo
    por resultado localizada. Nunca inventa valor."""
    excerpt = str(shot.get("narration_excerpt") or "")
    nums = re.findall(r"\$?\d+(?:[.,]\d+)?%?", excerpt)
    # Review #62: dois numeros soltos ("7 ways in 30 days") nao
    # sao comparacao; "vs" so com contexto explicito de
    # divisao/comparacao na narracao.
    if len(nums) >= 2 and re.search(
            r"\b(divide|divided|per|versus|vs|compare|compared|"
            r"over|ratio|each)\b|/", excerpt, re.I):
        return "  vs  ".join(nums[:3])
    if nums and re.search(
            r"\b(cost|price|total|monthly|dollars?|percent)\b|"
            r"[$%]", excerpt, re.I):
        return nums[0]
    lang = str(language_code or "en")[:2].lower()
    return {"en": "COST / RESULT", "es": "COSTO / RESULTADO",
            "fr": "COUT / RESULTAT", "de": "KOSTEN / ERGEBNIS",
            "pt": "CUSTO / RESULTADO"}.get(lang, "COST / RESULT")


def graphic_subtitle(shot: Dict[str, Any],
                     language_code: str = "en-US") -> str:
    """Subtítulo do card gráfico no idioma do perfil, sem rótulo
    interno (prova vazou 'plano 7 - passo a passo...' em PT)."""
    beat = str(shot.get("beat") or "")
    lang = str(language_code or "en")[:2].lower()
    texts = {
        "en": {"checklist": "APPLY IT TODAY",
               "hook": "THE PRACTICAL MANUAL",
               "cta_affiliate": "WHICH WAY FIRST?",
               "way": "STEP BY STEP \u00b7 EXAMPLE \u00b7 COST "
                      "\u00b7 MISTAKE TO AVOID"},
        "pt": {"checklist": "APLIQUE HOJE",
               "hook": "O MANUAL PR\u00c1TICO",
               "cta_affiliate": "QUAL MANEIRA PRIMEIRO?",
               "way": "PASSO A PASSO \u00b7 EXEMPLO \u00b7 CUSTO "
                      "\u00b7 ERRO A EVITAR"},
        "es": {"checklist": "APL\u00cdCALO HOY",
               "hook": "EL MANUAL PR\u00c1CTICO",
               "cta_affiliate": "\u00bfQU\u00c9 MANERA PRIMERO?",
               "way": "PASO A PASO \u00b7 EJEMPLO \u00b7 COSTO "
                      "\u00b7 ERROR A EVITAR"},
        "de": {"checklist": "HEUTE ANWENDEN",
               "hook": "DAS PRAKTISCHE HANDBUCH",
               "cta_affiliate": "WELCHER WEG ZUERST?",
               "way": "SCHRITT F\u00dcR SCHRITT \u00b7 BEISPIEL "
                      "\u00b7 KOSTEN \u00b7 FEHLER VERMEIDEN"},
        "fr": {"checklist": "APPLIQUEZ AUJOURD'HUI",
               "hook": "LE MANUEL PRATIQUE",
               "cta_affiliate": "QUELLE MANI\u00c8RE D'ABORD ?",
               "way": "\u00c9TAPE PAR \u00c9TAPE \u00b7 EXEMPLE "
                      "\u00b7 CO\u00dbT \u00b7 ERREUR \u00c0 \u00c9VITER"},
    }
    table = texts.get(lang, texts["en"])
    return table.get(beat, table["way"])



GRAPHIC_LAYOUTS = ("flow_diagram", "big_number", "checklist",
                   "before_after", "timeline", "checklist")


def _graphic_layout(section: str, shot_index: int = 0) -> str:
    """Layout visual por capitulo: nunca o mesmo card escuro
    repetido (prova 28/12 22:21 chata/repetitiva)."""
    if section == "cta_affiliate":
        return "end_card"
    if section == "checklist":
        return "checklist"
    if section == "hook":
        return "big_number" if shot_index % 2 else "flow_diagram"
    if section == "way_1":
        return "flow_diagram"
    m = re.match(r"way_(\d+)", section or "")
    base = int(m.group(1)) if m else 0
    return GRAPHIC_LAYOUTS[(base + shot_index) % len(GRAPHIC_LAYOUTS)]


def build_shot_list(script: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Planos de 5-8s a partir da narração, batida por seção.

    Cada seção é uma batida semântica (busca em lote); dentro dela,
    planos de ~6,5s com query variada e texto na tela da maneira.
    A cada ~35s entra um gráfico local (número/checklist), custo
    zero e natureza visual diferente do B-roll.
    """
    if script.get("format") == ARCHITECT_FORMAT:
        # Architect: tela da ferramenta e o video. Planos demo
        # (gravacao real, fail-closed), diagrama do mapa e card
        # de erros — nenhum plano licenciado/B-roll generico.
        shots = []
        cursor = 0.0
        segment = 0
        for scene in script.get("scenes") or []:
            section = str(scene.get("section") or "")
            visual = str(scene.get("visual_kind") or "demo")
            words = _words(str(scene.get("narration") or ""))
            section_seconds = max(3.0, words / WORDS_PER_SECOND)
            # Review #79: round() deixava mapa grafico de 9,5s
            # parado na prova; teto de corte 8s por plano.
            # Ritmo prova 28/12: nenhum plano >5s (tela parada
            # 46s era chata); hook cortes de 3-5s.
            count = max(1, int(math.ceil(section_seconds / 5.0)))
            if section == "hook":
                count = max(3, int(math.ceil(
                    section_seconds / 4.0)))
            duration = section_seconds / count
            sentences = _sentences(scene.get("narration"))
            for n in range(count):
                # Diagrama ensina, cena real mostra: alterna
                # dentro do capitulo (grafico 57% -> ~30%).
                kind = ("graphic" if visual == "card"
                        or (visual == "diagram" and n % 2 == 0)
                        else "licensed" if visual in (
                            "licensed", "diagram")
                        else "demo")
                shot = {
                    "index": len(shots) + 1,
                    "beat": section, "section": section,
                    "way_number": scene.get("way_number"),
                    "architect_beat": scene.get("architect_beat"),
                    "visual_kind": visual,
                    "start_seconds": round(cursor, 2),
                    "duration_seconds": round(duration, 2),
                    "narration_excerpt": (
                        sentences[min(n, len(sentences) - 1)]
                        if sentences else "")[:200],
                    "query": (str(scene.get("screen") or "")
                              if kind != "licensed" or
                              visual == "licensed" else
                              "small business owner answering "
                              "customer phone messages laptop"),
                    "on_screen_text": scene.get("on_screen_text"),
                    "on_screen_disclosure": (
                        scene.get("on_screen_disclosure")
                        if section == "hook" and n == 0 else None),
                    # Texto nunca sob zoom (prova 28/12 22:21:
                    # card estourava laterais): grafico estatico,
                    # demo fit inteiro sem zoom/crop lateral.
                    "motion": ("demo_fit" if kind == "demo"
                               else "ken_burns_zoom_in"
                               if kind == "licensed"
                               else "static_text"),
                    "camera_motion": ("demo_fit" if kind == "demo"
                                      else "ken_burns_zoom_in"
                                      if kind == "licensed"
                                      else "static_text"),
                    "kind": kind,
                    "graphic_style": (
                        _graphic_layout(section, n)
                        if kind == "graphic" else None),
                    "overlay_seconds": 2.5
                    if kind == "graphic" else None,
                    "preferred_type": "video",
                    "demo_first": kind == "demo",
                    "visual_role": visual,
                }
                if kind == "demo":
                    shot["demo_segment_index"] = segment
                    shot["demo_zoom"] = {
                        "from": 1.0, "to": 1.0,
                        "highlight": ("center", "left_third",
                                      "right_third")[segment % 3]}
                    segment += 1
                shots.append(shot)
                cursor += duration
        # Offsets cumulativos na timeline (segmentos distintos da
        # mesma gravacao; nunca o mesmo trecho repetido).
        # Segmentos espalhados pelo VSL inteiro (stride 11s):
        # offsets cumulativos so pegavam o inicio parado do VSL
        # (mesma tela 46s, prova 28/12). Ordem crescente, sem
        # repetir trecho; stream_loop cobre alem da duracao.
        seg = 0
        for shot in shots:
            if shot.get("kind") == "demo":
                shot["demo_segment_offset_seconds"] = round(
                    seg * 11.0, 3)
                shot["demo_segment_stride_seconds"] = 11.0
                seg += 1
        return shots
    shots: List[Dict[str, Any]] = []
    cursor = 0.0
    since_graphic = 0.0
    for scene in script.get("scenes") or []:
        section = str(scene.get("section") or "development")
        way_number = scene.get("way_number")
        words = _words(str(scene.get("narration") or ""))
        section_seconds = words / WORDS_PER_SECOND
        count = max(1, int(round(section_seconds
                                 / SHOT_TARGET_SECONDS)))
        duration = section_seconds / count
        if section.startswith("way_") and way_number:
            variants = _WAY_QUERIES[int(way_number)]
        else:
            variants = _BEAT_QUERIES.get(
                section, ["person working laptop modern office"])
        sentences = re.split(r"(?<=[.!?])\s+",
                             str(scene.get("narration") or ""))
        # Hook chamativo (Derik 2026-12-19): abertura 0-7s em 3
        # planos curtos problema/promessa/custo, nunca um rosto
        # estatico por 7s. Resto da secao em cortes 5-8s.
        durations = [duration] * count
        hook_texts = [None] * count
        if section == "hook" and section_seconds > 3.0:
            opening_total = min(HOOK_OPENING_SECONDS,
                                  section_seconds)
            third = opening_total / 3.0
            opening = [third, third, opening_total - 2 * third]
            rest = section_seconds - opening_total
            rest_count = (max(1, int(round(
                rest / SHOT_TARGET_SECONDS))) if rest > 0.5 else 0)
            durations = opening + ([rest / rest_count] * rest_count
                                   if rest_count else [])
            count = len(durations)
            hook_texts = (["LOST LEADS = LOST SALES", "LEADS IGNORED?",
                           "REAL COST. REAL STEPS."]
                          + [None] * rest_count)
        for n in range(count):
            excerpt = sentences[min(n, len(sentences) - 1)] \
                if sentences else ""
            # Card WAY no INICIO de cada maneira (prova
            # 2026-12-21: card so aos 44s, narracao da Way 1
            # comecava aos 21s). Grafico periodico segue dentro
            # de secoes longas.
            graphic = (n == 0 and section.startswith("way_")) \
                or since_graphic >= GRAPHIC_EVERY_SECONDS
            _excerpt_now = sentences[min(n, len(sentences) - 1)] \
                if sentences else ""
            _numeric = bool(re.search(
                r"\d|\$|%|\b(cost|price|divide|per|compare|"
                r"versus|vs|total|monthly)\b",
                _excerpt_now, re.I))
            shot = {
                "index": len(shots) + 1,
                "beat": section,
                "section": section,
                "way_number": way_number,
                "start_seconds": round(cursor, 2),
                "duration_seconds": round(durations[n], 2),
                "narration_excerpt": excerpt[:200],
                "query": variants[n % len(variants)],
                # Banner do hook so nos 3 planos de abertura
                # (0-7s): resto do hook/Way sem texto queimado
                # (prova 23/12: "7 WAYS - THE MANUAL" cobria
                # cenas dos ~8s aos ~29s).
                "on_screen_text": (hook_texts[n]
                                   if section == "hook"
                                   else scene.get(
                                       "on_screen_text")),
                "on_screen_disclosure": (
                    scene.get("on_screen_disclosure")
                    if section == "hook" and n < 3 else None),
                "motion": ("zoom_in" if section == "hook" and n < 3
                           else "cut"),
                "kind": "graphic" if graphic else "licensed",
                "graphic_style": (
                    "motion_numbers" if graphic and _numeric
                    else "overlay_lower_third" if graphic
                    else None),
                "overlay_seconds": 2.5 if graphic else None,
                "preferred_type": "video",
            }
            shots.append(shot)
            cursor += durations[n]
            since_graphic = 0.0 if graphic else \
                since_graphic + durations[n]
    return shots


def rhythm_gate(shots: Sequence[Dict[str, Any]], *,
                total_seconds: Optional[float] = None
                ) -> Dict[str, Any]:
    """Gate de ritmo: plano longo/repetido/foto demais reprova."""
    reasons: List[str] = []
    if not shots:
        return {"ok": False, "reasons": ["sem planos"],
                "shots": 0}
    durations = [float(s.get("duration_seconds") or 0) for s in shots]
    total = total_seconds or sum(durations)
    longest = max(durations)
    if longest > RHYTHM_MAX_SHOT_SECONDS:
        reasons.append(
            f"plano de {longest:.1f}s acima do teto de ritmo "
            f"{RHYTHM_MAX_SHOT_SECONDS:.0f}s (corte a cada 5-8s)")
    seen_sha: Dict[str, int] = {}
    seen_id: Dict[str, int] = {}
    photos = 0
    videos = 0
    video_scenes = 0
    static_scenes = 0
    hook_motion_stills = 0
    pending_static_fallbacks = 0
    licensed = 0

    def _is_hook_motion(shot, asset):
        # Tipo REAL de render: still do hook com texto queimado
        # vira zoompan/Ken Burns no desktop_node (imagem sempre
        # recebe zoompan), qualquer que seja o nome do motion
        # (mix sobrescrevia p/ dolly/ken_burns_* e a isencao
        # quebrava: prova 2026-12-22 fotos 6/10, sequencia 5,
        # hook_motion_stills 0 com 5 overlays no hook).
        _motion = str(shot.get("motion")
                      or shot.get("camera_motion") or "")
        return (shot.get("beat") == "hook" and
                bool(shot.get("hook_overlay_burned")) and
                asset.get("asset_type") == "image" and
                _motion.startswith(("ken_burns", "dolly",
                                    "zoom", "pan",
                                    "smooth_pan")))

    # Veo pendente com fallback estatico nao reprova a prova
    # curta, mas so os designados generated_video dentro do
    # teto de quota (2 na prova): pending generico/imagem
    # gerada nao isenta foto nem sequencia (review PR #53).
    _pending_cap = min(8, max(2, -(-len(shots) // 15)))
    _pending_exempt = set()
    if total < 180:
        for _s in shots:
            if len(_pending_exempt) >= _pending_cap:
                break
            if (_s.get("mix_role") == "generated_video" and
                    _s.get("scene_request_status") ==
                    "pending_pipa" and
                    (_s.get("selected_asset") or {}).get(
                        "asset_type") == "image"):
                _pending_exempt.add(id(_s))

    def _is_pending_fallback(shot, asset):
        return id(shot) in _pending_exempt
    for shot in shots:
        asset = shot.get("selected_asset") or {}
        sha = shot.get("downloaded_sha256") or asset.get("sha256")
        _demo_seg = (asset.get("source") == "demo_real"
                     and shot.get("demo_segment_offset_seconds")
                     is not None)
        if sha and not _demo_seg:
            if sha in seen_sha:
                reasons.append(
                    f"asset repetido (SHA256) nos planos "
                    f"{seen_sha[sha]} e {shot.get('index')}")
            seen_sha[str(sha)] = int(shot.get("index") or 0)
        source_id = asset.get("source_asset_id")
        if source_id and not _demo_seg:
            key = f"{asset.get('source')}:{source_id}"
            if key in seen_id:
                reasons.append(
                    f"asset repetido ({key}) nos planos "
                    f"{seen_id[key]} e {shot.get('index')}")
            seen_id[key] = int(shot.get("index") or 0)
        if shot.get("kind") == "licensed":
            licensed += 1
            if asset.get("asset_type") == "video":
                videos += 1
                video_scenes += 1
            elif asset.get("asset_type") == "image":
                if _is_hook_motion(shot, asset):
                    hook_motion_stills += 1
                elif _is_pending_fallback(shot, asset):
                    pending_static_fallbacks += 1
                else:
                    static_scenes += 1
                    photos += 1
    if licensed and photos / licensed > PHOTO_MAX_RATIO:
        reasons.append(
            f"fotos paradas {photos}/{licensed} acima do teto de "
            f"{int(PHOTO_MAX_RATIO * 100)}% dos planos licenciados")
    # Variedade anti-monotonia (Derik 2026-12-22): mesclar
    # generated_video/generated_image/licensed_video/
    # licensed_image/graphic; sem tipo unico dominando, sem
    # estatica em sequencia, Veo gerado com teto de quota.
    mix_counts = {}
    actual_mix_counts = {}
    visual_types = {}
    camera_motions = {}
    theme_counts = {}
    static_run = max_static_run = 0
    for shot in shots:
        asset = shot.get("selected_asset") or {}
        role = shot.get("mix_role")
        if not role:
            if shot.get("kind") == "graphic":
                role = "graphic"
            elif shot.get("provenance") == "pipa_gemini_web_scene" or \
                    asset.get("source") == "pipa_gemini_web_scene":
                role = ("generated_video"
                        if asset.get("asset_type") == "video"
                        else "generated_image")
            else:
                role = "licensed"
        mix_counts[role] = mix_counts.get(role, 0) + 1
        # Tipo REAL: designado pendente com fallback licenciado
        # nao conta como gerado no relatorio/gate.
        _is_pipa = (shot.get("provenance") ==
                    "pipa_gemini_web_scene" or
                    asset.get("source") ==
                    "pipa_gemini_web_scene")
        if shot.get("kind") == "demo" or \
                asset.get("source") == "demo_real":
            vtype = "demo_video"
        elif shot.get("visual_kind") in ("diagram", "card"):
            vtype = str(shot["visual_kind"])
        elif role == "graphic":
            vtype = "graphic"
        elif _is_hook_motion(shot, asset):
            vtype = "hook_motion_still"
        elif _is_pipa and asset.get("asset_type") == "video":
            vtype = "generated_video"
        elif _is_pipa and asset.get("asset_type") == "image":
            vtype = "generated_image"
        elif asset.get("asset_type") == "video":
            vtype = "licensed_video"
        else:
            vtype = "licensed_image"
        actual_mix_counts[vtype] = \
            actual_mix_counts.get(vtype, 0) + 1
        visual_types[vtype] = visual_types.get(vtype, 0) + 1
        motion = str(shot.get("camera_motion")
                     or shot.get("motion") or "cut")
        camera_motions[motion] = camera_motions.get(motion, 0) + 1
        theme = shot.get("visual_theme")
        if theme:
            theme_counts[str(theme)] = \
                theme_counts.get(str(theme), 0) + 1
        if asset.get("asset_type") == "image" and \
                shot.get("kind") == "licensed" and \
                not _is_hook_motion(shot, asset) and \
                not _is_pending_fallback(shot, asset):
            static_run += 1
            max_static_run = max(max_static_run, static_run)
        else:
            static_run = 0
    _pending_designated = any(
        s.get("scene_request_status") == "pending_pipa"
        for s in shots)
    _architect_visual = bool(visual_types) and set(
        visual_types) <= {"demo_video", "diagram", "card",
                          "graphic"} and \
        "demo_video" in visual_types
    if total >= 30 and len(visual_types) < 3 and \
            not _pending_designated and not _architect_visual:
        reasons.append(
            f"monotono: so {len(visual_types)} tipo(s) visual(is) "
            f"{sorted(visual_types)} (minimo 3: video gerado/"
            "licenciado, imagem, grafico)")
    if max_static_run > 2:
        reasons.append(
            f"{max_static_run} imagens estaticas em sequencia "
            "(maximo 2; intercalar video/grafico)")
    veo_cap = min(8, max(2, -(-len(shots) // 15)))
    if mix_counts.get("generated_video", 0) > veo_cap:
        reasons.append(
            f"generated_video {mix_counts['generated_video']} "
            f"acima do teto de quota Veo {veo_cap} "
            "(1-2 destaque por bloco de 11 planos)")
    hook_opening = [x for x in shots
                    if str(x.get("beat") or "") == "hook"
                    and float(x.get("start_seconds") or 0)
                    < HOOK_OPENING_SECONDS]
    if total >= 30 and hook_opening and \
            len(hook_opening) < HOOK_OPENING_SHOTS:
        reasons.append(
            f"hook estatico: {len(hook_opening)} plano(s) nos "
            f"primeiros {HOOK_OPENING_SECONDS:.0f}s "
            f"(minimo {HOOK_OPENING_SHOTS} cortes curtos)")
    expected_min = int(total / (SHOT_MAX_SECONDS + 0.5))
    if len(shots) < expected_min:
        reasons.append(
            f"só {len(shots)} planos p/ {total:.0f}s "
            f"(mínimo {expected_min} p/ corte a cada 5-8s)")
    return {"ok": not reasons, "reasons": reasons,
            "shots": len(shots), "total_seconds": round(total, 1),
            "longest_shot_seconds": round(longest, 2),
            "photos": photos, "videos": videos,
            "video_scenes": video_scenes,
            "static_scenes": static_scenes,
            "hook_motion_stills": hook_motion_stills,
            "pending_static_fallbacks": pending_static_fallbacks,
            "licensed": licensed,
            "mix_counts": mix_counts,
            "actual_mix_counts": actual_mix_counts,
            "visual_types": visual_types,
            "camera_motions": camera_motions,
            "theme_counts": theme_counts,
            "max_static_run": max_static_run,
            "graphics": sum(1 for s in shots
                            if s.get("kind") == "graphic")}


def select_shot_candidates(
        shots: Sequence[Dict[str, Any]],
        candidates_by_beat: Dict[str, List[Dict[str, Any]]],
        *, vetted_ids: Optional[set] = None,
        excluded_ids: Optional[Any] = None,
        photo_cap_override: Optional[int] = None,
        preapproved_shots: Optional[Dict[int, Dict[str, Any]]] = None,
        vetting_evidence: Optional[Sequence[Dict[str, Any]]] = None
        ) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Escolhe asset único por plano: vídeo primeiro, foto com teto.

    ``vetted_ids`` (folha de contato) restringe aos aprovados quando
    presente. Retorna (planos com selected_asset, motivos de falta).
    """
    used_ids: set = set()
    used_sha: set = set()
    theme_counts: Dict[str, int] = {}
    last_theme = None
    last_subtheme = frozenset()
    last_frame = frozenset()
    family_count = 0
    last_family = False
    licensed_total = sum(1 for s in shots if s.get("kind") == "licensed")
    photo_cap = int(licensed_total * PHOTO_MAX_RATIO)
    # Teto familia maos/cartao no 1o passe (~15% dos licenciados,
    # min 2); 2o passe relaxa declarado se nao houver alternativa
    # aprovada/relevante — nunca inventa cena nem baixa a regua.
    family_cap = max(2, int(licensed_total * 0.15 + 0.999))
    if photo_cap_override is not None:
        photo_cap = max(0, min(photo_cap,
                               int(photo_cap_override)))
    photos = 0
    evidence_by_key = {}
    for _ev in vetting_evidence or []:
        if isinstance(_ev, dict) and _ev.get("candidate_id"):
            _k = (str(_ev.get("beat") or ""),
                  str(_ev["candidate_id"]))
            # Duplicado conflitante: fail-closed, nao last-wins.
            if _k in evidence_by_key and \
                    evidence_by_key[_k] is not None and \
                    evidence_by_key[_k] != _ev:
                evidence_by_key[_k] = None
            elif _k not in evidence_by_key:
                evidence_by_key[_k] = _ev

    def _effective(candidate, shot):
        meta = candidate_relevance(candidate, shot)
        key = (str(shot.get("beat") or ""),
               f"{candidate.get('source')}:"
               f"{candidate.get('source_asset_id')}")
        ev = evidence_relevance(candidate, shot,
                                evidence_by_key.get(key))
        return max(meta, ev) if ev is not None else meta

    def _rank(candidate, shot):
        return _effective(candidate, shot) - \
            grayscale_penalty(candidate) - closeup_penalty(candidate)
    missing: List[str] = []
    selected: List[Dict[str, Any]] = []
    for shot in shots:
        shot = dict(shot)
        if shot.get("kind") == "graphic":
            shot["visual_theme"] = "graphic_overlay"
            last_theme = "graphic_overlay"
            last_frame = frozenset()
            last_family = False
            selected.append(shot)
            continue
        _pre = (preapproved_shots or {}).get(
            int(shot.get("index") or 0))
        if _pre:
            # Cena Pipa pre-aprovada (proveniencia valida): nao
            # consome pool nem vetagem llava; placeholder com o
            # asset gerado, materializacao usa o arquivo.
            shot["selected_asset"] = dict(_pre)
            shot["visual_theme"] = "generated_scene"
            shot["pipa_preapproved"] = True
            shot["relevance_score"] = None
            last_theme = "generated_scene"
            last_frame = frozenset()
            last_family = False
            selected.append(shot)
            continue
        if shot.get("kind") == "demo":
            # Architect/demo-first: sem demo real validada o plano
            # NUNCA cai p/ B-roll licenciado (fail-closed).
            missing.append(
                f"plano {shot.get('index')} ({shot.get('beat')}): "
                "demo real ausente (missing_demo); B-roll nao "
                "substitui")
            selected.append(shot)
            continue
        pool = list(candidates_by_beat.get(str(shot.get("beat")))
                    or [])
        # Relevância à narração primeiro (genérico perde), depois
        # vídeo antes de foto e maior resolução.
        pool.sort(key=lambda c: (
            -_rank(c, shot),
            0 if c.get("asset_type") == "video" else 1,
            -int(c.get("width") or 0)))
        shot["blocklist_vetoes"] = sum(
            1 for c in pool if blocked_candidate_reason(c))
        chosen = None
        chosen_theme = None
        best_relevance = max(
            (_effective(c, shot) for c in pool),
            default=None)
        # Dedup tematico forte (P0.20): teto por categoria visual
        # (caderno <=3 no video) e sem repetir tema em planos
        # seguidos quando ha alternativa relevante; segundo passe
        # relaxa o teto registrando theme_relaxed, nunca asset.
        for _theme_pass in (0, 1):
         for candidate in pool:
            if chosen is not None:
                break
            if _effective(candidate, shot) < \
                    MIN_RELEVANCE_SCORE:
                continue
            _theme = visual_theme(candidate)
            _meta = _tokens(candidate.get("tags_text")) | _tokens(
                str(candidate.get("page_url") or "").replace("-", " "))
            _subtheme = frozenset(_meta & (_tokens(shot.get("query"))
                                           - _STOP))
            _frame = frozenset(_meta & {
                "office", "desk", "home", "cafe", "kitchen",
                "closeup", "wide", "overhead", "medium",
                "portrait", "window"})
            if _theme_pass == 0 and (
                    theme_counts.get(_theme, 0)
                    >= THEME_CAPS.get(_theme, 8)
                    or (_theme == last_theme and _theme in (
                        "hands_closeup", "notebook_writing",
                        "money_cash", "workspace_generic",
                        "card_payment", "invoice_cost"))
                    or (_frame and len(_frame) >= 2
                        and _frame == last_frame)
                    or (_subtheme and _subtheme == last_subtheme)
                    or (hands_card_family(candidate) and (
                        family_count >= family_cap or last_family))):
                continue
            key = (f"{candidate.get('source')}:"
                   f"{candidate.get('source_asset_id')}")
            # Rejeitado explicitamente pela vetagem visual nunca
            # volta pelo relaxamento (logo realtor pos-#41).
            if isinstance(excluded_ids, dict):
                # Rejeitado numa batida (logo nos pixels) nao
                # volta em outra batida/resgate.
                if any(key in (v or set())
                       for v in excluded_ids.values()):
                    continue
            elif excluded_ids is not None and key in excluded_ids:
                continue
            sha = candidate.get("sha256")
            if key in used_ids or (sha and sha in used_sha):
                continue
            if isinstance(vetted_ids, dict):
                beat_approved = vetted_ids.get(
                    str(shot.get("beat"))) or set()
                if key not in beat_approved:
                    continue
            elif vetted_ids is not None and key not in vetted_ids:
                continue
            if candidate.get("asset_type") == "image" \
                    and photos >= photo_cap:
                continue
            chosen = candidate
            chosen_theme = _theme
            last_subtheme = _subtheme
            last_frame = _frame
            shot["theme_relaxed"] = bool(_theme_pass == 1 and (
                theme_counts.get(_theme, 0)
                >= THEME_CAPS.get(_theme, 8)
                or _theme == last_theme
                or (hands_card_family(candidate) and (
                    family_count >= family_cap or last_family))))
            break
        if chosen is None and pool:
            # Sem candidato relevante/único/aprovado: gráfico local
            # declarado, nunca cena genérica silenciosa.
            shot["kind"] = "graphic"
            shot["relevance_fallback_graphic"] = True
            shot["relevance_score"] = best_relevance
            shot["metadata_relevance_score"] = max(
                (candidate_relevance(c, shot) for c in pool),
                default=None)
            _evs = [evidence_relevance(
                c, shot, evidence_by_key.get((
                    str(shot.get("beat") or ""),
                    f"{c.get('source')}:"
                    f"{c.get('source_asset_id')}")))
                for c in pool]
            _evs = [e for e in _evs if e is not None]
            shot["evidence_relevance_score"] = (
                max(_evs) if _evs else None)
            shot["fallback_reason"] = (
                "sem candidato licenciado com relevância >= "
                f"{MIN_RELEVANCE_SCORE:.0f} p/ a narração; "
                "gráfico local no lugar de cena genérica")
        elif chosen is None:
            missing.append(
                f"plano {shot.get('index')} ({shot.get('beat')}): "
                "sem candidato licenciado único aprovado")
        else:
            shot["relevance_score"] = _effective(chosen, shot)
            shot["metadata_relevance_score"] = candidate_relevance(
                chosen, shot)
            _ev = evidence_relevance(
                chosen, shot, evidence_by_key.get((
                    str(shot.get("beat") or ""),
                    f"{chosen.get('source')}:"
                    f"{chosen.get('source_asset_id')}")))
            shot["evidence_relevance_score"] = _ev
            if chosen_theme:
                theme_counts[chosen_theme] = \
                    theme_counts.get(chosen_theme, 0) + 1
                last_theme = chosen_theme
                shot["visual_theme"] = chosen_theme
            last_family = hands_card_family(chosen)
            if last_family:
                family_count += 1
            used_ids.add(f"{chosen.get('source')}:"
                         f"{chosen.get('source_asset_id')}")
            if chosen.get("sha256"):
                used_sha.add(str(chosen["sha256"]))
            if chosen.get("asset_type") == "image":
                photos += 1
            shot["selected_asset"] = chosen
        selected.append(shot)
    return selected, missing


def valid_vetting_evidence(entry: Any) -> bool:
    """Evidência semântica individual completa (P1 reauditoria).

    Aprovado só sustenta produção longa com descrição E
    correspondência não vazias, relevance_score numérico válido
    (50–100, mesmo piso do provider), modelo, decisão APPROVE e
    SHA256 válidos da imagem enviada e do preview. Campo
    ausente/adulterado = sem evidência, nunca aprovação."""
    if not isinstance(entry, dict):
        return False
    score = entry.get("relevance_score")
    return (
        str(entry.get("decision") or "").upper() == "APPROVE"
        and bool(str(entry.get("description") or "").strip())
        and bool(str(entry.get("correspondence") or "").strip())
        and bool(str(entry.get("model") or "").strip())
        and not isinstance(score, bool)
        and isinstance(score, (int, float))
        and math.isfinite(float(score))
        and 50 <= float(score) <= 100
        and bool(re.fullmatch(r"[0-9a-f]{64}", str(
            entry.get("image_sha256_sent") or "")))
        and bool(re.fullmatch(r"[0-9a-f]{64}", str(
            entry.get("preview_sha256") or ""))))


def contact_sheet_vetting(
        candidates_by_beat: Dict[str, List[Dict[str, Any]]],
        vision_provider: Optional[Callable],
        *, max_calls: int,
        progress: Optional[Callable[[str], None]] = None,
        needed_by_beat: Optional[Dict[str, int]] = None,
        preapproved_by_beat: Optional[Dict[str, int]] = None
        ) -> Dict[str, Any]:
    """Vetagem Ollama em folhas de contato, em rodadas por batida.

    Cada rodada mostra previews novos (nunca repetidos nem
    rejeitados), ranqueados pelo provider por relevancia, ate
    aprovados com evidencia completa cobrirem os planos da
    batida (``needed_by_beat``; padrao 1) ou o teto de chamadas
    acabar. Teto/pool esgotado sem cobertura = partial +
    problem_beats, nunca aprovacao inventada.

    O provider recebe (beat, candidatos) e devolve ids aprovados
    (``source:source_asset_id``) ou dict com ``approved_ids``.
    Teto duro de chamadas; falha marca parcial honesto e NÃO
    aprova em silêncio (batida sem vetagem fica fora do conjunto
    apenas se houve vetagem em alguma batida — chamador decide).
    """
    # Review #62: batida necessaria sem pool nao some da
    # vetagem (status ok inventado); entra e vira NOT_VETTED/
    # partial salvo cobertura Pipa pre-aprovada.
    # Cache pode trazer batidas antigas sem plano nesta prova;
    # veta-las consumia teto e marcava partial sem necessidade.
    beats_with_candidates = sorted(
        {str(b) for b in (needed_by_beat or {})}
        if needed_by_beat else
        {str(b) for b, c in candidates_by_beat.items() if c})
    _pre_counts = {}
    for _b in beats_with_candidates:
        try:
            _pre_counts[_b] = max(0, int(
                (preapproved_by_beat or {}).get(_b, 0)))
        except (TypeError, ValueError):
            _pre_counts[_b] = 0
    _needed_raw = {}
    for _b in beats_with_candidates:
        try:
            _needed_raw[_b] = max(1, int(
                (needed_by_beat or {}).get(_b, 1)))
        except (TypeError, ValueError):
            _needed_raw[_b] = 1
    if beats_with_candidates and all(
            _pre_counts[_b] >= _needed_raw[_b]
            for _b in beats_with_candidates):
        # Todas as batidas cobertas por cena Pipa pre-aprovada
        # (proveniencia valida): zero rodadas llava, sem inventar
        # evidencia de candidato licenciado.
        return {"status": "ok", "calls_used": 0,
                "http_calls_used": 0,
                "vetted_beats": len(beats_with_candidates),
                "beats": beats_with_candidates,
                "not_vetted_beats": [], "problem_beats": [],
                "long_production_auto_approval_blocked": False,
                "approved_ids": {b: set()
                                  for b in beats_with_candidates},
                "rejected_ids": {}, "candidate_evidence": [],
                "diagnostics": [], "errors": [],
                "preapproved_by_beat": dict(_pre_counts),
                "needed_by_beat": dict(_needed_raw),
                "rounds_by_beat": {b: 0
                                    for b in beats_with_candidates},
                "shown_by_beat": {b: []
                                   for b in beats_with_candidates},
                "correspondence": []}
    if vision_provider is None or max_calls <= 0:
        # P0.22 fail-closed: desligada/teto 0 NAO e neutro — e
        # NOT_VETTED em todas as batidas e bloqueia producao
        # longa (prova curta continua permitida p/ revisao).
        reason = ("vetagem visual desligada explicitamente"
                  if vision_provider is None
                  else "teto de vetagem 0")
        return {"status": "skipped", "calls_used": 0,
                "http_calls_used": 0, "vetted_beats": 0,
                "beats": beats_with_candidates,
                "not_vetted_beats": list(beats_with_candidates),
                "problem_beats": [{"beat": b,
                                   "status": "NOT_VETTED",
                                   "kind": "skipped",
                                   "detail": reason}
                                  for b in beats_with_candidates],
                "long_production_auto_approval_blocked": True,
                "approved_ids": None,
                "rejected_ids": {},
                "candidate_evidence": [],
                "diagnostics": [{"beat": b, "status": "NOT_VETTED",
                                 "kind": "skipped",
                                 "detail": reason}
                                for b in beats_with_candidates],
                "errors": [f"{b}: NOT_VETTED {reason}"
                           for b in beats_with_candidates],
                "note": reason + "; seleção por metadados/licença/"
                        "dedup, sem validação semântica inventada; "
                        "produção longa bloqueada (fail-closed)",
                "correspondence": []}
    approved: set = set()
    approved_by_beat: Dict[str, set] = {}
    rejected_by_beat: Dict[str, set] = {}
    candidate_evidence: List[Dict[str, Any]] = []
    calls = 0
    http_calls = 0
    errors: List[str] = []
    diagnostics: List[Dict[str, Any]] = []
    problem_beats: List[Dict[str, Any]] = []
    not_vetted_beats: List[str] = []
    vetted_beats = 0
    _vetted_ok_beats = set()
    # Cobertura Pipa pre-aprovada reduz o necessario licenciado;
    # batida totalmente coberta nao consome rodada llava.
    needed_map = {b: max(0, _needed_raw[b] - _pre_counts[b])
                  for b in beats_with_candidates}
    _pre_covered = {b for b in beats_with_candidates
                    if needed_map[b] == 0}
    shown_by_beat: Dict[str, set] = {b: set()
                                     for b in beats_with_candidates}
    rounds_by_beat: Dict[str, int] = {b: 0
                                      for b in beats_with_candidates}
    _flags: Dict[str, set] = {b: set() for b in beats_with_candidates}
    _done_beats = set(_pre_covered)
    _vetted_ok_beats.update(_pre_covered)
    vetted_beats = len(_vetted_ok_beats)
    _queue = [(str(b), list(c)) for b, c in
              candidates_by_beat.items()
              if c and str(b) in beats_with_candidates
              and str(b) not in _pre_covered]
    while _queue and calls < max_calls:
        beat, _all_candidates = _queue.pop(0)
        if beat in _done_beats:
            continue
        if len(approved_by_beat.get(beat) or set()) >= \
                needed_map.get(beat, 1):
            continue
        candidates = [
            c for c in _all_candidates
            if f"{c.get('source')}:{c.get('source_asset_id')}"
            not in shown_by_beat[beat]
            and f"{c.get('source')}:{c.get('source_asset_id')}"
            not in rejected_by_beat.get(beat, set())
            # Sem preview nao ha o que vetar: nao gastar rodada
            # nem derrubar a batida como NOT_VETTED (26/12 way_1
            # 3/4 aprovados + no_preview); vira pool_exhausted.
            and (c.get("preview_url") or c.get("thumbnail_url")
                 or c.get("image_url"))]
        if not candidates:
            _flags[beat].add("pool_exhausted")
            _done_beats.add(beat)
            continue
        rounds_by_beat[beat] += 1
        calls += 1
        try:
            try:
                result = vision_provider(beat, candidates)
            except Exception as first_exc:
                # Retry unico transitório (conexao/timeout: Ollama
                # fora do ar na prova 24/12) dentro do teto de
                # chamadas; nunca aprova sem evidencia.
                kind = str(getattr(first_exc, "kind", "") or
                           type(first_exc).__name__).lower()
                diag0 = getattr(first_exc, "diagnostic", None)
                if isinstance(diag0, dict):
                    kind = str(diag0.get("kind") or kind).lower()
                _remaining = len({
                    _b for _b, _c in _queue
                    if _b not in _vetted_ok_beats
                    and _b not in _done_beats})
                if kind not in ("connection", "timeout",
                                "connectionerror", "timeouterror",
                                "readtimeout", "connecttimeout") \
                        or calls + 1 + _remaining > max_calls:
                    raise
                # 1a tentativa tambem consumiu HTTP: contabilizar.
                if isinstance(diag0, dict) and \
                        diag0.get("http_calls") is not None:
                    http_calls += int(diag0["http_calls"])
                else:
                    http_calls += 1
                calls += 1
                if progress is not None:
                    progress(f"vetagem {beat}: {kind} transitório, "
                             "retry 1x dentro do teto")
                result = vision_provider(beat, candidates)
        except Exception as exc:
            # P0.21: nunca "(RuntimeError)" generico — causa,
            # etapa/HTTP/modelo/duracao vao p/ o relatorio e a
            # batida fica NOT_VETTED (falha nao e aprovacao).
            detail = str(exc) or type(exc).__name__
            errors.append(f"{beat}: NOT_VETTED vetagem falhou "
                          f"({type(exc).__name__}: {detail[:240]})")
            diag = getattr(exc, "diagnostic", None)
            if isinstance(diag, dict) \
                    and diag.get("http_calls") is not None:
                http_calls += int(diag["http_calls"])
            else:
                http_calls += 1
            entry = {"beat": str(beat), "status": "NOT_VETTED",
                     **(diag if isinstance(diag, dict)
                        else {"kind": type(exc).__name__,
                              "detail": detail[:300]})}
            if str(entry.get("kind") or "").lower() in (
                    "connection", "timeout"):
                entry["next_step"] = (
                    "Ollama indisponivel: abra o Ollama, aqueca com "
                    "'ollama run llava ok' e teste isolado com "
                    "'python -m cloud_hub.vision_vetting --help'; "
                    "depois rerode a prova. Longo segue bloqueado.")
            diagnostics.append(entry)
            if str(entry.get("kind") or "").lower() == "no_preview" \
                    and approved_by_beat.get(str(beat)):
                # Ja ha aprovados com evidencia: preview esgotado
                # e partial insufficient_approved, nao NOT_VETTED
                # que apaga o progresso; longo segue bloqueado.
                _flags[str(beat)].add("pool_exhausted")
            elif str(beat) not in not_vetted_beats:
                not_vetted_beats.append(str(beat))
            _done_beats.add(str(beat))
            continue
        ids = result.get("approved_ids") if isinstance(result, dict) \
            else result
        if not isinstance(ids, (list, tuple, set)):
            errors.append(f"{beat}: NOT_VETTED vetagem sem "
                          "approved_ids válido")
            if str(beat) not in not_vetted_beats:
                not_vetted_beats.append(str(beat))
            _done_beats.add(str(beat))
            continue
        meta = result.get("meta") if isinstance(result, dict) else None
        # Cache hit = 0 chamadas HTTP de verdade; "or 1" contava 1.
        http_calls += int(meta["http_calls"]) \
            if isinstance(meta, dict) \
            and meta.get("http_calls") is not None else 1
        _vetted_ok_beats.add(str(beat))
        vetted_beats = len(_vetted_ok_beats)
        beat_ids = {str(i) for i in ids}
        # P0.22: aprovado sem evidencia individual (descricao do
        # que foi visto, modelo, SHA256 da imagem enviada, decisao)
        # nao sustenta producao longa — parcial honesto + bloqueio,
        # nunca aprovacao semantica inventada.
        raw_evidence = result.get("evidence") \
            if isinstance(result, dict) else None
        evidenced = set()
        for entry in raw_evidence or []:
            if not isinstance(entry, dict):
                continue
            cid = str(entry.get("candidate_id") or "")
            sha = str(entry.get("image_sha256_sent") or "")
            if cid in beat_ids and valid_vetting_evidence(entry):
                evidenced.add(cid)
                candidate_evidence.append({
                    "candidate_id": cid, "beat": str(beat),
                    "intent": entry.get("intent")
                    or beat_visual_intent(str(beat)),
                    "model": entry.get("model"),
                    "decision": "APPROVE",
                    "description": str(
                        entry.get("description"))[:300],
                    "correspondence": str(
                        entry.get("correspondence")).strip()[:300],
                    "relevance_score": float(
                        entry.get("relevance_score")),
                    "image_sha256_sent": sha,
                    "preview_sha256": entry.get("preview_sha256")})
        raw_rejected = result.get("rejected_ids") \
            if isinstance(result, dict) else None
        rejected_by_beat.setdefault(str(beat), set()).update(
            str(i) for i in (raw_rejected or []))
        _shown_raw = result.get("shown_ids") \
            if isinstance(result, dict) else None
        _pool_ids = {f"{c.get('source')}:"
                     f"{c.get('source_asset_id')}"
                     for c in candidates}
        shown_now = (({str(i) for i in _shown_raw}
                      if isinstance(_shown_raw, (list, tuple, set))
                      else set()) | beat_ids | evidenced) & _pool_ids
        if not shown_now:
            # Provider sem shown_ids: aprovado/rejeitado/evidencia
            # sao o minimo comprovadamente mostrado.
            shown_now = (beat_ids | rejected_by_beat[str(beat)]
                         | evidenced) & _pool_ids
        shown_by_beat[str(beat)].update(shown_now)
        # Descricao denuncia logo/fumaca/trading/borrado: APPROVE
        # do modelo nao sustenta; vira rejeitado explicito.
        for entry in list(candidate_evidence):
            if entry.get("beat") == str(beat) and \
                    vetting_description_blocked(
                        entry.get("description"),
                        entry.get("correspondence")):
                candidate_evidence.remove(entry)
                evidenced.discard(entry["candidate_id"])
                beat_ids.discard(entry["candidate_id"])
                rejected_by_beat[str(beat)].add(
                    entry["candidate_id"])
                # Rejeitado explicito nao contamina a batida se
                # restarem aprovados com evidencia completa; sem
                # restante, missing/no-approved abaixo bloqueia.
                diagnostics.append({
                    "beat": str(beat), "status": "REJECTED",
                    "kind": "incompatible_description",
                    "detail": "descricao da vetagem denuncia "
                              "visual incompativel; aprovado "
                              "rejeitado",
                    "candidate_ids": [entry["candidate_id"]]})
        missing_evidence = sorted(beat_ids - evidenced)
        if missing_evidence:
            _flags[str(beat)].add("incomplete_evidence")
            rejected_by_beat[str(beat)].update(missing_evidence)
        if not evidenced:
            _flags[str(beat)].add("no_approved_evidence")
        # So aprovado com evidencia completa entra na selecao;
        # mostrado e nao aprovado vira rejeitado (nunca volta).
        rejected_by_beat[str(beat)].update(shown_now - evidenced)
        approved_by_beat.setdefault(str(beat), set()).update(evidenced)
        approved.update(evidenced)
        if progress is not None:
            progress(
                f"vetagem visual batida {beat} rodada "
                f"{rounds_by_beat[str(beat)]}: "
                f"{len(approved_by_beat[str(beat)])}/"
                f"{needed_map[str(beat)]} aprovado(s) com "
                f"evidencia, {len(shown_now)} preview(s) novos, "
                f"{len(shown_now - evidenced)} "
                "vetado(s)/nao aprovado(s)")
        if len(approved_by_beat[str(beat)]) < needed_map[str(beat)]:
            if not shown_now:
                _flags[str(beat)].add("no_new_previews")
                _done_beats.add(str(beat))
            elif calls < max_calls:
                _queue.append((str(beat), _all_candidates))
    for _b in beats_with_candidates:
        _have = len(approved_by_beat.get(_b) or set())
        if _have >= needed_map.get(_b, 1) or _b in not_vetted_beats:
            continue
        if "incomplete_evidence" in _flags[_b] and _have == 0:
            _kind = "incomplete_evidence"
            _detail = ("aprovados sem evidencia semantica "
                       "individual completa")
        elif "no_approved_evidence" in _flags[_b] and _have == 0:
            _kind = "no_approved_evidence"
            _detail = ("nenhum aprovado com evidencia completa "
                       "restou na batida")
        else:
            _kind = "insufficient_approved"
            _detail = (f"aprovados com evidencia {_have}/"
                       f"{needed_map.get(_b, 1)} planos; "
                       + ("pool de previews novos esgotado"
                          if "pool_exhausted" in _flags[_b]
                          or "no_new_previews" in _flags[_b]
                          else "teto de chamadas de vetagem "
                               "esgotado"))
        problem_beats.append({
            "beat": _b, "status": "PARTIAL", "kind": _kind,
            "detail": _detail,
            "approved_count": _have,
            "needed_count": needed_map.get(_b, 1),
            "rounds": rounds_by_beat.get(_b, 0)})
        diagnostics.append(dict(problem_beats[-1],
                                status="NOT_VETTED"))
        errors.append(f"{_b}: {_detail} "
                      "(producao longa bloqueada)")
    for _b in not_vetted_beats:
        if not any(x.get("beat") == _b for x in problem_beats):
            _diag = next((d for d in diagnostics
                          if d.get("beat") == _b), {})
            problem_beats.append({
                "beat": _b, "status": "NOT_VETTED",
                "kind": _diag.get("kind") or "not_vetted",
                "detail": _diag.get("detail") or
                          "batida sem vetagem completa"})
    if errors and not problem_beats:
        # Partial nunca sem batida/motivo: erro sem batida
        # identificada vira problema explicito de todas.
        for _b in beats_with_candidates:
            problem_beats.append({
                "beat": _b, "status": "PARTIAL",
                "kind": "incomplete_evidence",
                "detail": "; ".join(errors)[:300]})
    status = ("ok" if not errors and not not_vetted_beats
              and not problem_beats
              and vetted_beats >= len(beats_with_candidates)
              else "partial")
    return {"status": status,
            "calls_used": calls, "http_calls_used": http_calls,
            "vetted_beats": vetted_beats,
            "beats": beats_with_candidates,
            "not_vetted_beats": not_vetted_beats,
            "problem_beats": problem_beats,
            "diagnostics": diagnostics,
            "candidate_evidence": candidate_evidence,
            # P0.22 fail-closed: qualquer coisa diferente de ok
            # (skipped/parcial/falha/sem evidencia) bloqueia a
            # producao longa; revisao humana auditavel a parte.
            "long_production_auto_approval_blocked": status != "ok",
            "approved_ids": approved_by_beat if vetted_beats else None,
            "rejected_ids": {b: sorted(v) for b, v in
                             rejected_by_beat.items()},
            "needed_by_beat": needed_map,
            "preapproved_by_beat": dict(_pre_counts),
            "rounds_by_beat": rounds_by_beat,
            "shown_by_beat": {b: sorted(v) for b, v in
                              shown_by_beat.items()},
            "correspondence": [
                {"beat": beat,
                 "approved_ids": sorted(ids),
                 "approved_count": len(ids),
                 "candidates_count": len(
                     candidates_by_beat.get(beat) or []),
                 "vetoed_count": max(
                     0, len(candidates_by_beat.get(beat) or [])
                     - len(ids))}
                for beat, ids in sorted(approved_by_beat.items())],
            "errors": errors}


CARD_SAFE_X0, CARD_SAFE_X1 = 192, 1728  # safe area 10%  # margem segura 1920

# Zonas do end-card 1920x1080 (x0, y0, x1, y1). Contrato com o
# overlay desktop: QR canto inferior esquerdo x36-372 y476-800 e
# rotulo logo+trial+URL x384-1144 y696-788; legenda y>=820.
# O card so desenha fora dessas faixas: titulo/pergunta no topo,
# URL a direita no meio (prova 30/12: "WHICH WAY FIRST?" embaixo
# sobrepunha URL/rotulo do QR).
END_CARD_ZONES = {
    "title": (192, 96, 1728, 228),
    "question": (192, 248, 1728, 360),
    "url": (1000, 516, 1728, 612),
    "qr": (36, 476, 372, 800),
    "qr_label": (384, 696, 1144, 788),
    "subtitle": (0, 820, 1920, 1080),
}


def _card_font(draw, size):
    from PIL import ImageFont
    for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf",
                 "arialbd.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def wrap_card_text(draw, text, max_width, start_size,
                   max_lines=3, min_size=30):
    """Wrap + auto-fit: toda linha cabe em max_width.

    Prova 28/12 22:21: texto estourava as laterais. Nunca
    desenha linha maior que a margem segura; encolhe a fonte
    e quebra em linhas antes de qualquer truncamento."""
    words = str(text or "").split()
    if not words:
        return [], _card_font(draw, start_size)
    # Palavra unica maior que a margem (review #86: 80 X = 1850px
    # > 1620 mesmo na fonte minima): quebra em pedacos que cabem.
    _fmin = _card_font(draw, min_size)
    _chunked = []
    for _w in words:
        while draw.textlength(_w, font=_fmin) > max_width \
                and len(_w) > 1:
            _cut = max(1, int(len(_w) * max_width /
                              draw.textlength(_w, font=_fmin)))
            while _cut > 1 and draw.textlength(
                    _w[:_cut], font=_fmin) > max_width:
                _cut -= 1
            _chunked.append(_w[:_cut]); _w = _w[_cut:]
        _chunked.append(_w)
    words = _chunked
    size = start_size
    while size >= min_size:
        font = _card_font(draw, size)
        lines, cur = [], ""
        for word in words:
            trial = f"{cur} {word}".strip()
            if draw.textlength(trial, font=font) <= max_width:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = word
                # palavra unica maior que a largura: encolhe
                while draw.textlength(cur, font=font) > max_width \
                        and size > min_size:
                    size -= 4
                    font = _card_font(draw, size)
        if cur:
            lines.append(cur)
        if len(lines) <= max_lines and all(
                draw.textlength(x, font=font) <= max_width
                for x in lines):
            return lines, font
        size -= 6
    font = _card_font(draw, min_size)
    lines, cur = [], ""
    for word in words:
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(" .") + "..."
        while lines[-1] and draw.textlength(
                lines[-1], font=font) > max_width:
            lines[-1] = lines[-1][:-4].rstrip() + "..."
    return lines, font


_CARD_LABELS = {
    "en": {"flow": ["LEAD", "REPLY", "FOLLOW-UP", "CLOSE"],
           "before": "BEFORE", "after": "AFTER",
           "before_lines": ["Silence", "Forgotten quotes",
                            "No follow-up"],
           "after_lines": ["Reply in seconds",
                           "Follow-up on schedule",
                           "Customer back"],
           "steps": ["0 MIN", "1 HOUR", "1 DAY", "7 DAYS"],
           "check": ["Reply fast", "Follow up on schedule",
                     "Ask for the review"]},
    "es": {"flow": ["CLIENTE", "RESPUESTA", "SEGUIMIENTO",
                    "CIERRE"],
           "before": "ANTES", "after": "DESPUÉS",
           "before_lines": ["Silencio", "Presupuestos olvidados",
                            "Sin seguimiento"],
           "after_lines": ["Respuesta en segundos",
                           "Seguimiento con horario",
                           "Cliente de vuelta"],
           "steps": ["0 MIN", "1 HORA", "1 DÍA", "7 DÍAS"],
           "check": ["Responde rápido",
                     "Seguimiento con horario",
                     "Pide la reseña"]},
    "fr": {"flow": ["PROSPECT", "RÉPONSE", "RELANCE", "VENTE"],
           "before": "AVANT", "after": "APRÈS",
           "before_lines": ["Silence", "Devis oubliés",
                            "Aucune relance"],
           "after_lines": ["Réponse en secondes",
                           "Relance à l'heure",
                           "Client de retour"],
           "steps": ["0 MIN", "1 HEURE", "1 JOUR", "7 JOURS"],
           "check": ["Répondre vite", "Relancer à l'heure",
                     "Demander l'avis"]},
    "de": {"flow": ["ANFRAGE", "ANTWORT", "NACHFASSEN",
                    "ABSCHLUSS"],
           "before": "VORHER", "after": "NACHHER",
           "before_lines": ["Stille", "Vergessene Angebote",
                            "Kein Nachfassen"],
           "after_lines": ["Antwort in Sekunden",
                           "Nachfassen nach Plan",
                           "Kunde zurück"],
           "steps": ["0 MIN", "1 STUNDE", "1 TAG", "7 TAGE"],
           "check": ["Schnell antworten",
                     "Nachfassen nach Plan",
                     "Bewertung erbitten"]},
}


def render_graphic_card(text: str, subtitle: str = "",
                        seed: int = 0, style: str = "",
                        body: str = "",
                        language_code: str = "en") -> bytes:
    """Cena de valor 1920x1080 variada por layout (Pillow).

    Layouts: flow_diagram (caixas/setas), big_number,
    checklist, before_after, timeline, end_card (QR grande
    entra por overlay no centro), motion_numbers. Fundo com
    gradiente/elementos; texto sempre dentro da margem
    segura e estatico no render (sem zoom sobre texto)."""
    from PIL import Image, ImageDraw
    layout = style or "flow_diagram"
    labels = _CARD_LABELS.get(
        str(language_code or "en")[:2].lower(),
        _CARD_LABELS["en"])
    palettes = [((10, 18, 38), (24, 52, 92)),
                ((16, 24, 20), (20, 70, 54)),
                ((32, 16, 40), (70, 36, 92)),
                ((36, 24, 10), (96, 58, 18)),
                ((10, 30, 44), (16, 84, 96)),
                ((28, 12, 24), (92, 30, 58))]
    top, bottom = palettes[seed % len(palettes)]
    image = Image.new("RGB", (1920, 1080), top)
    draw = ImageDraw.Draw(image, "RGBA")
    for y in range(1080):
        t = y / 1080
        draw.line([(0, y), (1920, y)], fill=tuple(
            int(top[i] + (bottom[i] - top[i]) * t)
            for i in range(3)))
    # Elementos decorativos fora da area de texto.
    for i in range(6):
        cx = 120 + ((seed * 37 + i * 311) % 1680)
        cy = 60 + ((seed * 53 + i * 173) % 180)
        draw.ellipse([cx, cy, cx + 26, cy + 26],
                     fill=(245, 197, 66, 90) if i == seed % 6
                     else (255, 255, 255, 36))
    draw.rectangle([0, 1010, 1920, 1080], fill=(245, 197, 66))
    accent = (245, 197, 66)
    white, muted = (255, 255, 255), (210, 220, 240)
    main = (text or "APPLY IT").strip().upper()
    detail = " ".join(str(subtitle or "").split())
    if len(detail.split()) > 6:
        # PVC: card so palavras-chave; frase narrada duplicava
        # a legenda amarela (prova 29/12).
        from cloud_hub.professional_video_critic import card_keywords
        detail = card_keywords(detail)
    # Frase do corpo sem repetir o titulo.
    if detail.upper().startswith(main[:24]):
        detail = detail[len(main):].strip(" .:-")

    def draw_wrapped(value, cx, cy, max_w, start, fill,
                     max_lines=3, min_size=30, spacing=1.12):
        lines, font = wrap_card_text(
            draw, value, max_w, start, max_lines, min_size)
        line_h = int(font.size * spacing) \
            if hasattr(font, "size") else int(start * spacing)
        y = cy - line_h * len(lines) // 2
        for line in lines:
            draw.text((cx, y), line, fill=fill, font=font,
                      anchor="ma", stroke_width=3,
                      stroke_fill=(0, 0, 0, 160))
            y += line_h
        return y

    max_w = CARD_SAFE_X1 - CARD_SAFE_X0
    if layout == "end_card":
        # Layout por zonas (END_CARD_ZONES): titulo e pergunta
        # no topo, URL a direita no meio; faixa inferior fica
        # so p/ QR (esquerda) + rotulo logo/trial/URL do overlay
        # desktop, acima da legenda. Nada sobreposto.
        _tz = END_CARD_ZONES["title"]
        draw_wrapped("CHAMALEAD", (_tz[0] + _tz[2]) // 2,
                     (_tz[1] + _tz[3]) // 2, _tz[2] - _tz[0], 92,
                     white, max_lines=1)
        _question = (subtitle or "").strip().upper()
        if _question and _question != "CHAMALEAD":
            _qz = END_CARD_ZONES["question"]
            draw_wrapped(_question, (_qz[0] + _qz[2]) // 2,
                         (_qz[1] + _qz[3]) // 2, _qz[2] - _qz[0],
                         64, accent, max_lines=1, min_size=30)
        _uz = END_CARD_ZONES["url"]
        draw_wrapped("CHAMALEAD.SHOP/US", (_uz[0] + _uz[2]) // 2,
                     (_uz[1] + _uz[3]) // 2, _uz[2] - _uz[0], 62,
                     accent, max_lines=1, min_size=34)
    elif layout == "flow_diagram" and ">" in main:
        # Titulo ja e o fluxo (LEAD > REPLY > CLOSE): caixas
        # duplicadas sobrepunham o titulo (auditoria 30/12).
        draw_wrapped(main, 960, 430, max_w, 110, accent, 2)
        if detail:
            draw_wrapped(detail, 960, 650, max_w - 200, 48,
                         muted, max_lines=3, min_size=32)
    elif layout == "flow_diagram":
        draw_wrapped(main, 960, 190, max_w, 84, white, 2)
        labels = labels["flow"]
        bw, gap, y0 = 340, 60, 430
        x = 960 - (bw * 4 + gap * 3) // 2
        for i, label in enumerate(labels):
            draw.rounded_rectangle(
                [x, y0, x + bw, y0 + 190], radius=28,
                fill=(255, 255, 255, 28),
                outline=accent if i == seed % 4 else white,
                width=6)
            draw_wrapped(label, x + bw // 2, y0 + 95, bw - 40,
                         52, white, max_lines=2, min_size=30)
            if i < 3:
                ax = x + bw + 8
                draw.polygon([(ax, y0 + 78), (ax + 44, y0 + 95),
                              (ax, y0 + 112)], fill=accent)
            x += bw + gap
        if detail:
            draw_wrapped(detail, 960, 720, max_w - 200, 46,
                         muted, max_lines=3, min_size=32)
    elif layout == "before_after":
        draw_wrapped(main, 960, 170, max_w, 80, white, 2)
        for i, (head, lines) in enumerate((
                (labels["before"], labels["before_lines"]),
                (labels["after"], labels["after_lines"]))):
            x0 = 220 + i * 780
            draw.rounded_rectangle(
                [x0, 330, x0 + 700, 790], radius=30,
                fill=(255, 255, 255, 24),
                outline=(220, 80, 80) if i == 0 else (80, 220, 140),
                width=6)
            draw_wrapped(head, x0 + 350, 410, 620, 64,
                         (255, 150, 150) if i == 0
                         else (150, 255, 190), max_lines=1)
            y = 510
            for line in lines:
                draw_wrapped(line, x0 + 350, y, 620, 46, white,
                             max_lines=2, min_size=32)
                y += 105
    elif layout == "timeline":
        draw_wrapped(main, 960, 190, max_w, 84, white, 2)
        steps = labels["steps"]
        y = 560
        draw.line([(260, y), (1660, y)], fill=accent, width=10)
        for i, step in enumerate(steps):
            cx = 340 + i * 413
            draw.ellipse([cx - 52, y - 52, cx + 52, y + 52],
                         fill=accent)
            draw_wrapped(str(i + 1), cx, y, 90, 56,
                         (20, 20, 20), max_lines=1)
            draw_wrapped(step, cx, y + 130, 360, 50, white,
                         max_lines=1, min_size=32)
        if detail:
            draw_wrapped(detail, 960, 770, max_w - 200, 44,
                         muted, max_lines=2, min_size=32)
    elif layout == "checklist":
        draw_wrapped(main, 960, 170, max_w, 80, white, 2)
        items = [x.strip() for x in
                 re.split(r"[.;]", detail) if x.strip()][:3] or \
            labels["check"]
        y = 360
        for item in items:
            draw.rounded_rectangle([330, y - 58, 1590, y + 58],
                                   radius=24,
                                   fill=(255, 255, 255, 24))
            draw.line([(400, y), (432, y + 34), (492, y - 38)],
                      fill=(80, 220, 140), width=14)
            lines, font = wrap_card_text(draw, item, 980, 48,
                                         max_lines=2, min_size=32)
            ly = y - int(font.size * 1.12) * len(lines) // 2
            for line in lines:
                draw.text((540, ly), line, fill=white, font=font,
                          anchor="la")
                ly += int(font.size * 1.12)
            y += 160
    else:  # big_number / motion_numbers / fallback
        # Numero solto sem unidade/contexto nao ensina nada
        # (review #86 render: "5" gigante): heroi e o titulo.
        hero = main
        draw_wrapped(hero, 960, 360, max_w, 150, accent,
                     max_lines=2, min_size=54)
        rest = detail if hero == main else main
        if rest and rest.upper() != hero.upper():
            draw_wrapped(rest, 960, 640, max_w - 160, 54,
                         white, max_lines=3, min_size=34)
        for i, h in enumerate((50, 80, 110)):
            x = 700 + i * 190
            draw.rectangle([x, 800 - h, x + 110, 800],
                           fill=accent if i == 1
                           else (255, 255, 255, 70))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def render_graphic_overlay(base_image, text: str,
                           subtitle: str = "",
                           seed: int = 0,
                           style: str = "") -> bytes:
    """Card WAY integrado: faixa curta sobre a cena licenciada.

    Auditoria P0.20: cartao estatico longo quebra a continuidade.
    O indicador vira lower-third sobre o still da cena vizinha,
    mantendo o fundo cinematografico visivel."""
    from PIL import Image, ImageDraw, ImageFont
    if isinstance(base_image, (bytes, bytearray)):
        with Image.open(io.BytesIO(bytes(base_image))) as src:
            image = src.convert("RGB").copy()
    else:
        image = base_image.convert("RGB").copy()
    scale = max(1920 / image.width, 1080 / image.height)
    image = image.resize((max(1920, int(image.width * scale)),
                          max(1080, int(image.height * scale))))
    left = (image.width - 1920) // 2
    top = (image.height - 1080) // 2
    image = image.crop((left, top, left + 1920, top + 1080))
    draw = ImageDraw.Draw(image, "RGBA")
    # Faixa no topo: lower-third em y780-1016 sobrepunha a legenda
    # amarela queimada (auditoria prova60 2026-12-19).
    # Area segura do Ken Burns 1.6x (centro visivel x360-1560):
    # faixa na borda esquerda era cortada ("Y 1/7", prova 23/12).
    _bx0, _by0, _bx1, _by1 = OVERLAY_BAND
    draw.rounded_rectangle([_bx0, _by0, _bx1, _by1], radius=28,
                           fill=(10, 14, 28, 205),
                           outline=(245, 197, 66, 255), width=6)
    draw.rectangle([_bx0, _by0, _bx0 + 16, _by1],
                   fill=(245, 197, 66, 255))

    def font(size: int):
        for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf",
                     "arialbd.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except Exception:
                continue
        return ImageFont.load_default()

    # Auto-fit dentro da faixa com margem segura: fonte fixa
    # estourava a direita do card (WAY 1/7 pos-#41).
    band_x0, band_y0, band_x1, band_y1 = OVERLAY_BAND
    text_x = band_x0 + 48
    max_w = band_x1 - text_x - 36

    def fit(value, start, min_size=24):
        size = start
        while size > min_size:
            f = font(size)
            if draw.textlength(value, font=f) <= max_w:
                return f, size
            size -= 4
        return font(min_size), min_size

    if style == "motion_numbers":
        for i, h in enumerate((58, 58, 58)):
            x = band_x1 - 320 + i * 90
            draw.rectangle([x, band_y1 - 52 - h, x + 54,
                            band_y1 - 52],
                           fill=(245, 197, 66, 255) if i == 1
                           else (120, 135, 175, 255))
    main = (text or "CHAMALEAD")[:40].upper()
    main_font, main_size = fit(main, 38)
    draw.text((text_x, band_y0 + 18), main,
              fill=(255, 255, 255, 255), font=main_font,
              stroke_width=3, stroke_fill=(0, 0, 0, 255))
    if subtitle:
        sub = subtitle[:64].upper()
        sub_font, _ = fit(sub, 20)
        draw.text((text_x + 4, band_y1 - 42), sub,
                  fill=(245, 197, 66, 255), font=sub_font)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def render_hook_overlay(base_image, text: str,
                        subtitle: str = "") -> bytes:
    """Texto gigante do hook queimado sobre still da cena.

    Pos-#43: on_screen_text so ia nos metadados e o render nao
    mostrava nada nos primeiros 7s. Faixa sobre o torso (acima da legenda,
    sem cobrir rosto no topo), fonte gigante,
    fora da zona da legenda; Ken Burns do render da movimento."""
    from PIL import Image, ImageDraw, ImageFont
    if isinstance(base_image, (bytes, bytearray)):
        with Image.open(io.BytesIO(bytes(base_image))) as src:
            image = src.convert("RGB").copy()
    else:
        image = base_image.convert("RGB").copy()
    scale = max(1920 / image.width, 1080 / image.height)
    image = image.resize((max(1920, int(image.width * scale)),
                          max(1080, int(image.height * scale))))
    left = (image.width - 1920) // 2
    top = (image.height - 1080) // 2
    image = image.crop((left, top, left + 1920, top + 1080))
    draw = ImageDraw.Draw(image, "RGBA")
    # Ken Burns zoom ate 1.6x corta as bordas (centro visivel
    # ~1200px de largura): faixa e texto dentro da area segura
    # central, nunca cortando STOP/REAL/MANUAL nas bordas.
    # Faixa menor (150px) em vez do bloco de 230px.
    # Mesmo estilo limpo do card WAY (auditoria 25/12):
    # faixa OVERLAY_BAND, borda amarela, barra lateral.
    band = OVERLAY_BAND
    draw.rounded_rectangle(band, radius=28,
                           fill=(10, 14, 28, 205),
                           outline=(245, 197, 66, 255), width=6)
    draw.rectangle([band[0], band[1], band[0] + 16, band[3]],
                   fill=(245, 197, 66, 255))
    def font(size):
        for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf",
                     "arialbd.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except Exception:
                continue
        return ImageFont.load_default()
    value = (text or "LOST LEADS = LOST SALES")[:32].upper()
    # Auto-fit com margem segura p/ zoom 1.6x: largura util
    # 1040px (faixa 1120 - margens), altura util da faixa.
    max_w = (band[2] - band[0]) - 96
    size = 84
    # Piso baixo: texto patologico de 32 chars largos nao pode
    # cortar nas bordas; encolhe ate caber na area segura.
    while size > 18 and draw.textlength(
            value, font=font(size)) > max_w:
        size -= 2
    f = font(size)
    x = (1920 - draw.textlength(value, font=f)) / 2
    draw.text((x, (band[1] + band[3]) / 2 - (22 if subtitle else 0)),
              value, fill=(255, 255, 255, 255), font=f, anchor="lm",
              stroke_width=5, stroke_fill=(0, 0, 0, 255))
    if subtitle:
        sub = str(subtitle)[:64].upper()
        ssize = 30
        while ssize > 16 and draw.textlength(
                sub, font=font(ssize)) > max_w:
            ssize -= 2
        draw.text((960, band[3] - 34), sub,
                  fill=(245, 197, 66, 255), font=font(ssize),
                  anchor="mm", stroke_width=2,
                  stroke_fill=(0, 0, 0, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def proof_slice(script: Dict[str, Any], shots: List[Dict[str, Any]],
                proof_seconds: float = 60.0,
                include_demo: bool = False
                ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Prova encerra na ultima frase completa <= alvo (nunca meio
    de palavra/frase); planos acompanham a duracao real cortada.

    include_demo (demo real registrada/validada): reserva o trecho
    final da prova p/ a cena way_4/demo, p/ Derik auditar a demo
    na tela dentro dos 60s; sem demo, corte atual inalterado."""
    if script.get("format") == ARCHITECT_FORMAT:
        # Prova 60s valor primeiro: ensino da dor -> comentario
        # rapido ChamaLead (mid-roll) -> QR final. Demo <=~15%.
        budget = int(proof_seconds * WORDS_PER_SECOND)
        by_section = {str(sc.get("section")): sc
                      for sc in script.get("scenes") or []}
        def _take(scene, max_words):
            chosen, used = [], 0
            for sentence in _sentences(scene.get("narration")):
                w = len(sentence.split())
                if chosen and used + w > max_words:
                    break
                if not chosen and w > max_words:
                    chosen.append(" ".join(sentence.split()[:max_words]) + ".")
                    used = max_words
                    break
                chosen.append(sentence); used += w
            return ({**scene, "narration": " ".join(chosen)}
                    if chosen else None), used
        scenes, remaining = [], budget
        # ~70% valor, ~15% mid-roll, resto QR/veredito final.
        value_budget = int(budget * 0.55)
        for name in ("hook", "way_1", "way_2", "way_3"):
            scene = by_section.get(name)
            if not scene or value_budget <= 0:
                continue
            part, used = _take(scene, value_budget)
            if part:
                scenes.append(part); value_budget -= used
                remaining -= used
        mid = by_section.get("midroll_chamalead")
        if include_demo and not mid:
            # Demo validada no longo (ex. scene39) mas cena
            # mid-roll ausente no roteiro da prova: puxa o
            # trecho demo dos planos completos em vez de
            # materializar prova so com licenciado (30/12:
            # 3 licensed/10,2s, demo_ratio 0).
            _full_demo = next(
                (s for s in shots or []
                 if s.get("kind") == "demo"
                 or s.get("section") == "midroll_chamalead"
                 or s.get("beat") == "midroll_chamalead"), None)
            if _full_demo is not None:
                mid = {
                    "section": "midroll_chamalead",
                    "architect_beat": "midroll_chamalead",
                    "visual_kind": "demo",
                    "narration": str(
                        _full_demo.get("narration_excerpt")
                        or "Here is ChamaLead in action. "
                           "See chamalead.shop/us."),
                    "screen": _full_demo.get("query"),
                    "on_screen_text": "CHAMALEAD.SHOP/US"}
        if mid:
            if include_demo:
                # Mid-roll com demo validada e plano demo,
                # nunca licenciado/grafico (classificacao
                # herdada nao pode engolir a demo).
                mid = {**mid, "visual_kind": "demo"}
            # Mid-roll visivel na prova: 8-10s (25-32 palavras),
            # frases completas e gramaticais. _take parava na
            # 1a frase (~3s) porque a 2a estourava o orcamento.
            _sents = _sentences(mid.get("narration"))
            _url_i = next((i for i, x in enumerate(_sents)
                           if "chamalead.shop/us" in x), None)
            if _sents and _url_i is not None:
                _chosen = ([_sents[0]] if _url_i == 0
                           else [_sents[0], _sents[_url_i]])
                _w = sum(len(x.split()) for x in _chosen)
                for _extra in _sents[_url_i + 1:]:
                    if _w >= 25:
                        break
                    _chosen.append(_extra)
                    _w += len(_extra.split())
                part = {**mid, "narration": " ".join(_chosen)}
                scenes.append(part); remaining -= _w
            else:
                part, used = _take(mid, max(25, int(budget * 0.15)))
                if part:
                    scenes.append(part); remaining -= used
        # Valor continua depois do comentario rapido.
        way4 = by_section.get("way_4")
        if way4 and remaining > 30:
            part, used = _take(way4, remaining - 24)
            if part:
                scenes.append(part); remaining -= used
        cta = by_section.get("cta_affiliate")
        if cta and remaining > 0:
            sentences = _sentences(cta.get("narration"))
            tail = sentences[-1:]  # lembrete QR = ultima fala
            part, used = _take({**cta, "narration": " ".join(tail)},
                               remaining)
            if part:
                scenes.append(part); remaining -= used
        used_words = budget - remaining
        actual = min(float(proof_seconds),
                     used_words / WORDS_PER_SECOND)
        proof_script = {**script, "scenes": scenes,
                        "proof_seconds": proof_seconds,
                        "proof_actual_seconds": round(actual, 2),
                        "proof_ends_sentence_complete": bool(scenes),
                        "proof_demo_included": any(
                            sc.get("visual_kind") == "demo"
                            for sc in scenes)}
        proof_shots = build_shot_list(proof_script)
        if include_demo and not any(
                s.get("kind") == "demo" for s in proof_shots):
            # Ultima garantia: injeta o plano demo do longo
            # no meio da prova (antes do CTA) com duracao
            # propria; gate pos-materializacao segue exigindo
            # asset demo_real de verdade.
            _full_demo = next(
                (s for s in shots or []
                 if s.get("kind") == "demo"
                 or s.get("section") == "midroll_chamalead"
                 or s.get("beat") == "midroll_chamalead"), None)
            if _full_demo is not None:
                _demo_shot = {
                    **_full_demo, "kind": "demo",
                    "visual_kind": "demo", "demo_first": True,
                    "section": "midroll_chamalead",
                    "beat": "midroll_chamalead",
                    "architect_beat": "midroll_chamalead",
                    "duration_seconds": 8.0,
                    "motion": "demo_fit",
                    "camera_motion": "demo_fit"}
                _pos = max(1, len(proof_shots) - 1)
                proof_shots.insert(_pos, _demo_shot)
                proof_script["proof_demo_included"] = True
        for i, shot in enumerate(proof_shots, 1):
            shot["index"] = i
        proof_script["architect_proof"] = architect_proof_report(
            proof_script, proof_shots)
        return proof_script, proof_shots
    word_budget = int(proof_seconds * WORDS_PER_SECOND)
    demo_scene = None
    demo_words = 0
    if include_demo:
        for scene in script.get("scenes") or []:
            if scene.get("section") == "way_4" or \
                    scene.get("way_number") == 4:
                demo_scene = scene
                break
        if demo_scene is not None:
            demo_words = min(45, word_budget // 4)
            word_budget -= demo_words
    scenes, remaining = [], word_budget
    for scene in script.get("scenes") or []:
        if remaining <= 0:
            break
        if demo_scene is not None and scene is demo_scene:
            continue  # entra uma vez, no trecho final reservado
        narration = str(scene.get("narration") or "")
        sentences = re.findall(r"[^.!?]+[.!?]", narration) or \
            ([narration.strip()] if narration.strip() else [])
        chosen = []
        for sentence in sentences:
            words = sentence.split()
            if len(words) > remaining:
                break
            chosen.append(sentence.strip()); remaining -= len(words)
        if chosen:
            scenes.append({**scene, "narration": " ".join(chosen)})
        if remaining <= 0 or len(chosen) < len(sentences):
            break
    if demo_scene is not None and demo_words:
        narration = str(demo_scene.get("narration") or "")
        sentences = re.findall(r"[^.!?]+[.!?]", narration) or \
            ([narration.strip()] if narration.strip() else [])
        chosen, left = [], demo_words
        for sentence in sentences:
            words = sentence.split()
            if len(words) > left:
                break
            chosen.append(sentence.strip()); left -= len(words)
        if chosen:
            scenes.append({**demo_scene,
                           "narration": " ".join(chosen),
                           "proof_demo_excerpt": True})
            remaining -= (demo_words - left)
        else:
            # Sem frase completa no orcamento: demo nao entra
            # (nem narracao nem planos), sem contar palavras.
            demo_scene = None
            remaining += demo_words
    used_words = (int(proof_seconds * WORDS_PER_SECOND)
                  - remaining) if demo_scene is not None else \
        word_budget - remaining
    actual_seconds = min(float(proof_seconds),
                         used_words / WORDS_PER_SECOND)
    proof_script = {**script, "scenes": scenes,
                    "proof_seconds": proof_seconds,
                    "proof_actual_seconds": round(actual_seconds, 2),
                    "proof_ends_sentence_complete": bool(scenes)}
    proof_shots, cursor = [], 0.0
    demo_shots = [s for s in shots if s.get("section") == "way_4"
                  or s.get("way_number") == 4] \
        if demo_scene is not None else []
    demo_seconds = min(15.0, actual_seconds / 4) if demo_shots else 0.0
    main_seconds = actual_seconds - demo_seconds
    for shot in shots:
        if cursor >= main_seconds:
            break
        if demo_shots and (shot.get("section") == "way_4"
                           or shot.get("way_number") == 4):
            continue
        duration = min(float(shot.get("duration_seconds") or 0),
                       main_seconds - cursor)
        if duration <= 0:
            continue
        proof_shots.append({**shot, "duration_seconds":
                            round(duration, 2)})
        cursor += duration
    for shot in demo_shots[:2]:
        if cursor >= actual_seconds:
            break
        duration = min(float(shot.get("duration_seconds") or 7.5),
                       actual_seconds - cursor)
        proof_shots.append({**shot, "duration_seconds":
                            round(duration, 2),
                            "proof_demo_excerpt": True})
        cursor += duration
    proof_script["proof_demo_included"] = bool(
        demo_shots and any(s.get("proof_demo_excerpt")
                           for s in proof_shots))
    return proof_script, proof_shots


def shot_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def affiliate_qr_windows(script_scenes, proof_seconds=None):
    """Janelas QR: SO no CTA final narrado (prova 21:26).

    QR sobre way_4/B-roll antes da demo (45s, reuniao) e proibido:
    janela so em cena cta_affiliate que seja a ultima secao e
    comece depois do primeiro plano demo marcado. Prova truncada
    sem CTA real incluido nao mostra QR. proof_seconds None/0 =
    render cheio; invalido (bool/NaN/inf/negativo/texto) = sem QR.
    """
    scenes = [sc for sc in (script_scenes or [])
              if isinstance(sc, dict)]
    sections = [str(sc.get("section") or "") for sc in scenes
                if str(sc.get("section") or "")]
    # CTA final: pode vir seguido de tease/checklist, mas nunca
    # de outro capitulo (way_*/hook) — ai nao e CTA final e o
    # QR sairia no meio do video. Review PR #75.
    if "cta_affiliate" not in sections:
        return []
    windows, cursor = [], 0.0
    first_demo_start = None
    last_chapter_end = 0.0
    for scene in scenes:
        _dur = scene.get("duration_seconds")
        try:
            duration = 0.0 if isinstance(_dur, bool) else \
                float(_dur or 0)
        except (TypeError, ValueError):
            duration = 0.0
        if not math.isfinite(duration) or duration < 0:
            duration = 0.0
        asset = scene.get("selected_asset") or {}
        is_demo = bool(scene.get("demo_first")
                       or scene.get("proof_demo_excerpt")
                       or scene.get("demo_asset")
                       or (isinstance(asset, dict)
                           and asset.get("source") == "demo_real"))
        if is_demo and first_demo_start is None:
            first_demo_start = cursor
        _sec = str(scene.get("section") or "")
        if _sec.startswith("way_") or _sec == "hook":
            last_chapter_end = cursor + duration
        if duration > 0 and _sec == "cta_affiliate":
            windows.append([round(cursor, 2),
                            round(cursor + duration, 2)])
        cursor += duration
    # So CTA depois do ultimo capitulo (tease depois pode).
    windows = [w for w in windows if w[0] >= last_chapter_end]
    if first_demo_start is not None:
        windows = [w for w in windows if w[0] >= first_demo_start]
    if proof_seconds is not None and proof_seconds != 0:
        try:
            limit = float(proof_seconds)
        except (TypeError, ValueError):
            return []
        if isinstance(proof_seconds, bool) or \
                not math.isfinite(limit) or limit < 0:
            return []
        windows = [[a, round(min(b, limit), 2)]
                   for a, b in windows if a < limit]
    merged = []
    for win in windows:
        if win[1] <= win[0]:
            continue
        if merged and win[0] <= merged[-1][1] + 0.01:
            merged[-1][1] = max(merged[-1][1], win[1])
        else:
            merged.append(list(win))
    return merged

def landing_qr_windows(script_scenes, proof_seconds=None):
    """QR landing no end-card: ultimos 8s, prova e longo.

    Prova truncada sem CTA narrado tambem fecha com QR
    chamalead.shop/us (Derik 28/12: nunca no_qr_configured
    nesse caminho). Janela = [total-8, total] (min 3s)."""
    total = 0.0
    for sc in script_scenes or []:
        if isinstance(sc, dict):
            try:
                d = float(sc.get("duration_seconds") or 0)
            except (TypeError, ValueError):
                d = 0.0
            if math.isfinite(d) and d > 0:
                total += d
    if proof_seconds and not isinstance(proof_seconds, bool):
        try:
            total = min(total, float(proof_seconds)) if total else float(proof_seconds)
        except (TypeError, ValueError):
            pass
    if total < 3:
        return []
    # QR grande so sobre o end-card: janela nao invade a cena
    # anterior ao cta_affiliate final (review #86).
    start = max(0.0, total - 8.0)
    acc = 0.0
    for sc in script_scenes or []:
        if not isinstance(sc, dict):
            continue
        try:
            d = float(sc.get("duration_seconds") or 0)
        except (TypeError, ValueError):
            d = 0.0
        if sc.get("section") == "cta_affiliate" and d > 0:
            start = max(start, min(acc, total - 3.0))
        if math.isfinite(d) and d > 0:
            acc += d
    return [[round(start, 2), round(total, 2)]]


def merge_rescue_vetting(vetting, new_by_beat, vision_provider,
                         *, remaining_calls, progress=None,
                         needed_by_beat=None):
    """Veta candidatos de resgate antes da selecao.

    So aprovado com evidencia completa entra em approved_ids;
    rejeitado/incompleto/sem teto fica excluido, partial e
    longo fail-closed. Retorna ids excluidos."""
    new_by_beat = {b: c for b, c in (new_by_beat or {}).items() if c}
    if not new_by_beat:
        return []
    all_new = {f"{c.get('source')}:{c.get('source_asset_id')}"
               for cs in new_by_beat.values() for c in cs}
    if vision_provider is None or remaining_calls is None:
        remaining_calls = 0
    if remaining_calls <= 0:
        vetting["status"] = "partial"
        for beat in new_by_beat:
            vetting.setdefault("problem_beats", []).append({
                "beat": beat, "status": "NOT_VETTED",
                "kind": "rescue_unvetted_excluded",
                "detail": "teto de vetagem esgotado; candidatos "
                          "de resgate excluidos"})
        vetting.setdefault("errors", []).append(
            "resgate sem teto de vetagem: candidatos excluidos, "
            "longo bloqueado")
        vetting["long_production_auto_approval_blocked"] = True
        return sorted(all_new)
    rv = contact_sheet_vetting(new_by_beat, vision_provider,
                               max_calls=remaining_calls,
                               progress=progress,
                               needed_by_beat=needed_by_beat)
    vetting["calls_used"] = int(vetting.get("calls_used") or 0) \
        + int(rv.get("calls_used") or 0)
    vetting["http_calls_used"] = int(
        vetting.get("http_calls_used") or 0) + int(
        rv.get("http_calls_used") or 0)
    evidenced = {(str(e.get("beat")), str(e.get("candidate_id")))
                 for e in rv.get("candidate_evidence") or []
                 if isinstance(e, dict) and valid_vetting_evidence(e)
                 and not vetting_description_blocked(
                     e.get("description"), e.get("correspondence"))}
    approved = vetting.get("approved_ids")
    if not isinstance(approved, dict):
        approved = {}
        vetting["approved_ids"] = approved
    for beat, ids in (rv.get("approved_ids") or {}).items():
        approved.setdefault(beat, set()).update(
            i for i in ids if (str(beat), str(i)) in evidenced)
    for beat, ids in (rv.get("rejected_ids") or {}).items():
        cur = vetting.setdefault("rejected_ids", {})
        cur[beat] = sorted(set(cur.get(beat) or []) | set(ids))
    vetting.setdefault("candidate_evidence", []).extend(
        rv.get("candidate_evidence") or [])
    for beat, ids in (rv.get("shown_by_beat") or {}).items():
        cur = vetting.setdefault("shown_by_beat", {})
        cur[beat] = sorted(set(cur.get(beat) or []) | set(ids))
    for beat, n in (rv.get("rounds_by_beat") or {}).items():
        cur = vetting.setdefault("rounds_by_beat", {})
        cur[beat] = int(cur.get(beat) or 0) + int(n or 0)
    excluded = sorted({
        f"{c.get('source')}:{c.get('source_asset_id')}"
        for beat, cs in new_by_beat.items() for c in cs
        if f"{c.get('source')}:{c.get('source_asset_id')}"
        not in (approved.get(beat) or set())})
    _needed = needed_by_beat or vetting.get("needed_by_beat") or {}
    _pre = vetting.get("preapproved_by_beat") or {}
    _deficit = any(
        len(approved.get(b) or set()) + int(_pre.get(b) or 0)
        < int(_needed.get(b) or 1) for b in new_by_beat)
    if _deficit:
        vetting["status"] = "partial"
        vetting.setdefault("problem_beats", []).extend(
            rv.get("problem_beats") or [])
        vetting.setdefault("errors", []).extend(rv.get("errors") or [])
    vetting["long_production_auto_approval_blocked"] = \
        vetting.get("status") != "ok"
    return excluded
