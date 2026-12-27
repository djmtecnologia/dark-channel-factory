"""Arquiteto de Conteúdo + Monetização SaaS (spec Derik 26/12 23:42).

Gera o pacote completo de produção de vídeo longo (8-15 min) para
IA/automação B2B nos 4 mercados do Dark Channel Factory, sobre o
motor BoFu existente (``bofu_engine``), sem duplicá-lo:

- parâmetros: idioma EN-US/ES/FR/DE, pilar (tutorial_pratico 50% /
  comparativo_bofu 30% / sistema_completo 20%), ferramenta, tema/dor
  B2B e moeda USD/EUR;
- localização cultural, não tradução literal (ROI em EN, WhatsApp
  API+CRM+IA em ES, PME/faturas Brevo/Notion/Airtable em FR,
  GDPR/DSGVO/self-hosting em DE);
- retenção: hook 0:00-0:45 (problema em números + resultado na
  tela), mapa lógico 0:45-1:30 (gatilho -> IA -> ação), demo real
  1:30 até os últimos 2 min, erros/otimização e CTA blueprint;
- saída estruturada: SEO (3 títulos + thumb <=4 palavras), roteiro
  com timestamps e marcações [TELA:]/[CTA AFILIADO:], asset map
  (``demo-request.json``), descrição com capítulos/tags e comentário
  fixado;
- monetização: link só de ferramenta apresentada e configurada
  (Make real; stack Brevo/HubSpot/Semrush/ElevenLabs/Gamma/Reclaim
  fica ``pending`` sem link configurado — placeholder NUNCA entra
  em texto publicável, link/preço nunca inventados, disclosure
  sempre, preço só com fonte+data+região).

Demo real continua fail-closed: o pacote exige captura real da
ferramenta (dados fictícios); sem ela, render longo bloqueado pelos
gates existentes. Nada aqui publica, renderiza ou gasta quota.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:  # pacote ou execução direta
    from cloud_hub.bofu_engine import (
        _DISCLOSURE_DEFAULT, _FORBIDDEN, _clean,
        resolve_affiliate, validate_affiliate_link)
except ImportError:  # pragma: no cover
    from bofu_engine import (  # type: ignore
        _DISCLOSURE_DEFAULT, _FORBIDDEN, _clean,
        resolve_affiliate, validate_affiliate_link)

PILLARS = ("tutorial_pratico", "comparativo_bofu", "sistema_completo")
PILLAR_WEIGHTS = {"tutorial_pratico": 50, "comparativo_bofu": 30,
                  "sistema_completo": 20}
# Rotação determinística 5/3/2 a cada 10 vídeos (50/30/20).
_PILLAR_ROTATION = (
    "tutorial_pratico", "comparativo_bofu", "tutorial_pratico",
    "sistema_completo", "tutorial_pratico", "comparativo_bofu",
    "tutorial_pratico", "sistema_completo", "tutorial_pratico",
    "comparativo_bofu")
STACK_PRODUCTS = ("brevo", "hubspot", "semrush", "elevenlabs",
                  "gamma", "reclaim")
MIN_WORDS, MAX_WORDS = 1300, 2200
WORDS_PER_MINUTE = 150

LOCALES: Dict[str, Dict[str, Any]] = {
    "EN-US": {
        "region": "en-US", "currency": "USD", "symbol": "$",
        "focus": "ROI, scale, payroll saved and speed",
        "integrations": ["Google Sheets", "Slack", "HubSpot"],
        "example": "a US B2B services team",
        "pain_frame": "hours of payroll burned on copy-paste work",
    },
    "ES": {
        "region": "es-ES", "currency": "EUR", "symbol": "€",
        "focus": "WhatsApp API + CRM + IA, ventas conversacionales",
        "integrations": ["WhatsApp API", "CRM", "OpenAI/Claude"],
        "example": "un equipo comercial que vende por WhatsApp",
        "pain_frame": "clientes esperando respuesta en WhatsApp",
    },
    "FR": {
        "region": "fr-FR", "currency": "EUR", "symbol": "€",
        "focus": "productivité PME, administratif et facturation",
        "integrations": ["Brevo", "Notion", "Airtable"],
        "example": "une PME qui traite ses factures à la main",
        "pain_frame": "des heures d'administratif et de factures PDF",
    },
    "DE": {
        "region": "de-DE", "currency": "EUR", "symbol": "€",
        "focus": "DSGVO, Serverkontrolle, ERP- und E-Mail-Prozesse",
        "integrations": ["ERP", "E-Mail", "self-hosted n8n"],
        "example": "ein DACH-Team mit strengen Datenschutzregeln",
        "pain_frame": "manuelle ERP- und E-Mail-Prozesse ohne Kontrolle",
    },
}

# Textos localizados por seção. Slots: {tool} {theme} {example}
# {pain} {integrations} {currency} {symbol} {competitor}
_T: Dict[str, Dict[str, Any]] = {
    "EN-US": {
        "hook": [
            "Count last week honestly: how many hours did {example} "
            "lose to {theme}? Multiply those hours by what an hour "
            "of payroll costs you in {currency}, and that is the "
            "real price of doing this by hand, every single week.",
            "In the next minutes you will watch {tool} finish this "
            "exact job on screen, start to finish, with fictional "
            "data. No theory, no stock footage: the real workflow, "
            "the real output, and the one setting that quietly "
            "burns money if you leave it on.",
            "Stay until the optimization near the end, because that "
            "is where most teams waste operations and tokens "
            "without noticing. First, the map of what we are "
            "building."],
        "map": [
            "The whole system is three blocks. Block one, the "
            "trigger: something happens, a form, a message, a new "
            "row. Block two, the AI processing: it reads, "
            "classifies and decides with rules you control. Block "
            "three, the final action: the result lands where your "
            "team already works, for example {integrations}.",
            "Keep this map in mind, because every click in the demo "
            "belongs to one of these three blocks. If a step does "
            "not serve the trigger, the decision or the action, it "
            "does not belong in the workflow, and it probably costs "
            "you money."],
        "demo_intro": "Now the real screen. Watch the cursor, not "
                      "the hype: every module you see is the one "
                      "from the map.",
        "steps": [
            "create the scenario and name it after the outcome, "
            "not the tool",
            "add the trigger module and connect a fictional test "
            "source",
            "map the incoming fields one by one and check the "
            "sample data",
            "add the AI processing step with a short, explicit "
            "instruction",
            "add a filter so only the right cases continue",
            "connect the final action where the team receives "
            "the result",
            "run it once and read the output module by module",
            "check the execution log and fix the first warning "
            "you see"],
        "step_body": "Here we {step}. Notice what I do not do: I "
                     "do not accept defaults blindly. Every field "
                     "is checked against the fictional sample, "
                     "because in production this is where silent "
                     "errors are born. If your data looks "
                     "different, pause here and match the field "
                     "names before you continue; two minutes now "
                     "save an hour of debugging later, and they "
                     "protect your operations budget.",
        "compare_body": "Same job, both tools, same fictional "
                        "data. On {criterion}, {tool} behaves like "
                        "this on screen, and {competitor} behaves "
                        "like that. Judge by your bottleneck: "
                        "speed of setup, control, limits and what "
                        "each run really consumes. Check the "
                        "current price in {currency} on the "
                        "official page before deciding; plans and "
                        "limits change, and a screenshot price "
                        "from a video is not evidence.",
        "criteria": ["setup speed", "usability", "limits and "
                     "operations", "control and data handling",
                     "total cost in " "USD"],
        "system_body": "This block connects {integration} into "
                       "the flow. The rule is simple: data enters "
                       "once, the AI decides once, and the result "
                       "is written once, where the team already "
                       "looks. Every extra hop is latency, cost "
                       "and one more place to break at 2 a.m. "
                       "Watch the field mapping closely; that is "
                       "the contract between systems.",
        "errors": [
            "Three mistakes cost the most. First, leaving the "
            "scenario polling every minute when the job only "
            "needs hourly checks: that burns operations for "
            "nothing. Second, sending the whole document to the "
            "AI when a short excerpt answers the question: "
            "tokens are money. Third, no filter before the "
            "expensive step, so junk data pays full price.",
            "The advanced fix is boring and profitable: filter "
            "early, shorten the AI input, schedule honestly, and "
            "read the execution log once a week. That is how "
            "{example} keeps the automation cheaper than the "
            "manual work it replaced, in {currency}, month "
            "after month."],
        "cta": "If you want to build this without starting from "
               "a blank canvas, I left the ready blueprint and "
               "the free trial link in the description and in "
               "the pinned first comment. Build it with "
               "fictional data first, measure your own hours "
               "saved, and only then connect real work.",
        "verdict": "Verdict: worth it if {theme} repeats every "
                   "week; skip it if it happens twice a year. "
                   "Automate the bottleneck, not the hobby.",
        "titles": [
            "{tool} Tutorial {year}: Automate {theme} Step by Step",
            "{tool} vs {competitor} {year}: Real Cost, Limits "
            "and Verdict",
            "Stop Doing {theme} by Hand: {tool} Workflow That "
            "Pays for Itself"],
        "thumb": ["STOP MANUAL WORK", "REAL WORKFLOW", "SAVE "
                  "PAYROLL"],
        "blueprint": "Free blueprint + free trial",
        "tags": ["ai automation", "b2b automation", "workflow "
                 "tutorial", "saas"],
    },
    "ES": {
        "hook": [
            "Cuenta la semana pasada con honestidad: ¿cuántas "
            "horas perdió {example} con {theme}? Multiplica esas "
            "horas por lo que cuesta una hora de tu equipo y "
            "tendrás el precio real de hacerlo a mano, cada "
            "semana, mientras el cliente espera en WhatsApp.",
            "En los próximos minutos verás a {tool} terminar "
            "este trabajo en pantalla, de principio a fin, con "
            "datos ficticios: WhatsApp API, CRM e IA trabajando "
            "juntos. Sin teoría y sin vídeos de stock: el flujo "
            "real, el resultado real y el ajuste que quema "
            "dinero si lo dejas activado.",
            "Quédate hasta la optimización del final, porque "
            "ahí es donde la mayoría gasta operaciones y tokens "
            "sin darse cuenta. Primero, el mapa de lo que "
            "vamos a construir, paso a paso y sin prisa."],
        "map": [
            "Todo el sistema son tres bloques. Bloque uno, el "
            "disparador: llega un mensaje de WhatsApp, un "
            "formulario o una fila nueva. Bloque dos, el "
            "procesamiento con IA: lee, clasifica y decide con "
            "reglas que tú controlas. Bloque tres, la acción "
            "final: el resultado llega a {integrations}, donde "
            "tu equipo ya trabaja cada día.",
            "Guarda este mapa, porque cada clic de la demo "
            "pertenece a uno de estos tres bloques. Si un paso "
            "no sirve al disparador, a la decisión o a la "
            "acción, sobra en el flujo y probablemente te "
            "cuesta dinero cada mes."],
        "demo_intro": "Ahora la pantalla real. Sigue el cursor, "
                      "no el humo: cada módulo es el del mapa.",
        "steps": [
            "crear el escenario y nombrarlo por el resultado, "
            "no por la herramienta",
            "añadir el módulo disparador con una fuente de "
            "prueba ficticia",
            "mapear los campos entrantes uno a uno y revisar "
            "el dato de ejemplo",
            "añadir el paso de IA con una instrucción corta y "
            "explícita",
            "poner un filtro para que solo continúen los casos "
            "correctos",
            "conectar la acción final donde el equipo recibe "
            "el resultado",
            "ejecutarlo una vez y leer la salida módulo a "
            "módulo",
            "revisar el registro de ejecución y corregir el "
            "primer aviso"],
        "step_body": "Aquí toca {step}. Fíjate en lo que no "
                     "hago: no acepto los valores por defecto a "
                     "ciegas. Cada campo se comprueba contra el "
                     "ejemplo ficticio, porque en producción ahí "
                     "nacen los errores silenciosos. Si tus "
                     "datos se ven distintos, pausa aquí y ajusta "
                     "los nombres de campo antes de seguir; dos "
                     "minutos ahora ahorran una hora de "
                     "depuración y protegen tu presupuesto de "
                     "operaciones.",
        "compare_body": "Mismo trabajo, ambas herramientas, "
                        "mismos datos ficticios. En {criterion}, "
                        "{tool} se comporta así en pantalla y "
                        "{competitor} se comporta asá. Decide por "
                        "tu cuello de botella: rapidez de "
                        "montaje, control, límites y lo que "
                        "consume cada ejecución. Comprueba el "
                        "precio actual en {currency} en la página "
                        "oficial antes de decidir; los planes "
                        "cambian y un precio en un vídeo no es "
                        "una prueba.",
        "criteria": ["rapidez de montaje", "facilidad de uso",
                     "límites y operaciones", "control y datos",
                     "coste total en euros"],
        "system_body": "Este bloque conecta {integration} al "
                       "flujo. La regla es simple: el dato entra "
                       "una vez, la IA decide una vez y el "
                       "resultado se escribe una vez, donde el "
                       "equipo ya mira. Cada salto extra es "
                       "espera, coste y un sitio más donde "
                       "romperse de madrugada. Mira bien el "
                       "mapeo de campos: ese es el contrato "
                       "entre sistemas.",
        "errors": [
            "Tres errores cuestan más que el resto. Primero, "
            "dejar el escenario consultando cada minuto cuando "
            "basta cada hora: quema operaciones para nada. "
            "Segundo, enviar el documento entero a la IA "
            "cuando un extracto corto responde la pregunta: "
            "los tokens son dinero. Tercero, no filtrar antes "
            "del paso caro, así la basura paga precio completo.",
            "La corrección avanzada es aburrida y rentable: "
            "filtra pronto, acorta la entrada de la IA, "
            "programa con honestidad y lee el registro una vez "
            "por semana. Así {example} mantiene la "
            "automatización más barata que el trabajo manual "
            "que sustituyó, mes tras mes."],
        "cta": "Si quieres construir esto sin empezar desde "
               "una pantalla en blanco, te dejé el blueprint "
               "listo y el enlace de prueba gratuita en la "
               "descripción y en el primer comentario fijado. "
               "Móntalo primero con datos ficticios, mide tus "
               "horas ahorradas y solo después conecta el "
               "trabajo real.",
        "verdict": "Veredicto: merece la pena si {theme} se "
                   "repite cada semana; evítalo si pasa dos "
                   "veces al año. Automatiza el cuello de "
                   "botella, no el capricho.",
        "titles": [
            "Tutorial {tool} {year}: automatiza {theme} paso "
            "a paso",
            "{tool} vs {competitor} {year}: coste real, "
            "límites y veredicto",
            "Deja de hacer {theme} a mano: flujo con {tool} "
            "y WhatsApp"],
        "thumb": ["DEJA LO MANUAL", "FLUJO REAL", "WHATSAPP "
                  "AUTOMÁTICO"],
        "blueprint": "Blueprint gratis + prueba gratuita",
        "tags": ["automatización ia", "whatsapp api", "crm",
                 "tutorial"],
    },
    "FR": {
        "hook": [
            "Comptez la semaine dernière honnêtement : combien "
            "d'heures {example} a-t-elle perdues sur {theme} ? "
            "Multipliez ces heures par le coût horaire de "
            "votre équipe en {currency} : c'est le prix réel "
            "du travail manuel, chaque semaine, factures PDF "
            "comprises.",
            "Dans les prochaines minutes, vous verrez {tool} "
            "terminer ce travail à l'écran, du début à la "
            "fin, avec des données fictives. Pas de théorie, "
            "pas de banque d'images : le flux réel, le "
            "résultat réel et le réglage qui brûle de l'argent "
            "si vous le laissez actif.",
            "Restez jusqu'à l'optimisation de la fin, car "
            "c'est là que la plupart des PME gaspillent "
            "opérations et tokens sans le voir. D'abord, la "
            "carte de ce que nous construisons ensemble."],
        "map": [
            "Tout le système tient en trois blocs. Bloc un, le "
            "déclencheur : une facture arrive, un formulaire, "
            "une nouvelle ligne. Bloc deux, le traitement IA : "
            "il lit, classe et décide selon vos règles. Bloc "
            "trois, l'action finale : le résultat arrive dans "
            "{integrations}, là où votre équipe travaille "
            "déjà chaque jour.",
            "Gardez cette carte en tête, car chaque clic de la "
            "démo appartient à l'un de ces trois blocs. Si une "
            "étape ne sert ni le déclencheur, ni la décision, "
            "ni l'action, elle n'a rien à faire dans le flux "
            "et elle vous coûte probablement de l'argent."],
        "demo_intro": "Maintenant l'écran réel. Suivez le "
                      "curseur, pas le marketing : chaque module "
                      "vient de la carte.",
        "steps": [
            "créer le scénario et le nommer par le résultat, "
            "pas par l'outil",
            "ajouter le module déclencheur avec une source de "
            "test fictive",
            "mapper les champs entrants un par un et vérifier "
            "l'exemple",
            "ajouter l'étape IA avec une instruction courte et "
            "explicite",
            "poser un filtre pour ne laisser passer que les "
            "bons cas",
            "brancher l'action finale là où l'équipe reçoit "
            "le résultat",
            "lancer une fois et lire la sortie module par "
            "module",
            "lire le journal d'exécution et corriger le "
            "premier avertissement"],
        "step_body": "Ici, il faut {step}. Remarquez ce que je "
                     "ne fais pas : je n'accepte pas les valeurs "
                     "par défaut les yeux fermés. Chaque champ "
                     "est vérifié contre l'exemple fictif, car "
                     "en production c'est là que naissent les "
                     "erreurs silencieuses. Si vos données "
                     "diffèrent, mettez pause ici et alignez les "
                     "noms de champs avant de continuer ; deux "
                     "minutes maintenant évitent une heure de "
                     "débogage et protègent votre budget "
                     "d'opérations.",
        "compare_body": "Même travail, les deux outils, mêmes "
                        "données fictives. Sur {criterion}, "
                        "{tool} se comporte ainsi à l'écran et "
                        "{competitor} autrement. Choisissez "
                        "selon votre goulot : rapidité "
                        "d'installation, contrôle, limites et "
                        "consommation réelle de chaque "
                        "exécution. Vérifiez le prix actuel en "
                        "{currency} sur la page officielle avant "
                        "de décider ; les offres changent et un "
                        "prix dans une vidéo n'est pas une "
                        "preuve.",
        "criteria": ["rapidité d'installation", "facilité "
                     "d'usage", "limites et opérations",
                     "contrôle et données", "coût total en "
                     "euros"],
        "system_body": "Ce bloc branche {integration} dans le "
                       "flux. La règle est simple : la donnée "
                       "entre une fois, l'IA décide une fois et "
                       "le résultat s'écrit une fois, là où "
                       "l'équipe regarde déjà. Chaque saut en "
                       "plus, c'est de l'attente, du coût et un "
                       "endroit de plus où casser la nuit. "
                       "Regardez bien le mapping des champs : "
                       "c'est le contrat entre les systèmes.",
        "errors": [
            "Trois erreurs coûtent le plus. D'abord laisser "
            "le scénario interroger chaque minute quand une "
            "fois par heure suffit : cela brûle des "
            "opérations pour rien. Ensuite envoyer tout le "
            "document à l'IA quand un extrait court répond à "
            "la question : les tokens, c'est de l'argent. "
            "Enfin, aucun filtre avant l'étape coûteuse, donc "
            "les données inutiles paient plein tarif.",
            "La correction avancée est ennuyeuse et rentable : "
            "filtrer tôt, raccourcir l'entrée IA, planifier "
            "honnêtement et lire le journal une fois par "
            "semaine. C'est ainsi que {example} garde "
            "l'automatisation moins chère que le travail "
            "manuel remplacé, en {currency}, mois après mois."],
        "cta": "Si vous voulez construire cela sans partir "
               "d'un écran vide, je vous ai laissé le blueprint "
               "prêt et le lien d'essai gratuit dans la "
               "description et le premier commentaire épinglé. "
               "Montez-le d'abord avec des données fictives, "
               "mesurez vos heures gagnées, puis branchez le "
               "travail réel.",
        "verdict": "Verdict : ça vaut le coup si {theme} "
                   "revient chaque semaine ; à éviter si c'est "
                   "deux fois par an. Automatisez le goulot, "
                   "pas le passe-temps.",
        "titles": [
            "Tutoriel {tool} {year} : automatiser {theme} "
            "pas à pas",
            "{tool} vs {competitor} {year} : coût réel, "
            "limites et verdict",
            "Arrêtez {theme} à la main : le flux {tool} pour "
            "PME"],
        "thumb": ["STOP MANUEL", "FLUX RÉEL", "PME "
                  "AUTOMATISÉE"],
        "blueprint": "Blueprint gratuit + essai gratuit",
        "tags": ["automatisation ia", "pme", "facturation",
                 "tutoriel"],
    },
    "DE": {
        "hook": [
            "Zähle die letzte Woche ehrlich: Wie viele Stunden "
            "hat {example} mit {theme} verloren? Multipliziere "
            "diese Stunden mit den Kosten einer Arbeitsstunde "
            "in {currency} — das ist der echte Preis der "
            "Handarbeit, jede Woche, inklusive E-Mail- und "
            "ERP-Chaos.",
            "In den nächsten Minuten siehst du, wie {tool} "
            "diese Aufgabe auf dem Bildschirm erledigt, von "
            "Anfang bis Ende, mit fiktiven Daten. Keine "
            "Theorie, kein Stockmaterial: der echte Ablauf, "
            "das echte Ergebnis und die Einstellung, die Geld "
            "verbrennt, wenn sie an bleibt.",
            "Bleib bis zur Optimierung am Ende, denn dort "
            "verschwenden die meisten Teams Operationen und "
            "Tokens, ohne es zu merken. Zuerst die Karte von "
            "dem, was wir bauen, inklusive DSGVO-Blick."],
        "map": [
            "Das ganze System sind drei Blöcke. Block eins, "
            "der Auslöser: eine E-Mail, ein Formular, eine "
            "neue Zeile im ERP. Block zwei, die "
            "KI-Verarbeitung: Sie liest, klassifiziert und "
            "entscheidet nach deinen Regeln. Block drei, die "
            "finale Aktion: Das Ergebnis landet in "
            "{integrations}, dort, wo dein Team schon "
            "arbeitet — bei n8n auf Wunsch self-hosted und "
            "unter deiner Serverkontrolle.",
            "Behalte diese Karte im Kopf, denn jeder Klick in "
            "der Demo gehört zu einem dieser drei Blöcke. Wenn "
            "ein Schritt weder Auslöser, Entscheidung noch "
            "Aktion dient, gehört er nicht in den Ablauf und "
            "kostet dich wahrscheinlich Geld."],
        "demo_intro": "Jetzt der echte Bildschirm. Folge dem "
                      "Cursor, nicht dem Marketing: Jedes Modul "
                      "stammt aus der Karte.",
        "steps": [
            "das Szenario erstellen und nach dem Ergebnis "
            "benennen, nicht nach dem Tool",
            "das Auslöser-Modul mit einer fiktiven Testquelle "
            "verbinden",
            "die eingehenden Felder einzeln zuordnen und das "
            "Beispiel prüfen",
            "den KI-Schritt mit einer kurzen, klaren "
            "Anweisung hinzufügen",
            "einen Filter setzen, damit nur die richtigen "
            "Fälle weiterlaufen",
            "die finale Aktion dort verbinden, wo das Team "
            "das Ergebnis erhält",
            "einmal ausführen und die Ausgabe Modul für Modul "
            "lesen",
            "das Ausführungsprotokoll prüfen und die erste "
            "Warnung beheben"],
        "step_body": "Hier gilt es, {step}. Beachte, was ich "
                     "nicht tue: Ich akzeptiere keine "
                     "Standardeinstellungen blind. Jedes Feld "
                     "wird gegen das fiktive Beispiel geprüft, "
                     "denn in der Produktion entstehen dort die "
                     "stillen Fehler. Wenn deine Daten anders "
                     "aussehen, pausiere hier und gleiche die "
                     "Feldnamen ab, bevor du weitergehst; zwei "
                     "Minuten jetzt sparen eine Stunde "
                     "Fehlersuche und schützen dein "
                     "Operationsbudget sowie deine DSGVO-"
                     "Dokumentation.",
        "compare_body": "Gleiche Aufgabe, beide Tools, gleiche "
                        "fiktive Daten. Bei {criterion} verhält "
                        "sich {tool} auf dem Bildschirm so und "
                        "{competitor} anders. Entscheide nach "
                        "deinem Engpass: Einrichtungstempo, "
                        "Kontrolle, Grenzen und echter Verbrauch "
                        "pro Lauf. Prüfe den aktuellen Preis in "
                        "{currency} auf der offiziellen Seite "
                        "vor der Entscheidung; Pläne ändern sich "
                        "und ein Preis in einem Video ist kein "
                        "Beleg.",
        "criteria": ["Einrichtungstempo", "Bedienung",
                     "Grenzen und Operationen", "Kontrolle und "
                     "DSGVO", "Gesamtkosten in Euro"],
        "system_body": "Dieser Block verbindet {integration} "
                       "mit dem Ablauf. Die Regel ist einfach: "
                       "Daten kommen einmal herein, die KI "
                       "entscheidet einmal und das Ergebnis wird "
                       "einmal geschrieben, dort, wo das Team "
                       "schon hinschaut. Jeder zusätzliche "
                       "Sprung ist Wartezeit, Kosten und eine "
                       "weitere Stelle, die nachts bricht. "
                       "Achte auf die Feldzuordnung; das ist der "
                       "Vertrag zwischen den Systemen.",
        "errors": [
            "Drei Fehler kosten am meisten. Erstens das "
            "Szenario jede Minute abfragen lassen, wenn "
            "stündlich reicht: Das verbrennt Operationen für "
            "nichts. Zweitens das ganze Dokument an die KI "
            "schicken, wenn ein kurzer Auszug die Frage "
            "beantwortet: Tokens sind Geld. Drittens kein "
            "Filter vor dem teuren Schritt, also zahlen "
            "Mülldaten den vollen Preis.",
            "Die fortgeschrittene Korrektur ist langweilig "
            "und profitabel: früh filtern, KI-Eingabe kürzen, "
            "ehrlich planen und das Protokoll einmal pro "
            "Woche lesen. So bleibt die Automatisierung für "
            "{example} günstiger als die Handarbeit, die sie "
            "ersetzt hat, in {currency}, Monat für Monat."],
        "cta": "Wenn du das bauen willst, ohne bei einer "
               "leeren Leinwand zu starten, habe ich die "
               "fertige Blueprint und den Link zum kostenlosen "
               "Test in der Beschreibung und im angepinnten "
               "ersten Kommentar hinterlassen. Baue es zuerst "
               "mit fiktiven Daten, miss deine gesparten "
               "Stunden und verbinde erst dann echte Arbeit.",
        "verdict": "Fazit: Es lohnt sich, wenn {theme} jede "
                   "Woche wiederkommt; überspringe es, wenn es "
                   "zweimal im Jahr passiert. Automatisiere den "
                   "Engpass, nicht das Hobby.",
        "titles": [
            "{tool} Tutorial {year}: {theme} Schritt für "
            "Schritt automatisieren",
            "{tool} vs {competitor} {year}: echte Kosten, "
            "Grenzen, Fazit",
            "{theme} nicht mehr von Hand: {tool}-Ablauf mit "
            "DSGVO-Blick"],
        "thumb": ["STOP HANDARBEIT", "ECHTER ABLAUF", "DSGVO "
                  "SICHER"],
        "blueprint": "Kostenlose Blueprint + kostenloser Test",
        "tags": ["ki automatisierung", "dsgvo", "erp",
                 "tutorial"],
    },
}


def choose_pillar(index: int) -> str:
    """Pilar pela rotação 50/30/20 (índice do vídeo no canal)."""
    return _PILLAR_ROTATION[int(index) % len(_PILLAR_ROTATION)]


def _fmt_ts(seconds: float) -> str:
    total = int(round(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _words(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def _price_sentence(evidence: Optional[Dict[str, Any]],
                    locale: Dict[str, Any], fallback: str) -> str:
    """Preço só com fonte+data+região conferindo; senão condicional."""
    ev = evidence or {}
    amount = _clean(ev.get("amount"), 40)
    source = str(ev.get("source") or "").strip()[:200]
    checked = _clean(ev.get("checked_at"), 20)
    region = _clean(ev.get("region"), 20)
    try:
        checked_date = date.fromisoformat(checked)
    except ValueError:
        checked_date = None
    if (amount and re.fullmatch(r"[0-9][0-9., ]{0,20}", amount)
            and source.startswith("https://") and checked_date
            and checked_date <= date.today()
            and region == locale["region"]):
        return (f"{amount} {locale['currency']} ({source}, "
                f"{checked}, {region}).")
    return fallback


def build_content_package(
        *, idioma_alvo: str, pilar: str, ferramenta_foco: str,
        tema_video: str, config: Dict[str, Any],
        competitor: Optional[str] = None,
        affiliate_product: Optional[str] = None,
        stack_presented: Sequence[str] = (),
        price_evidence: Optional[Dict[str, Any]] = None,
        year: Optional[int] = None,
        target_words: int = 1600) -> Dict[str, Any]:
    """Pacote completo de produção (dry-run; não publica/renderiza)."""
    if idioma_alvo not in LOCALES:
        raise ValueError(f"idioma_alvo invalido: {idioma_alvo}")
    if pilar not in PILLARS:
        raise ValueError(f"pilar invalido: {pilar}")
    locale = LOCALES[idioma_alvo]
    region = locale["region"]
    tool = _clean(ferramenta_foco, 60)
    theme = _clean(tema_video, 120)
    if not tool or not theme:
        raise ValueError("ferramenta_foco e tema_video obrigatorios")
    rival = _clean(competitor, 60) or (
        "n8n" if tool.lower().startswith("make") else "Make")
    if pilar == "comparativo_bofu" and rival.lower() == tool.lower():
        raise ValueError("comparativo exige concorrente diferente")
    year = int(year or date.today().year)
    slots = {"tool": tool, "theme": theme, "competitor": rival,
             "example": locale["example"], "pain": locale["pain_frame"],
             "integrations": ", ".join(locale["integrations"]),
             "currency": locale["currency"],
             "symbol": locale["symbol"]}
    t = _T[idioma_alvo]

    def fill(text: str, **extra: str) -> str:
        return text.format(**{**slots, **extra})

    # --- roteiro por seção -------------------------------------------
    sections: List[Dict[str, Any]] = []

    def add(beat: str, narration: str, screen: str,
            cta: bool = False) -> None:
        sections.append({"beat": beat, "narration": narration,
                         "screen": screen, "cta_affiliate": cta})

    add("hook", " ".join(fill(s) for s in t["hook"]),
        f"{tool} workflow finishing {theme}; result first, "
        "zoom on output module")
    add("mapa_logico", " ".join(fill(s) for s in t["map"]),
        "Excalidraw-style diagram: trigger -> AI -> action, "
        "three blocks only")
    demo_beats: List[str] = []
    if pilar == "tutorial_pratico":
        for i, step in enumerate(t["steps"], 1):
            beat = f"demo_step_{i}"
            demo_beats.append(beat)
            add(beat, fill(t["demo_intro"]) + " " +
                fill(t["step_body"], step=step) if i == 1 else
                fill(t["step_body"], step=step),
                f"{tool} screen: {step}; smooth zoom on the "
                "module being configured")
    elif pilar == "comparativo_bofu":
        for i, criterion in enumerate(t["criteria"], 1):
            beat = f"compare_{i}"
            demo_beats.append(beat)
            add(beat, fill(t["compare_body"], criterion=criterion),
                f"split screen {tool} vs {rival}: {criterion}, "
                "same fictional data both sides")
    else:
        for i, integration in enumerate(locale["integrations"], 1):
            beat = f"system_block_{i}"
            demo_beats.append(beat)
            add(beat, fill(t["system_body"],
                           integration=integration),
                f"{tool} canvas connecting {integration}; zoom "
                "on field mapping")
        for i, step in enumerate(t["steps"][:4], 1):
            beat = f"demo_step_{i}"
            demo_beats.append(beat)
            add(beat, fill(t["step_body"], step=step),
                f"{tool} screen: {step}; smooth zoom on module")
    price_fallback = {
        "EN-US": "Check the current price in USD on the official "
                 "page; plans and limits change.",
        "ES": "Comprueba el precio actual en la página oficial; "
              "los planes y límites cambian.",
        "FR": "Vérifiez le prix actuel sur la page officielle ; "
              "les offres et limites changent.",
        "DE": "Prüfe den aktuellen Preis auf der offiziellen "
              "Seite; Pläne und Grenzen ändern sich."}[idioma_alvo]
    add("erros_otimizacao",
        " ".join(fill(s) for s in t["errors"]) + " " +
        _price_sentence(price_evidence, locale, price_fallback),
        f"{tool} execution log and schedule settings; highlight "
        "polling interval and filter position")
    add("veredito_cta", fill(t["verdict"]) + " " + fill(t["cta"]),
        f"{tool} finished workflow running once; blueprint "
        "cover beside the canvas", cta=True)

    # Expande demo (detalhe real, sem B-roll) até a faixa alvo.
    total = sum(_words(s["narration"]) for s in sections)
    target = max(MIN_WORDS, min(MAX_WORDS, int(target_words)))
    extra_templates = {
        "EN-US": "Pause on this module for a second. The field "
                 "you see highlighted is the contract with the "
                 "next block: if it arrives empty, the workflow "
                 "must stop loudly instead of guessing. That "
                 "single habit separates a demo from a system "
                 "a B2B team can trust on Monday morning.",
        "ES": "Pausa un segundo en este módulo. El campo "
              "resaltado es el contrato con el bloque siguiente: "
              "si llega vacío, el flujo debe parar con un aviso "
              "claro en vez de adivinar. Ese hábito separa una "
              "demo de un sistema en el que un equipo comercial "
              "puede confiar el lunes por la mañana.",
        "FR": "Pause d'une seconde sur ce module. Le champ en "
              "surbrillance est le contrat avec le bloc suivant : "
              "s'il arrive vide, le flux doit s'arrêter avec une "
              "alerte claire au lieu de deviner. Cette habitude "
              "sépare une démo d'un système auquel une PME peut "
              "faire confiance le lundi matin.",
        "DE": "Halte eine Sekunde bei diesem Modul an. Das "
              "markierte Feld ist der Vertrag mit dem nächsten "
              "Block: Kommt es leer an, muss der Ablauf laut "
              "stoppen statt zu raten. Diese eine Gewohnheit "
              "trennt eine Demo von einem System, dem ein Team "
              "am Montagmorgen vertrauen kann."}
    idx = 0
    while total < target and demo_beats:
        beat = demo_beats[idx % len(demo_beats)]
        section = next(s for s in sections if s["beat"] == beat)
        addition = extra_templates[idioma_alvo]
        if total + _words(addition) > MAX_WORDS:
            break
        section["narration"] += " " + addition
        total += _words(addition)
        idx += 1
        if idx > 40:
            break

    # --- timestamps: hook 0-45, mapa 45-90, demo até -2min ---------
    duration = total / WORDS_PER_MINUTE * 60
    duration = max(8 * 60, min(15 * 60, duration))
    demo_sections = [s for s in sections
                     if s["beat"] not in ("hook", "mapa_logico",
                                          "erros_otimizacao",
                                          "veredito_cta")]
    demo_words = sum(_words(s["narration"]) for s in demo_sections)
    cursor = 0.0
    for s in sections:
        if s["beat"] == "hook":
            start, end = 0.0, 45.0
        elif s["beat"] == "mapa_logico":
            start, end = 45.0, 90.0
        elif s in demo_sections:
            span = (duration - 90 - 120) * (
                _words(s["narration"]) / max(1, demo_words))
            start, end = cursor, cursor + span
        elif s["beat"] == "erros_otimizacao":
            start, end = duration - 120, duration - 30
        else:
            start, end = duration - 30, duration
        s["start_seconds"] = round(start, 1)
        s["end_seconds"] = round(end, 1)
        s["timestamp"] = _fmt_ts(start)
        cursor = end if s["beat"] not in ("hook",) else 45.0
        if s["beat"] == "mapa_logico":
            cursor = 90.0
    script_lines = []
    for s in sections:
        script_lines.append(f"[{s['timestamp']}] {s['beat']}")
        script_lines.append(f"[TELA: {s['screen']}]")
        if s["cta_affiliate"]:
            script_lines.append("[CTA AFILIADO: blueprint + "
                                "teste gratuito, descrição e "
                                "comentário fixado]")
        script_lines.append(s["narration"])
    roteiro = "\n".join(script_lines)

    # --- monetização --------------------------------------------------
    presented = [tool.lower().replace(".com", "").strip()]
    for key in stack_presented:
        k = str(key).strip().lower()
        if k and k not in presented:
            presented.append(k)
    affiliate_key = (affiliate_product or presented[0]).lower()
    affiliate = resolve_affiliate(config, affiliate_key, region,
                                  presented)
    stack_status: Dict[str, Any] = {}
    for key in STACK_PRODUCTS:
        stack_status[key] = resolve_affiliate(
            config, key, region, presented)
    disclosure = _DISCLOSURE_DEFAULT[region]
    titles = [fill(x, year=str(year)) for x in t["titles"]]
    thumb_words = t["thumb"][0]
    seo = {"titles": titles,
           "thumbnail_concept": {
               "text": thumb_words,
               "word_count": _words(thumb_words),
               "visual": f"{tool} canvas with finished workflow "
                         "and shocked-but-honest result panel; "
                         "original artwork, no copied face/logo"}}
    asset_map = {
        "format": "demo-request.json", "tool": tool,
        "demo_real_required": True, "fail_closed": True,
        "fictional_data_only": True,
        "assets": [
            {"id": s["beat"], "type": "screen_capture",
             "description": s["screen"], "required": True,
             "source": "own_recording"}
            for s in sections if s["beat"] != "mapa_logico"] + [
            {"id": "mapa_logico", "type": "diagram",
             "description": "trigger -> AI -> action, "
                            "Excalidraw style",
             "required": True, "source": "generated_diagram"}]}
    chapters = [f"{s['timestamp']} {s['beat']}" for s in sections]
    desc_lines = [f"{t['blueprint']}: {theme} with {tool}."]
    if affiliate["status"] == "configured" and affiliate["url"]:
        desc_lines.append(f"{affiliate['product_name']}: "
                          f"{affiliate['url']}")
        desc_lines.append(disclosure)
    else:
        desc_lines.append(titles[0])
        desc_lines.append(fill(t["verdict"]))
    for key in STACK_PRODUCTS:
        st = stack_status[key]
        if st["status"] == "configured" and st["url"]:
            desc_lines.append(f"{st['product_name']}: {st['url']}")
    description = "\n".join(
        desc_lines + [""] + chapters + ["",
                                        " ".join("#" + tag.replace(
                                            " ", "")
                                            for tag in t["tags"])])
    pinned = None
    if affiliate["status"] == "configured" and affiliate["url"]:
        pinned = (f"{t['blueprint']}: {affiliate['url']} — "
                  f"{disclosure}")
    package = {
        "idioma_alvo": idioma_alvo, "region": region,
        "pilar": pilar, "pilar_weights": PILLAR_WEIGHTS,
        "ferramenta_foco": tool, "tema_video": theme,
        "moeda": locale["currency"], "cultural_focus":
            locale["focus"], "integrations": locale["integrations"],
        "seo": seo, "roteiro": roteiro, "sections": sections,
        "word_count": total,
        "estimated_duration_seconds": round(duration),
        "asset_map": asset_map, "description": description,
        "pinned_comment": pinned, "affiliate": affiliate,
        "stack_status": stack_status,
        "demo_real_required": True, "publishes": False,
        "upload_enabled": False}
    errors = validate_content_package(package)
    if errors:
        raise ValueError("; ".join(errors))
    return package


def validate_content_package(package: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    if not MIN_WORDS <= package.get("word_count", 0) <= MAX_WORDS:
        errors.append("roteiro fora de 1300-2200 palavras")
    beats = [s["beat"] for s in package.get("sections", [])]
    if beats[:2] != ["hook", "mapa_logico"]:
        errors.append("estrutura deve abrir hook -> mapa_logico")
    if "erros_otimizacao" not in beats or \
            beats[-1] != "veredito_cta":
        errors.append("estrutura sem erros/otimizacao + CTA final")
    thumb = (package.get("seo") or {}).get("thumbnail_concept") or {}
    if thumb.get("word_count", 99) > 4:
        errors.append("thumbnail acima de 4 palavras")
    if len((package.get("seo") or {}).get("titles") or []) != 3:
        errors.append("SEO exige 3 titulos")
    publishable = " ".join([
        package.get("roteiro", ""), package.get("description", ""),
        package.get("pinned_comment") or ""])
    if re.search(r"(?i)SEU[_-]?LINK|YOUR[_-]?LINK|"
                 r"\{link_|example\.|localhost|change[_-]?me|"
                 r"insert[_-]?link", publishable):
        errors.append("placeholder em texto publicavel")
    if _FORBIDDEN.search(publishable):
        errors.append("promessa proibida no pacote")
    affiliate = package.get("affiliate") or {}
    if affiliate.get("url") and validate_affiliate_link(
            affiliate["url"]):
        errors.append("link de afiliado invalido/placeholder")
    for key, st in (package.get("stack_status") or {}).items():
        if st.get("url") and validate_affiliate_link(st["url"]):
            errors.append(f"link stack invalido: {key}")
    if not package.get("demo_real_required"):
        errors.append("demo real fail-closed obrigatoria")
    return errors


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pacote Arquiteto de Conteudo (dry-run)")
    parser.add_argument("--idioma", choices=sorted(LOCALES),
                        default="EN-US")
    parser.add_argument("--pilar", choices=PILLARS,
                        default="tutorial_pratico")
    parser.add_argument("--ferramenta", default="Make")
    parser.add_argument("--tema", required=True)
    parser.add_argument("--config", default="config/affiliates.json")
    parser.add_argument("--output-file", default=None)
    args = parser.parse_args(argv)
    from cloud_hub.bofu_engine import load_affiliates_config
    package = build_content_package(
        idioma_alvo=args.idioma, pilar=args.pilar,
        ferramenta_foco=args.ferramenta, tema_video=args.tema,
        config=load_affiliates_config(args.config))
    text = json.dumps(package, ensure_ascii=False, indent=2)
    if args.output_file:
        Path(args.output_file).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
