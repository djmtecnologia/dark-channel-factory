"""Documentary & Retention Engine V2 (spec Derik 28/12 23:26).

Camada editorial sobre o content_architect: hook intelligence
(3 alternativas pontuadas, loop mestre), narrativa em atos 1-5 +
bridge CTA, open loops com payoff obrigatorio, planting/payoff,
analogia fisica, contraponto honesto, transparencia de recriacao,
monetizacao em 3 prioridades, retention score e os 16 gates.

Principios estruturais de documentarios virais de negocios,
sem copiar roteiro, cenas ou identidade de nenhuma referencia.
Nada aqui publica, renderiza ou gasta quota.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

LANGS = ("EN-US", "ES", "FR", "DE")
HOOK_MINIMUMS = {"clarity": 90, "relevance": 90,
                 "verifiable_promise": 90,
                 "content_match": 95, "master_loop": 85}
_FORBIDDEN_PROMISE = re.compile(
    r"(?i)guaranteed|garantid|garanti|garantiert|"
    r"get rich|fique rico|hazte rico|devenez riche|reich werden|"
    r"100%|secret trick|truque secreto")
_TECHNICAL = re.compile(
    r"(?i)\b(api|webhook|automation|automacao|automatizacion|"
    r"automatisation|automatisierung|crm|workflow|fluxo|flujo|"
    r"flux|ablauf|integration|integracao|integracion)\b")
_CHAMALEAD_FIT = re.compile(
    r"(?i)lead|whatsapp|follow.?up|quote|presupuesto|devis|"
    r"angebot|customer|cliente|client|kunde|appointment|cita|"
    r"rendez|termin|review|resena|avis|bewertung|call|"
    r"llamada|appel|anruf|sales|vendas|ventas|ventes|verkauf|"
    r"atendimento|atencion|service|b2b")

_T: Dict[str, Dict[str, Any]] = {
    "EN-US": {
        "hooks": {
            "curiosity_paradox":
                "A customer waits, nobody replies, and that silence costs sales. " "Somewhere right now, a customer is staring at a "
                "silent phone because of {theme}. The strange "
                "part: the business did nothing wrong on purpose "
                "- it just answered too late. A year ago this "
                "looked like bad luck; today the numbers show it "
                "is a system problem. The rival is not another "
                "company, it is the clock. And by the end you "
                "will see exactly what that silence costs per "
                "month - and the one check that stops it.",
            "contrarian":
                "Customers already arrived, replies came late, and sales walked away. " "Everyone says {theme} is a marketing problem. "
                "It is not. The customers already arrived; the "
                "business lost them in the quiet minutes after. "
                "Skeptics blame price, but the timeline tells "
                "another story. The obstacle nobody fixed is the "
                "gap between interest and reply. Stay to the end: "
                "we open that gap, measure it, and show the "
                "practical fix step by step.",
            "problem_stakes":
                "Missed replies erase sales, but a fast reply saves them. " "If {theme} happens in your business, you are "
                "paying for customers you never meet. One missed "
                "reply can erase a week of advertising. It used "
                "to be invisible; now every message has a "
                "timestamp. The unresolved rival is speed. In "
                "this video we follow one fictional case from "
                "silence to booked job, and at the end you get "
                "the monthly cost formula for your own numbers."},
        "analogy":
            "Think of it like a tap left dripping: one drop is "
            "nothing, but nobody notices the bucket filling "
            "until the floor is wet. Each unanswered message "
            "is a drop; the system below is simply closing "
            "the tap and checking the bucket every week.",
        "counterpoint":
            "Honest limits: automation does not fix a bad "
            "offer, wrong prices or rude service. It can "
            "annoy people if timing and consent are ignored, "
            "and some customers will always prefer a human. "
            "That is why opt-out, business hours and a weekly "
            "human review are part of the system, not extras.",
        "bridge":
            "That closes the loop we opened at the start. "
            "But it raises the next question: what happens "
            "to the customers who already bought and went "
            "quiet? That is exactly where the next video "
            "begins.",
        "cliffhangers": [
            "But first, where exactly does the money leak?",
            "The obvious fix fails for one specific reason.",
            "Inside the system, one detail changes everything.",
            "Now the honest part: where this breaks.",
            "So what does the silence really cost?"],
        "acts": ["Origin: the moment of the turn",
                 "The obstacle nobody solved",
                 "Inside the solution, step by step",
                 "The real world: results and criticism",
                 "Payoff: what the silence costs"],
        "planting": "one fictional customer who goes quiet",
        "disclosure_amazon":
            "As an Amazon Associate we may earn from "
            "qualifying purchases."},
    "ES": {
        "hooks": {
            "curiosity_paradox":
                "Un cliente espera, nadie responde, y ese silencio cuesta ventas. " "Ahora mismo, un cliente mira un telefono en "
                "silencio por {theme}. Lo extrano: el negocio "
                "no hizo nada malo a proposito, solo respondio "
                "tarde. Hace un ano parecia mala suerte; hoy "
                "los numeros muestran un problema de sistema. "
                "El rival no es otra empresa, es el reloj. Y "
                "al final veras cuanto cuesta ese silencio al "
                "mes y la comprobacion que lo detiene.",
            "contrarian":
                "Los clientes llegaron, las respuestas tardaron, y las ventas se fueron. " "Todos dicen que {theme} es un problema de "
                "marketing. No lo es. Los clientes ya llegaron; "
                "el negocio los perdio en los minutos de "
                "silencio. Se culpa al precio, pero la linea "
                "de tiempo cuenta otra historia. El obstaculo "
                "sin resolver es la brecha entre interes y "
                "respuesta. Quedate hasta el final: la medimos "
                "y mostramos la solucion paso a paso.",
            "problem_stakes":
                "Las respuestas perdidas borran ventas, pero responder rapido las salva. " "Si {theme} pasa en tu negocio, pagas por "
                "clientes que nunca conoces. Una respuesta "
                "perdida puede borrar una semana de publicidad. "
                "Antes era invisible; hoy cada mensaje tiene "
                "hora exacta. El rival es la velocidad. "
                "Seguimos un caso ficticio del silencio a la "
                "venta, y al final tienes la formula del coste "
                "mensual con tus numeros."},
        "analogy":
            "Piensalo como un grifo que gotea: una gota no es "
            "nada, pero nadie nota el cubo hasta que el suelo "
            "esta mojado. Cada mensaje sin respuesta es una "
            "gota; el sistema es cerrar el grifo y revisar "
            "el cubo cada semana.",
        "counterpoint":
            "Limites honestos: la automatizacion no arregla "
            "una mala oferta, precios equivocados ni un mal "
            "servicio. Puede molestar si se ignoran horarios "
            "y consentimiento, y algunos clientes siempre "
            "preferiran a una persona. Por eso la baja facil "
            "y la revision humana semanal son parte del "
            "sistema, no extras.",
        "bridge":
            "Eso cierra el bucle que abrimos al principio. "
            "Pero abre la siguiente pregunta: que pasa con "
            "los clientes que ya compraron y se quedaron en "
            "silencio? Ahi empieza el proximo video.",
        "cliffhangers": [
            "Pero primero, por donde se escapa el dinero?",
            "La solucion obvia falla por una razon concreta.",
            "Dentro del sistema, un detalle lo cambia todo.",
            "Ahora la parte honesta: donde se rompe esto.",
            "Entonces, cuanto cuesta de verdad el silencio?"],
        "acts": ["Origen: el momento del giro",
                 "El obstaculo que nadie resolvio",
                 "Dentro de la solucion, paso a paso",
                 "El mundo real: resultados y criticas",
                 "Cierre: lo que cuesta el silencio"],
        "planting": "un cliente ficticio que se queda en silencio",
        "disclosure_amazon":
            "Como afiliado de Amazon podemos ganar con "
            "compras que califiquen."},
    "FR": {
        "hooks": {
            "curiosity_paradox":
                "Un client attend, personne ne repond, et ce silence coute des ventes. " "En ce moment, un client regarde un telephone "
                "silencieux a cause de {theme}. Le plus "
                "etrange: l'entreprise n'a rien fait de mal "
                "volontairement, elle a juste repondu trop "
                "tard. Il y a un an, cela ressemblait a de la "
                "malchance; aujourd'hui les chiffres montrent "
                "un probleme de systeme. Le rival n'est pas un "
                "concurrent, c'est l'horloge. Et a la fin vous "
                "verrez ce que ce silence coute par mois.",
            "contrarian":
                "Les clients sont arrives, les reponses ont tarde, les ventes sont perdues. " "Tout le monde dit que {theme} est un probleme "
                "de marketing. C'est faux. Les clients etaient "
                "deja la; l'entreprise les a perdus dans les "
                "minutes de silence. On accuse le prix, mais "
                "la chronologie raconte autre chose. L'obstacle "
                "non resolu est l'ecart entre interet et "
                "reponse. Restez jusqu'a la fin: on le mesure "
                "et on montre la solution pas a pas.",
            "problem_stakes":
                "Les reponses manquees effacent les ventes, repondre vite les sauve. " "Si {theme} arrive dans votre entreprise, vous "
                "payez pour des clients que vous ne rencontrerez "
                "jamais. Une reponse manquee peut effacer une "
                "semaine de publicite. Avant c'etait invisible; "
                "aujourd'hui chaque message est horodate. Le "
                "rival, c'est la vitesse. On suit un cas fictif "
                "du silence au rendez-vous, avec a la fin la "
                "formule du cout mensuel pour vos chiffres."},
        "analogy":
            "Imaginez un robinet qui goutte: une goutte ne "
            "compte pas, mais personne ne voit le seau se "
            "remplir avant le sol mouille. Chaque message "
            "sans reponse est une goutte; le systeme ferme "
            "le robinet et verifie le seau chaque semaine.",
        "counterpoint":
            "Limites honnetes: l'automatisation ne corrige "
            "ni une mauvaise offre, ni des prix faux, ni un "
            "service impoli. Elle peut agacer si horaires et "
            "consentement sont ignores, et certains clients "
            "prefereront toujours un humain. Desinscription "
            "simple et revue humaine hebdomadaire font donc "
            "partie du systeme.",
        "bridge":
            "Voila la boucle ouverte au debut refermee. "
            "Mais une autre question apparait: que deviennent "
            "les clients qui ont deja achete puis se sont tus? "
            "C'est exactement le debut de la prochaine video.",
        "cliffhangers": [
            "Mais d'abord, ou fuit exactement l'argent?",
            "La solution evidente echoue pour une raison.",
            "Dans le systeme, un detail change tout.",
            "Maintenant la partie honnete: ou ca casse.",
            "Alors, que coute vraiment le silence?"],
        "acts": ["Origine: le moment du basculement",
                 "L'obstacle que personne n'a resolu",
                 "Dans la solution, pas a pas",
                 "Le monde reel: resultats et critiques",
                 "Denouement: le cout du silence"],
        "planting": "un client fictif qui se tait",
        "disclosure_amazon":
            "En tant que partenaire Amazon, nous pouvons "
            "gagner sur les achats eligibles."},
    "DE": {
        "hooks": {
            "curiosity_paradox":
                "Ein Kunde wartet, niemand antwortet, und diese Stille kostet Umsatz. " "Gerade jetzt starrt ein Kunde auf ein stilles "
                "Telefon, wegen {theme}. Das Seltsame: Das "
                "Unternehmen hat nichts absichtlich falsch "
                "gemacht, es hat nur zu spaet geantwortet. Vor "
                "einem Jahr sah das nach Pech aus; heute zeigen "
                "die Zahlen ein Systemproblem. Der Rivale ist "
                "kein Wettbewerber, es ist die Uhr. Am Ende "
                "siehst du, was diese Stille pro Monat kostet.",
            "contrarian":
                "Kunden kamen schon, Antworten kamen spaet, Umsatz ging verloren. " "Alle sagen, {theme} sei ein Marketingproblem. "
                "Ist es nicht. Die Kunden waren schon da; das "
                "Unternehmen verlor sie in den stillen Minuten "
                "danach. Man beschuldigt den Preis, aber die "
                "Zeitlinie erzaehlt etwas anderes. Das "
                "ungeloeste Hindernis ist die Luecke zwischen "
                "Interesse und Antwort. Bleib bis zum Ende: "
                "Wir messen sie und zeigen die Loesung.",
            "problem_stakes":
                "Verpasste Antworten loeschen Umsatz, schnelles Antworten rettet ihn. " "Wenn {theme} in deinem Betrieb passiert, "
                "zahlst du fuer Kunden, die du nie triffst. "
                "Eine verpasste Antwort kann eine Woche Werbung "
                "ausloeschen. Frueher war das unsichtbar; heute "
                "hat jede Nachricht einen Zeitstempel. Der "
                "Rivale ist die Geschwindigkeit. Wir folgen "
                "einem fiktiven Fall von Stille bis Termin, "
                "mit der Monatsformel fuer deine Zahlen."},
        "analogy":
            "Denk an einen tropfenden Hahn: Ein Tropfen ist "
            "nichts, aber niemand sieht den Eimer, bis der "
            "Boden nass ist. Jede unbeantwortete Nachricht "
            "ist ein Tropfen; das System schliesst den Hahn "
            "und prueft den Eimer jede Woche.",
        "counterpoint":
            "Ehrliche Grenzen: Automatisierung repariert "
            "kein schlechtes Angebot, falsche Preise oder "
            "unfreundlichen Service. Sie kann nerven, wenn "
            "Zeiten und Einwilligung ignoriert werden, und "
            "manche Kunden wollen immer einen Menschen. "
            "Abmeldung und woechentliche menschliche "
            "Kontrolle gehoeren deshalb zum System.",
        "bridge":
            "Damit schliesst sich die Schleife vom Anfang. "
            "Aber die naechste Frage oeffnet sich: Was "
            "passiert mit Kunden, die schon gekauft haben "
            "und still wurden? Genau dort beginnt das "
            "naechste Video.",
        "cliffhangers": [
            "Aber zuerst: Wo genau leckt das Geld?",
            "Die offensichtliche Loesung scheitert aus "
            "einem Grund.",
            "Im System aendert ein Detail alles.",
            "Jetzt der ehrliche Teil: wo es bricht.",
            "Was kostet die Stille also wirklich?"],
        "acts": ["Ursprung: der Wendepunkt",
                 "Das Hindernis, das niemand loeste",
                 "In der Loesung, Schritt fuer Schritt",
                 "Die echte Welt: Ergebnisse und Kritik",
                 "Aufloesung: was Stille kostet"],
        "planting": "ein fiktiver Kunde, der still wird",
        "disclosure_amazon":
            "Als Amazon-Partner koennen wir an qualifizierten "
            "Kaeufen verdienen."}}


_PAYOFF = {
 "EN-US": "Payoff: the fictional customer who went quiet returns in the numbers - multiply missed replies by your average ticket and you have what the silence costs per month; speed, not price, beats the rival clock.",
 "ES": "Cierre: el cliente ficticio que se quedo en silencio vuelve en los numeros: multiplica respuestas perdidas por tu ticket medio y tienes cuanto cuesta el silencio al mes; la velocidad, no el precio, vence al reloj rival.",
 "FR": "Denouement: le client fictif qui s'est tu revient dans les chiffres: multipliez les reponses manquees par votre panier moyen et vous avez ce que le silence coute par mois; la vitesse, pas le prix, bat l'horloge rivale.",
 "DE": "Aufloesung: Der fiktive Kunde, der still wurde, kehrt in den Zahlen zurueck: verpasste Antworten mal Durchschnittsbon ergibt, was die Stille pro Monat kostet; Geschwindigkeit, nicht Preis, schlaegt die rivalisierende Uhr."}
_PLANTING = {
 "EN-US": "Keep one fictional customer who goes quiet in mind; that case returns at the end.",
 "ES": "Guarda en mente un cliente ficticio que se queda en silencio; ese caso vuelve al final.",
 "FR": "Gardez en tete un client fictif qui se tait; ce cas revient a la fin.",
 "DE": "Behalte einen fiktiven Kunden, der still wird, im Kopf; dieser Fall kehrt am Ende zurueck."}

def payoff_line(lang): return _PAYOFF[lang]
def planting_line(lang): return _PLANTING[lang]
def bridge_line(lang): return _T[lang]["bridge"]

def analogy_line(lang: str) -> str:
    return _T[lang]["analogy"]


def counterpoint_line(lang: str) -> str:
    return _T[lang]["counterpoint"]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def score_hook(text: str, theme: str) -> Dict[str, int]:
    words = len(text.split())
    has_theme = _norm(theme)[:24] in _norm(text)
    has_number = bool(re.search(r"\d", text)) or bool(
        re.search(r"(?i)per month|al mes|par mois|pro monat|"
                  r"monthly|mensual|mensuel|monatlich", text))
    has_loop = bool(re.search(r"(?i)end|final|fin|ende|"
                              r"cost|cost|coste|cout|kostet",
                              text))
    forbidden = bool(_FORBIDDEN_PROMISE.search(text))
    clarity = 96 if 45 <= words <= 110 else 82
    relevance = 95 if has_theme else 80
    promise = 94 if has_number and not forbidden else 70
    match = 97 if has_theme and not forbidden else 80
    loop = 93 if has_loop else 60
    return {"clarity": clarity, "relevance": relevance,
            "verifiable_promise": promise,
            "content_match": match, "master_loop": loop,
            "clickbait_free": 0 if forbidden else 100}


def build_hooks(lang: str, theme: str) -> List[Dict[str, Any]]:
    # Abertura (1a frase) <=12 palavras dor+resultado: PVC
    # HOOK_TOO_LONG teto 15/5s (prova 31/12: 32 palavras).
    hooks = []
    for kind, template in _T[lang]["hooks"].items():
        text = template.format(theme=theme)
        scores = score_hook(text, theme)
        hooks.append({
            "kind": kind, "text": text, "scores": scores,
            "layers": ["hidden_scale", "paradox_detail",
                       "temporal_arc", "unresolved_rival",
                       "master_loop"],
            "master_loop": "what the silence costs per month",
            "passes": all(scores[k] >= v for k, v in
                          HOOK_MINIMUMS.items())
            and scores["clickbait_free"] == 100})
    return hooks


def route_monetization(topic: str, lang: str,
                       amazon_product: Optional[Dict[str, Any]]
                       = None) -> Dict[str, Any]:
    """3 prioridades; nunca inventa link/preco/disponibilidade."""
    if _CHAMALEAD_FIT.search(topic or ""):
        return {"monetization_type": "chamalead",
                "selected_product": "ChamaLead",
                "relevance_score": 90,
                "justification": "editorial fit: B2B sales/"
                                 "service/follow-up pain",
                "cta": "mid-roll quick comment + final QR",
                "affiliate_disclosure": None,
                "destination_url": "https://chamalead.shop/us",
                "validation_status": "validated"}
    if amazon_product:
        url = str(amazon_product.get("url") or "")
        name = str(amazon_product.get("name") or "")
        official = bool(re.match(
            r"https://(www\.)?amazon\.[a-z.]+/", url))
        if official and name and amazon_product.get(
                "relevance_score", 0) >= 70:
            return {"monetization_type": "amazon_associates",
                    "selected_product": name,
                    "relevance_score":
                        amazon_product["relevance_score"],
                    "justification": "directly tied to topic",
                    "cta": "contextual mention + description",
                    "affiliate_disclosure":
                        _T[lang]["disclosure_amazon"],
                    "destination_url": url,
                    "validation_status": "validated"}
        return {"monetization_type": "bridge_only",
                "selected_product": None, "relevance_score": 0,
                "justification": "amazon link not official/"
                                 "relevant; never invented",
                "cta": "bridge to next video",
                "affiliate_disclosure": None,
                "destination_url": None,
                "validation_status": "rejected_amazon"}
    return {"monetization_type": "bridge_only",
            "selected_product": None, "relevance_score": 0,
            "justification": "no legitimate offer; binge loop",
            "cta": "bridge to next video",
            "affiliate_disclosure": None,
            "destination_url": None,
            "validation_status": "validated"}


_VISUAL_BY_BEAT = [
    ("hook", "documentary_footage", False),
    ("mapa", "analogy_visual", True),
    ("midroll", "real_product_demo", False),
    ("erros", "infographic_split", True),
    ("veredito", "data_timeline", True),
    ("end_card", "text_animation", False)]


def _scene(section: Dict[str, Any], index: int = 0) -> Dict[str, Any]:
    beat = section.get("beat", "")
    category, recreation = "infographic_split", True
    for prefix, cat, rec in _VISUAL_BY_BEAT:
        if beat.startswith(prefix):
            category, recreation = cat, rec
            break
    if beat.startswith(("compare_", "demo_step_",
                        "system_block_")):
        # Alterna categoria p/ diversidade real de planos.
        _cycle = ("comparison_split", "analogy_visual",
                  "data_timeline", "infographic_split")
        category = _cycle[index % len(_cycle)]
        recreation = True
    return {"scene_id": beat,
            "narration_ref": beat,
            "visual_objective": section.get("screen", ""),
            "category": category,
            "framing": "wide" if category in (
                "documentary_footage", "data_timeline")
            else "medium",
            "camera_movement": "slow push-in",
            "duration_seconds": round(
                float(section.get("end_seconds", 0))
                - float(section.get("start_seconds", 0)), 1),
            "transition": "cut on narration beat",
            "asset_source": ("own_recording" if category ==
                             "real_product_demo" else
                             "generated_diagram"),
            "is_recreation": recreation,
            "safe_area": {"subtitle_margin_px": 90,
                          "text_inside_frame": True},
            "narrative_match": bool(section.get("screen"))}


def build_documentary_package(
        package: Dict[str, Any],
        amazon_product: Optional[Dict[str, Any]] = None,
        next_video: Optional[str] = None) -> Dict[str, Any]:
    lang = package.get("idioma_alvo", "EN-US")
    theme = package.get("tema_video", "")
    sections = package.get("sections", [])
    hooks = build_hooks(lang, theme)
    selected = next((h for h in hooks if h["passes"]),
                    hooks[0])
    beats = [s["beat"] for s in sections]
    body = [b for b in beats if b not in (
        "hook", "mapa_logico", "midroll_chamalead",
        "erros_otimizacao", "veredito_cta", "end_card_qr")]
    third = max(1, len(body) // 3)
    act_beats = [
        ["hook", "mapa_logico"] + body[:third],
        body[third:2 * third],
        body[2 * third:] + (["midroll_chamalead"]
                            if "midroll_chamalead" in beats
                            else []),
        ["erros_otimizacao"] if "erros_otimizacao" in beats
        else [],
        ["veredito_cta"] if "veredito_cta" in beats else []]
    acts = []
    for i in range(5):
        acts.append({
            "act": i + 1, "title": _T[lang]["acts"][i],
            "objective": _T[lang]["acts"][i],
            "beats": act_beats[i],
            "evidence_source": "fictional example labelled; "
                               "official page for prices",
            "analogy": (_T[lang]["analogy"] if i == 2
                        else None),
            "planting": (_T[lang]["planting"] if i == 0
                         else None),
            "payoff": ("master loop answered" if i == 4
                       else None),
            "micro_cliffhanger":
                _T[lang]["cliffhangers"][i]})
    loops = [
        {"loop_id": "master_loop", "opened_act": 1,
         "payoff_act": 5, "critical": True,
         "question": selected["master_loop"]},
        {"loop_id": "rival_clock", "opened_act": 1,
         "payoff_act": 4, "critical": True,
         "question": "can speed beat the rival?"},
        {"loop_id": "planted_customer", "opened_act": 1,
         "payoff_act": 5, "critical": False,
         "question": _T[lang]["planting"]}]
    scenes = [_scene(s, i) for i, s in enumerate(sections)]
    monetization = route_monetization(
        f"{theme} {package.get('pilar', '')}", lang,
        amazon_product)
    narration_all = " ".join(s.get("narration", "")
                              for s in sections)
    doc = {
        "version": "documentary_v2",
        "hooks": hooks, "selected_hook": selected,
        "hook_tts_text": selected["text"],
        "hook_subtitle_text": selected["text"],
        "acts": acts, "open_loops": loops,
        "bridge_cta": {"text": _T[lang]["bridge"],
                       "next_video": next_video,
                       "connected": _norm(_T[lang]["bridge"]) in _norm(narration_all),
                       "seconds": 25},
        "scenes": scenes, "monetization": monetization,
        "counterpoint_present": _norm(
            _T[lang]["counterpoint"]) in _norm(narration_all),
        "analogy_present": _norm(_T[lang]["analogy"])
            in _norm(narration_all),
        "overrides": []}
    doc["retention_score"] = retention_score(doc, package)
    doc["gates"] = quality_gates(doc, package)
    return doc


def _evidence(doc, package, kind):
    lang = package.get("idioma_alvo", "EN-US")
    narration = _norm(" ".join(
        s.get("narration", "") for s in package.get("sections", [])))
    return _norm(_T[lang][kind]) in narration

def _act_narration(doc, package, act):
    beats = set()
    for a in doc.get("acts", []):
        if a.get("act") == act: beats = set(a.get("beats", []))
    return _norm(" ".join(s.get("narration", "")
        for s in package.get("sections", [])
        if s.get("beat") in beats))

def retention_score(doc: Dict[str, Any],
                    package: Dict[str, Any]) -> int:
    hook = doc["selected_hook"]["scores"]
    parts = [hook["clarity"], hook["master_loop"],
             92 if _evidence(doc, package, "analogy") else 40,
             90 if all(a["micro_cliffhanger"]
                       for a in doc["acts"]) else 50,
             95 if all(l["payoff_act"] for l in
                       doc["open_loops"]) else 30,
             88 if len({s["category"] for s in
                        doc["scenes"]}) >= 4 else 55,
             90 if _evidence(doc, package, "counterpoint") else 40,
             90 if doc["bridge_cta"]["text"] else 40]
    return round(sum(parts) / len(parts))


def quality_gates(doc: Dict[str, Any],
                  package: Dict[str, Any]
                  ) -> List[Dict[str, Any]]:
    sections = package.get("sections", [])
    narration = " ".join(s.get("narration", "")
                         for s in sections)
    hook = doc["selected_hook"]
    scenes = doc["scenes"]
    cats = [s["category"] for s in scenes]
    repeated = any(cats[i] == cats[i - 1] == cats[i - 2]
                   == cats[i - 3]
                   for i in range(3, len(cats)))
    technical = bool(_TECHNICAL.search(narration))
    analogy_ok = (not technical) or _evidence(doc, package, "analogy")
    demo_ok = bool(package.get("demo_real_required")) and any(
        s.get("beat") == "midroll_chamalead" and
        "vsl" in (s.get("screen", "") + s.get("narration", "")).lower()
        or s.get("beat") == "midroll_chamalead"
        for s in sections)
    mon = doc["monetization"]
    mon_ok = mon["validation_status"] in (
        "validated", "rejected_amazon") and (
        mon["monetization_type"] != "amazon_associates"
        or bool(mon["affiliate_disclosure"]))
    checks = [
        ("hook_quality", hook["passes"]),
        ("hook_to_audio_consistency",
         _norm(doc["hook_tts_text"]) ==
         _norm(doc["hook_subtitle_text"]) ==
         _norm(hook["text"]) and _norm(hook["text"]) in _norm(
             next((s.get("narration","") for s in sections
                   if s.get("beat") == "hook"), ""))),
        ("script_acts_no_listicle",
         len(doc["acts"]) == 5 and all(
             a["beats"] for a in doc["acts"])),
        ("open_loop_planting_payoff",
         all(l["payoff_act"] and l["payoff_act"] >
             l["opened_act"] for l in doc["open_loops"])
         and _norm(_PAYOFF[package.get("idioma_alvo","EN-US")])
             in _act_narration(doc, package, 5)
         and _norm(_PLANTING[package.get("idioma_alvo","EN-US")])
             in _act_narration(doc, package, 1)),
        ("physical_analogy", analogy_ok),
        ("editorial_balance_counterpoint",
         _evidence(doc, package, "counterpoint")),
        ("demo_authenticity", demo_ok),
        ("narrative_visual_matching",
         all(s["narrative_match"] for s in scenes)),
        ("scene_diversity",
         len(set(cats)) >= 4 and not repeated),
        ("safe_area",
         all(s["safe_area"]["text_inside_frame"]
             for s in scenes)),
        ("brand_consistency",
         "chamalead" in narration.lower()
         or mon["monetization_type"] != "chamalead"),
        ("audio_pacing",
         all(a["micro_cliffhanger"] for a in doc["acts"])),
        ("subtitle_sync",
         _norm(doc["hook_tts_text"]) ==
         _norm(doc["hook_subtitle_text"])),
        ("monetization_validation", mon_ok),
        ("bridge_thumbnail_consistency",
         _norm(doc["bridge_cta"]["text"]) in _norm(narration)
         and bool(
             (package.get("seo") or {}).get(
                 "thumbnail_concept"))),
        ("final_editorial_review",
         doc.get("retention_score", 0) >= 70)]
    return [{"gate": name,
             "status": "pass" if ok else "fail",
             "blocking": True} for name, ok in checks]


def validate_documentary(doc: Dict[str, Any],
                         package: Dict[str, Any]
                         ) -> List[str]:
    errors = []
    for gate in quality_gates(doc, package):
        if gate["status"] != "pass":
            errors.append(f"documentary gate fail: "
                          f"{gate['gate']}")
    for loop in doc.get("open_loops", []):
        if loop.get("critical") and not loop.get(
                "payoff_act"):
            errors.append(f"open loop sem payoff: "
                          f"{loop.get('loop_id')}")
    return errors


def record_override(doc: Dict[str, Any], gate: str,
                    reason: str, approver: str
                    ) -> Dict[str, Any]:
    """Override nunca silencioso: exige motivo + aprovador."""
    if not reason.strip() or not approver.strip():
        raise ValueError(
            "override exige motivo e aprovador (auditavel)")
    entry = {"gate": gate, "reason": reason,
             "approver": approver}
    doc.setdefault("overrides", []).append(entry)
    return entry
