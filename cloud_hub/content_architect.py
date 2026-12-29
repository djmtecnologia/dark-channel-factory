"""Arquiteto de Conteúdo + Monetização SaaS (spec Derik 26/12 23:42).

Gera o pacote completo de produção de vídeo longo (8-15 min) para
IA/automação B2B nos 4 mercados do Dark Channel Factory, sobre o
motor BoFu existente (``bofu_engine``), sem duplicá-lo:

- parâmetros: idioma EN-US/ES/FR/DE, pilar (dor_mercado 50% /
  tutorial_chamalead 30% / sistema_completo 20%), dor de mercado
  em alta e moeda USD/EUR; solucao sempre ChamaLead (Derik 28/12,
  sem Make.com, destino unico chamalead.shop/us);
- localização cultural, não tradução literal (ROI em EN, WhatsApp
  API+CRM+IA em ES, PME/faturas Brevo/Notion/Airtable em FR,
  GDPR/DSGVO/self-hosting em DE);
- retenção: hook 0:00-0:45 (problema em números + resultado na
  tela), mapa lógico 0:45-1:30 (gatilho -> IA -> ação), demo real
  1:30 até os últimos 2 min, erros/otimização e CTA blueprint;
- saída estruturada: SEO (3 títulos + thumb <=4 palavras), roteiro
  com timestamps e marcações [TELA:]/[CTA CHAMALEAD:], asset map
  (``demo-request.json``), descrição com capítulos/tags e comentário
  fixado;
- monetização: CTA unico chamalead.shop/us; afiliado desligado
  por padrao (so explicito fora do padrao), placeholder NUNCA
  entra em texto publicável, link/preço nunca inventados, preço
  só com fonte+data+região.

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
try:
    from cloud_hub.documentary_engine import (
        analogy_line, bridge_line, build_documentary_package,
        build_hooks, counterpoint_line, payoff_line,
        planting_line, validate_documentary)
except ImportError:  # pragma: no cover
    from documentary_engine import (  # type: ignore
        analogy_line, bridge_line, build_documentary_package,
        build_hooks, counterpoint_line, payoff_line,
        planting_line, validate_documentary)

# Derik 28/12: video = dor de mercado em alta -> solucao ChamaLead.
# Sem Make.com no caminho padrao; unico destino chamalead.shop/us.
PILLARS = ("dor_mercado", "tutorial_chamalead", "sistema_completo")
PILLAR_WEIGHTS = {"dor_mercado": 50, "tutorial_chamalead": 30,
                  "sistema_completo": 20}
_PILLAR_ALIASES = {"tutorial_pratico": "tutorial_chamalead",
                   "comparativo_bofu": "dor_mercado"}
# Rotação determinística 5/3/2 a cada 10 vídeos (50/30/20).
_PILLAR_ROTATION = (
    "dor_mercado", "tutorial_chamalead", "dor_mercado",
    "sistema_completo", "dor_mercado", "tutorial_chamalead",
    "dor_mercado", "sistema_completo", "dor_mercado",
    "tutorial_chamalead")
# Dores de mercado mais acessadas (tema padrao por idioma).
PAIN_THEMES = {
    "EN-US": ["leads that never get a reply",
              "quotes sent and then forgotten",
              "past customers nobody reactivates",
              "missed calls that become lost jobs",
              "happy customers who never leave a review",
              "appointments lost to no-shows"],
    "ES": ["leads que nunca reciben respuesta",
           "presupuestos enviados y olvidados",
           "clientes parados que nadie reactiva",
           "llamadas perdidas que se vuelven ventas perdidas",
           "clientes contentos que nunca dejan resena",
           "citas perdidas por ausencias"],
    "FR": ["des leads qui ne recoivent jamais de reponse",
           "des devis envoyes puis oublies",
           "des anciens clients que personne ne reactive",
           "des appels manques devenus des ventes perdues",
           "des clients satisfaits qui ne laissent jamais d'avis",
           "des rendez-vous perdus a cause des absences"],
    "DE": ["Leads, die nie eine Antwort bekommen",
           "Angebote, die gesendet und vergessen werden",
           "ruhende Kunden, die niemand reaktiviert",
           "verpasste Anrufe, die verlorene Auftraege werden",
           "zufriedene Kunden, die nie eine Bewertung lassen",
           "Termine, die durch Nichterscheinen verloren gehen"]}
STACK_PRODUCTS = ("brevo", "hubspot", "semrush", "elevenlabs",
                  "gamma", "reclaim")
# Landing própria (abre no idioma do navegador): CTA principal dos
# vídeos, antes do afiliado. QR final configurável via OPP_QR_TARGET
# (landing|affiliate, padrão landing; afiliado desligado).
CHAMALEAD_LANDING_URL = "https://chamalead.shop/us"
_CHAMALEAD_CTA = {
    "EN-US": "And if you would rather not build flows at all, "
             "try ChamaLead: the link is in the description. "
             "It answers new leads in seconds and reactivates "
             "stopped customers for you. Test it with your own "
             "numbers before deciding.",
    "ES": "Y si prefieres no montar flujos, prueba ChamaLead: "
          "el enlace está en la descripción. Responde leads "
          "nuevos en segundos y reactiva clientes parados por "
          "ti. Pruébalo con tus propios números antes de "
          "decidir.",
    "FR": "Et si vous préférez ne pas construire de flux, "
          "essayez ChamaLead : le lien est dans la "
          "description. Il répond aux nouveaux leads en "
          "quelques secondes et réactive vos clients "
          "inactifs. Testez-le avec vos propres chiffres "
          "avant de décider.",
    "DE": "Und wenn du keine Abläufe bauen willst, teste "
          "ChamaLead: Der Link steht in der Beschreibung. Es "
          "beantwortet neue Leads in Sekunden und reaktiviert "
          "ruhende Kunden für dich. Teste es mit deinen "
          "eigenen Zahlen, bevor du entscheidest."}

# Estilo Peter Jordan (Derik 28/12): propaganda ChamaLead no meio
# do video com telas VSL do pais + lembrete rapido final com QR.
_MIDROLL_CTA = {
    "EN-US": "Quick pause. Everything you are seeing here, "
             "ChamaLead does for you automatically: it answers "
             "new leads in seconds, follows up on open quotes "
             "and reactivates stopped customers, without you "
             "building any flow. If that is your bottleneck, "
             "the link is in the description: chamalead.shop/us. "
             "Test it with your own numbers. Now back to the video.",
    "ES": "Pausa rápida. Todo lo que estás viendo aquí, "
          "ChamaLead lo hace por ti automáticamente: responde "
          "leads nuevos en segundos, hace seguimiento de "
          "presupuestos abiertos y reactiva clientes parados, "
          "sin montar ningún flujo. Si ese es tu cuello de "
          "botella, el enlace está en la descripción: "
          "chamalead.shop/us. Pruébalo con tus propios números. "
          "Y seguimos con el vídeo.",
    "FR": "Petite pause. Tout ce que vous voyez ici, ChamaLead "
          "le fait pour vous automatiquement : il répond aux "
          "nouveaux leads en quelques secondes, relance les "
          "devis ouverts et réactive les clients inactifs, sans "
          "construire aucun flux. Si c'est votre blocage, le "
          "lien est dans la description : chamalead.shop/us. "
          "Testez-le avec vos propres chiffres. On reprend la vidéo.",
    "DE": "Kurze Pause. Alles, was du hier siehst, erledigt "
          "ChamaLead automatisch für dich: Es beantwortet neue "
          "Leads in Sekunden, fasst offene Angebote nach und "
          "reaktiviert ruhende Kunden, ohne dass du einen Ablauf "
          "bauen musst. Wenn das dein Engpass ist, steht der "
          "Link in der Beschreibung: chamalead.shop/us. Teste es "
          "mit deinen eigenen Zahlen. Weiter geht es im Video."}
_END_CARD_CTA = {
    "EN-US": "Before you go: scan the QR code on screen or open "
             "chamalead.shop/us to start with ChamaLead. Link "
             "also in the description and pinned comment.",
    "ES": "Antes de irte: escanea el código QR en pantalla o "
          "entra en chamalead.shop/us para empezar con "
          "ChamaLead. Enlace también en la descripción y el "
          "comentario fijado.",
    "FR": "Avant de partir : scannez le QR code à l'écran ou "
          "ouvrez chamalead.shop/us pour commencer avec "
          "ChamaLead. Lien aussi dans la description et le "
          "commentaire épinglé.",
    "DE": "Bevor du gehst: Scanne den QR-Code auf dem Bildschirm "
          "oder öffne chamalead.shop/us, um mit ChamaLead zu "
          "starten. Link auch in der Beschreibung und im "
          "angehefteten Kommentar."}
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

# Variantes por seção: corpo nunca repete frase longa entre passos.
# --- Derik 28/12: dor de mercado -> solucao ChamaLead -------------
# Sobrescreve os textos genericos de ferramenta/fluxo: tela e sempre
# ChamaLead Web (demo ficticia rotulada), destino chamalead.shop/us.
_CHAMALEAD_T = {
 "EN-US": {
  "hook": ["Here is the quiet leak: {theme}. The customer asked, "
           "nobody answered in time, and the job went to whoever "
           "replied first. Count last week honestly and multiply "
           "by your average ticket in {currency}.",
           "In the next minutes you will learn the practical system that fixes "
           "exactly that, step by step with fictional examples: the lead "
           "arrives, the reply goes out in seconds, and the "
           "stopped customer gets a follow-up without anyone "
           "remembering to send it.",
           "Stay until the mistakes near the end, because the "
           "wrong message at the wrong hour burns trust faster "
           "than silence. First, the simple map."],
  "map": ["The system is three blocks. One: the customer "
          "arrives, by form, message or missed call. Two: "
          "a fast reply and follow-up happen with rules you "
          "approve. Three: your team sees the conversation and "
          "the result in one panel, ready to close.",
          "Every step in this lesson belongs to one of those "
          "blocks. If a step does not answer faster, follow up "
          "sooner or bring the customer back, it does not belong "
          "in the system."],
  "demo_intro": "Start with the practical step, fictional "
                "example on purpose. Watch the numbers, not "
                "the hype.",
  "steps": ["open ChamaLead Web and look at the stopped-leads panel",
            "import a fictional customer list and check the fields",
            "turn on the instant reply for new leads",
            "set the follow-up for quotes nobody answered",
            "turn on the reactivation message for past customers",
            "set the review request after a finished job",
            "watch a fictional conversation reply in seconds",
            "check the results panel and the opt-out safeguard"],
  "criteria": ["speed of the first reply", "follow-up that "
               "actually happens", "past customers reactivated",
               "reviews after finished jobs", "no-show reminders"],
  "compare_body": "Look at {criterion} the manual way first: it "
                  "depends on someone remembering, on a busy day, "
                  "every day. Now watch the same fictional case "
                  "in ChamaLead on screen. Judge by your own "
                  "numbers, not by a promise: results here are "
                  "illustrative, never guaranteed.",
  "errors": ["Three mistakes cost the most. First, messaging "
             "people who never asked to hear from you: consent "
             "and easy opt-out are not optional. Second, sending "
             "the same text to everyone at any hour: timing and "
             "context are the difference between help and spam. "
             "Third, turning it on and never reading the replies "
             "your team receives.",
             "The fix is boring and profitable: reply fast, "
             "follow up on schedule, reactivate with a reason, "
             "ask for the review after real work, and read the "
             "panel once a week. That is how {example} stops "
             "leaking customers it already paid to attract."],
  "cta": "If {theme} sounds like your week, start with ChamaLead at "
         "chamalead.shop/us, the link in the description and "
         "the pinned comment. Test it with your own numbers "
         "before deciding; nobody here guarantees revenue.",
  "verdict": "Verdict: worth testing if new leads and past "
             "customers matter every week; skip it if your phone "
             "already answers itself.",
  "titles": ["{theme} Are Costing You Jobs: ChamaLead Fix {year}",
             "Reply in Seconds: Stop Losing Leads ({year})",
             "Past Customers, Reactivated: ChamaLead Web Demo"],
  "thumb": ["LOST LEADS = LOST SALES", "LEADS IGNORED?", "REPLY IN SECONDS"],
  "blueprint": "ChamaLead",
  "tags": ["lead follow up", "customer reactivation",
           "local business", "chamalead"]},
 "ES": {
  "hook": ["Aquí está la fuga silenciosa: {theme}. El cliente "
           "preguntó, nadie respondió a tiempo y el trabajo se "
           "fue con quien contestó primero.",
           "En los próximos minutos verás a ChamaLead resolver "
           "exactamente eso en pantalla, con datos ficticios: el "
           "lead llega, la respuesta sale en segundos y el "
           "cliente parado recibe seguimiento sin que nadie "
           "tenga que acordarse.",
           "Quédate hasta los errores del final: el mensaje "
           "equivocado a la hora equivocada quema confianza más "
           "rápido que el silencio. Primero, el mapa simple."],
  "map": ["El sistema son tres bloques. Uno: el cliente llega "
          "por formulario, mensaje o llamada perdida. Dos: "
          "ChamaLead responde y hace seguimiento con reglas que "
          "tú apruebas. Tres: tu equipo ve la conversación y el "
          "resultado en un panel, listo para cerrar.",
          "Cada pantalla de esta demo pertenece a uno de esos "
          "bloques. Si un paso no responde más rápido ni trae "
          "al cliente de vuelta, sobra en el sistema."],
  "demo_intro": "Ahora la pantalla real de ChamaLead Web, con "
                "datos ficticios a propósito. Mira la "
                "conversación, no el humo.",
  "steps": ["abrir ChamaLead Web y mirar el panel de leads parados",
            "importar una lista ficticia de clientes y revisar campos",
            "activar la respuesta instantánea para leads nuevos",
            "configurar el seguimiento de presupuestos sin respuesta",
            "activar la reactivación de clientes antiguos",
            "configurar el pedido de reseña tras un trabajo terminado",
            "ver una conversación ficticia respondida en segundos",
            "revisar el panel de resultados y la baja fácil"],
  "criteria": ["velocidad de la primera respuesta",
               "seguimiento que sí ocurre",
               "clientes antiguos reactivados",
               "reseñas tras trabajos terminados",
               "recordatorios anti-ausencia"],
  "compare_body": "Mira {criterion} a mano primero: depende de "
                  "que alguien se acuerde, en un día ocupado, "
                  "cada día. Ahora el mismo caso ficticio en "
                  "ChamaLead en pantalla. Decide con tus números: "
                  "el resultado es ilustrativo, nunca garantizado.",
  "errors": ["Tres errores cuestan más. Primero, escribir a "
             "quien nunca pidió contacto: consentimiento y baja "
             "fácil no son opcionales. Segundo, el mismo texto "
             "para todos a cualquier hora. Tercero, activarlo y "
             "no leer nunca las respuestas.",
             "La corrección es aburrida y rentable: responder "
             "rápido, seguimiento con horario, reactivar con un "
             "motivo, pedir la reseña tras trabajo real y mirar "
             "el panel una vez por semana."],
  "cta": "Si {theme} suena a tu semana, empieza con ChamaLead en "
         "chamalead.shop/us, enlace en la descripción y el "
         "comentario fijado. Pruébalo con tus números; nadie "
         "garantiza ingresos aquí.",
  "verdict": "Veredicto: vale probarlo si los leads nuevos y "
             "los clientes antiguos importan cada semana.",
  "titles": ["{theme}: la fuga que ChamaLead cierra ({year})",
             "Responde en segundos y deja de perder leads",
             "Clientes parados, reactivados: demo ChamaLead Web"],
  "thumb": ["¿LEADS IGNORADOS?", "RESPUESTA EN SEGUNDOS",
            "CLIENTES DE VUELTA"],
  "blueprint": "ChamaLead",
  "tags": ["seguimiento de leads", "reactivación de clientes",
           "negocio local", "chamalead"]},
 "FR": {
  "hook": ["Voici la fuite silencieuse : {theme}. Le client a "
           "demandé, personne n'a répondu à temps, et le travail "
           "est parti chez celui qui a répondu en premier.",
           "Dans les prochaines minutes, vous verrez ChamaLead "
           "corriger exactement cela à l'écran, données "
           "fictives : le lead arrive, la réponse part en "
           "quelques secondes et l'ancien client reçoit une "
           "relance sans que personne ait à s'en souvenir.",
           "Restez jusqu'aux erreurs de la fin : le mauvais "
           "message à la mauvaise heure brûle la confiance plus "
           "vite que le silence. D'abord, la carte simple."],
  "map": ["Le système tient en trois blocs. Un : le client "
          "arrive par formulaire, message ou appel manqué. "
          "Deux : ChamaLead répond et relance avec des règles "
          "que vous approuvez. Trois : votre équipe voit la "
          "conversation et le résultat dans un panneau.",
          "Chaque écran de cette démo appartient à un de ces "
          "blocs. Si une étape ne répond pas plus vite et ne "
          "fait pas revenir le client, elle n'a rien à faire "
          "dans le système."],
  "demo_intro": "Voici le vrai écran ChamaLead Web, données "
                "fictives exprès. Regardez la conversation, pas "
                "le marketing.",
  "steps": ["ouvrir ChamaLead Web et le panneau des leads en attente",
            "importer une liste fictive de clients et vérifier les champs",
            "activer la réponse instantanée pour les nouveaux leads",
            "régler la relance des devis sans réponse",
            "activer la réactivation des anciens clients",
            "régler la demande d'avis après un travail terminé",
            "voir une conversation fictive répondue en secondes",
            "vérifier le panneau de résultats et la désinscription facile"],
  "criteria": ["vitesse de la première réponse",
               "relance qui a vraiment lieu",
               "anciens clients réactivés",
               "avis après travaux terminés",
               "rappels anti-absence"],
  "compare_body": "Regardez {criterion} à la main d'abord : cela "
                  "dépend de quelqu'un qui s'en souvient, un jour "
                  "chargé, chaque jour. Puis le même cas fictif "
                  "dans ChamaLead à l'écran. Jugez avec vos "
                  "chiffres : résultat illustratif, jamais garanti.",
  "errors": ["Trois erreurs coûtent le plus. D'abord, écrire à "
             "des gens qui n'ont rien demandé : consentement et "
             "désinscription facile ne sont pas optionnels. "
             "Ensuite, le même texte pour tous à toute heure. "
             "Enfin, l'activer sans jamais lire les réponses.",
             "La correction est ennuyeuse et rentable : répondre "
             "vite, relancer à heure fixe, réactiver avec une "
             "raison, demander l'avis après un vrai travail et "
             "lire le panneau une fois par semaine."],
  "cta": "Si {theme} ressemble à votre semaine, commencez avec ChamaLead sur "
         "chamalead.shop/us, lien en description et commentaire "
         "épinglé. Testez avec vos chiffres ; personne ne "
         "garantit de revenus ici.",
  "verdict": "Verdict : à tester si les nouveaux leads et les "
             "anciens clients comptent chaque semaine.",
  "titles": ["{theme} : la fuite que ChamaLead ferme ({year})",
             "Répondre en secondes et arrêter de perdre des leads",
             "Anciens clients réactivés : démo ChamaLead Web"],
  "thumb": ["LEADS IGNORÉS ?", "RÉPONSE EN SECONDES",
            "CLIENTS DE RETOUR"],
  "blueprint": "ChamaLead",
  "tags": ["relance de leads", "réactivation clients",
           "entreprise locale", "chamalead"]},
 "DE": {
  "hook": ["Hier ist das stille Leck: {theme}. Der Kunde hat "
           "gefragt, niemand hat rechtzeitig geantwortet, und "
           "der Auftrag ging an den, der zuerst reagiert hat.",
           "In den nächsten Minuten siehst du, wie ChamaLead "
           "genau das auf dem Bildschirm löst, mit fiktiven "
           "Daten: Der Lead kommt an, die Antwort geht in "
           "Sekunden raus, und der ruhende Kunde bekommt eine "
           "Nachricht, ohne dass jemand daran denken muss.",
           "Bleib bis zu den Fehlern am Ende: Die falsche "
           "Nachricht zur falschen Stunde verbrennt Vertrauen "
           "schneller als Schweigen. Zuerst die einfache Karte."],
  "map": ["Das System hat drei Blöcke. Eins: Der Kunde kommt "
          "per Formular, Nachricht oder verpasstem Anruf. Zwei: "
          "ChamaLead antwortet und fasst nach, mit Regeln, die "
          "du freigibst. Drei: Dein Team sieht Gespräch und "
          "Ergebnis in einem Panel.",
          "Jeder Bildschirm dieser Demo gehört zu einem dieser "
          "Blöcke. Wenn ein Schritt nicht schneller antwortet "
          "oder den Kunden zurückbringt, gehört er nicht ins "
          "System."],
  "demo_intro": "Jetzt der echte ChamaLead-Web-Bildschirm, "
                "bewusst mit fiktiven Daten. Sieh dir das "
                "Gespräch an, nicht den Hype.",
  "steps": ["ChamaLead Web öffnen und das Panel ruhender Leads ansehen",
            "eine fiktive Kundenliste importieren und Felder prüfen",
            "die Sofortantwort für neue Leads einschalten",
            "das Nachfassen unbeantworteter Angebote einstellen",
            "die Reaktivierung alter Kunden einschalten",
            "die Bewertungsanfrage nach fertiger Arbeit einstellen",
            "ein fiktives Gespräch in Sekunden beantwortet sehen",
            "Ergebnispanel und einfache Abmeldung prüfen"],
  "criteria": ["Geschwindigkeit der ersten Antwort",
               "Nachfassen, das wirklich passiert",
               "reaktivierte alte Kunden",
               "Bewertungen nach fertiger Arbeit",
               "Erinnerungen gegen Nichterscheinen"],
  "compare_body": "Sieh dir {criterion} zuerst von Hand an: Es "
                  "hängt davon ab, dass jemand daran denkt, an "
                  "einem vollen Tag, jeden Tag. Dann derselbe "
                  "fiktive Fall in ChamaLead auf dem Bildschirm. "
                  "Entscheide mit deinen Zahlen: Ergebnis ist "
                  "illustrativ, nie garantiert.",
  "errors": ["Drei Fehler kosten am meisten. Erstens, Menschen "
             "anschreiben, die nie Kontakt wollten: Einwilligung "
             "und einfache Abmeldung sind Pflicht, auch nach "
             "DSGVO. Zweitens, derselbe Text an alle zu jeder "
             "Stunde. Drittens, einschalten und Antworten nie lesen.",
             "Die Korrektur ist langweilig und profitabel: "
             "schnell antworten, planmäßig nachfassen, mit Grund "
             "reaktivieren, Bewertung nach echter Arbeit "
             "anfragen und das Panel einmal pro Woche lesen."],
  "cta": "Wenn {theme} wie deine Woche klingt, starte mit ChamaLead auf "
         "chamalead.shop/us, Link in Beschreibung und "
         "angeheftetem Kommentar. Teste mit deinen Zahlen; "
         "niemand garantiert hier Umsatz.",
  "verdict": "Fazit: Testen lohnt sich, wenn neue Leads und "
             "alte Kunden jede Woche zählen.",
  "titles": ["{theme}: das Leck, das ChamaLead schließt ({year})",
             "In Sekunden antworten und keine Leads verlieren",
             "Ruhende Kunden reaktiviert: ChamaLead Web Demo"],
  "thumb": ["LEADS IGNORIERT?", "ANTWORT IN SEKUNDEN",
            "KUNDEN ZURÜCK"],
  "blueprint": "ChamaLead",
  "tags": ["Lead Nachfassen", "Kundenreaktivierung",
           "lokales Unternehmen", "chamalead"]},
}
for _lang, _vals in _CHAMALEAD_T.items():
    _T[_lang].update(_vals)


_BODY_VARIANTS = {
 "EN-US": {
  "step": [
   "Here we {step}. Do not accept defaults blindly when you {step}: check every field against the fictional sample, because silent errors are born exactly here, in production, at the worst hour.",
   "Next, {step}. Compare the sample in and the sample out for {step} before moving on; if they disagree, the mapping is wrong no matter how clean the canvas looks on screen.",
   "Now {step}, slowly. This is the click most tutorials skip in {step}, and it decides whether the workflow survives real data or only the demo case you invented today.",
   "Time to {step}. Name things in {step} for the teammate who debugs this in six months: clear labels now are cheaper than a mystery module later, every single time."],
  "compare": [
   "Same job, both tools, same fictional data. On {criterion}, watch {tool} first, then {competitor}; judge by your bottleneck, not by the feature list either vendor prints.",
   "For {criterion}, the screen tells the truth: count the clicks in {tool}, then in {competitor}. Fewer clicks with equal control usually wins for a small B2B team.",
   "On {criterion}, ignore the marketing page and read the limits where they actually apply. Check the current price in {currency} officially; a video screenshot is not evidence.",
   "Finally {criterion}: what breaks first as volume grows? Test that edge in both tools with fictional data before any real customer depends on the answer."],
  "system": [
   "This block connects {integration}. Data enters once, the AI decides once, the result is written once where the team already looks; every extra hop is latency and cost.",
   "With {integration} in the flow, watch the field mapping closely. That mapping is the contract between systems, and contracts deserve reading before signature, not after.",
   "Adding {integration} here keeps one source of truth. If two systems both claim to own the same field, the workflow will eventually believe the wrong one at 2 a.m.",
   "The {integration} block earns its place only if it removes a manual copy-paste. If a human still retypes the result afterwards, we automated the decoration, not the work."]},
 "ES": {
  "step": [
   "Aquí toca {step}. No aceptes los valores por defecto a ciegas al {step}: comprueba cada campo contra el ejemplo ficticio, porque ahí nacen los errores silenciosos en producción.",
   "Siguiente: {step}. Compara el dato que entra y el que sale en {step} antes de seguir; si no coinciden, el mapeo está mal aunque el lienzo se vea limpio en pantalla.",
   "Ahora {step}, despacio. Es el clic que la mayoría de tutoriales se salta en {step} y decide si el flujo sobrevive a datos reales o solo al caso de demo de hoy.",
   "Toca {step}. Nombra todo en {step} pensando en quien depure esto dentro de seis meses: etiquetas claras ahora salen más baratas que un módulo misterioso después."],
  "compare": [
   "Mismo trabajo, ambas herramientas, mismos datos ficticios. En {criterion}, mira primero {tool} y luego {competitor}; decide por tu cuello de botella, no por el folleto.",
   "En {criterion}, la pantalla dice la verdad: cuenta los clics en {tool} y luego en {competitor}. Menos clics con igual control suele ganar en un equipo pequeño.",
   "En {criterion}, ignora la página comercial y lee los límites donde aplican. Comprueba el precio actual en {currency} en la web oficial; una captura no es prueba.",
   "Por último {criterion}: ¿qué se rompe primero cuando crece el volumen? Prueba ese borde en ambas con datos ficticios antes de depender de la respuesta."],
  "system": [
   "Este bloque conecta {integration}. El dato entra una vez, la IA decide una vez y el resultado se escribe una vez donde el equipo ya mira; cada salto extra es coste.",
   "Con {integration} en el flujo, mira bien el mapeo de campos. Ese mapeo es el contrato entre sistemas, y los contratos se leen antes de firmar, no después.",
   "Añadir {integration} aquí mantiene una sola fuente de verdad. Si dos sistemas reclaman el mismo campo, el flujo acabará creyendo al equivocado de madrugada.",
   "El bloque {integration} solo merece su sitio si elimina un copiar-pegar manual. Si alguien sigue reescribiendo el resultado, automatizamos la decoración, no el trabajo."]},
 "FR": {
  "step": [
   "Ici, il faut {step}. N'acceptez pas les valeurs par défaut les yeux fermés pour {step} : vérifiez chaque champ contre l'exemple fictif, car les erreurs silencieuses naissent là.",
   "Ensuite, {step}. Comparez l'exemple entrant et sortant pour {step} avant de continuer ; s'ils diffèrent, le mapping est faux même si le canevas semble propre à l'écran.",
   "Maintenant {step}, lentement. C'est le clic que la plupart des tutoriels sautent pour {step}, et il décide si le flux survit aux vraies données ou seulement à la démo.",
   "À vous de {step}. Nommez tout dans {step} pour la personne qui déboguera dans six mois : des étiquettes claires coûtent moins cher qu'un module mystérieux plus tard."],
  "compare": [
   "Même travail, les deux outils, mêmes données fictives. Sur {criterion}, regardez {tool} puis {competitor} ; choisissez selon votre goulot, pas selon la brochure.",
   "Sur {criterion}, l'écran dit la vérité : comptez les clics dans {tool}, puis dans {competitor}. Moins de clics à contrôle égal gagne souvent pour une petite PME.",
   "Sur {criterion}, ignorez la page marketing et lisez les limites là où elles s'appliquent. Vérifiez le prix actuel en {currency} officiellement ; une capture n'est pas une preuve.",
   "Enfin {criterion} : qu'est-ce qui casse en premier quand le volume grandit ? Testez cette limite dans les deux outils avec des données fictives avant d'en dépendre."],
  "system": [
   "Ce bloc branche {integration}. La donnée entre une fois, l'IA décide une fois et le résultat s'écrit une fois là où l'équipe regarde déjà ; chaque saut coûte.",
   "Avec {integration} dans le flux, regardez bien le mapping des champs. Ce mapping est le contrat entre systèmes, et un contrat se lit avant signature, pas après.",
   "Ajouter {integration} ici garde une seule source de vérité. Si deux systèmes revendiquent le même champ, le flux finira par croire le mauvais en pleine nuit.",
   "Le bloc {integration} ne mérite sa place que s'il supprime un copier-coller manuel. Si quelqu'un retape le résultat, nous avons automatisé la décoration."]},
 "DE": {
  "step": [
   "Hier gilt es, {step}. Akzeptiere keine Standardeinstellungen blind, um {step}: Prüfe jedes Feld gegen das fiktive Beispiel, denn dort entstehen die stillen Fehler in der Produktion.",
   "Als Nächstes {step}. Vergleiche Beispiel hinein und heraus für {step}, bevor du weitergehst; widersprechen sie sich, ist die Zuordnung falsch, egal wie sauber die Leinwand wirkt.",
   "Jetzt {step}, langsam. Das ist der Klick, den die meisten Tutorials überspringen, um {step}, und er entscheidet, ob der Ablauf echte Daten überlebt oder nur die Demo.",
   "Zeit, {step}. Benenne alles bei {step} für die Person, die in sechs Monaten Fehlersuche betreibt: Klare Etiketten sind billiger als ein rätselhaftes Modul später."],
  "compare": [
   "Gleiche Aufgabe, beide Tools, gleiche fiktive Daten. Bei {criterion} sieh zuerst {tool}, dann {competitor}; entscheide nach deinem Engpass, nicht nach der Broschüre.",
   "Bei {criterion} sagt der Bildschirm die Wahrheit: Zähle die Klicks in {tool}, dann in {competitor}. Weniger Klicks bei gleicher Kontrolle gewinnt oft für kleine Teams.",
   "Bei {criterion} ignoriere die Marketingseite und lies die Grenzen dort, wo sie gelten. Prüfe den aktuellen Preis in {currency} offiziell; ein Screenshot ist kein Beleg.",
   "Zuletzt {criterion}: Was bricht zuerst, wenn das Volumen wächst? Teste diese Grenze in beiden Tools mit fiktiven Daten, bevor echte Kunden davon abhängen."],
  "system": [
   "Dieser Block verbindet {integration}. Daten kommen einmal herein, die KI entscheidet einmal und das Ergebnis wird einmal geschrieben, wo das Team schon hinschaut.",
   "Mit {integration} im Ablauf achte auf die Feldzuordnung. Diese Zuordnung ist der Vertrag zwischen den Systemen, und Verträge liest man vor der Unterschrift.",
   "{integration} hier zu ergänzen hält eine einzige Wahrheitsquelle. Beanspruchen zwei Systeme dasselbe Feld, glaubt der Ablauf irgendwann dem falschen um zwei Uhr nachts.",
   "Der Block {integration} verdient seinen Platz nur, wenn er manuelles Kopieren entfernt. Tippt jemand das Ergebnis weiter ab, automatisierten wir die Dekoration."]},
}

# Frases completas com ponto: trocar ". " por "; " gerava
# legenda corrida/quebrada (prova 28/12 22:21).

# Dor de mercado: variantes sem comparativo de ferramentas.
_PAIN_VARIANTS = {
 "EN-US": ["On {criterion}, the manual way depends on memory on a busy day; picture the same fictional case answered on schedule instead, and judge by your own numbers.",
           "For {criterion}, count the hours nobody had; the system sends the follow-up on schedule, with fictional data and an easy opt-out.",
           "On {criterion}, silence is the expensive option; ChamaLead replies while the customer still remembers asking, and your team sees every conversation.",
           "Finally {criterion}: illustrative result only, never a guarantee; test with your own list before believing any panel, including this one."],
 "ES": ["En {criterion}, hacerlo a mano depende de la memoria en un día ocupado; imagina el mismo caso ficticio respondido con horario y decide con tus números.",
        "En {criterion}, cuenta las horas que nadie tuvo; el sistema envía el seguimiento con horario, datos ficticios y baja fácil.",
        "En {criterion}, el silencio es lo caro; ChamaLead responde cuando el cliente aún recuerda haber preguntado y tu equipo ve cada conversación.",
        "Por último {criterion}: resultado ilustrativo, nunca garantía; prueba con tu propia lista antes de creer cualquier panel."],
 "FR": ["Sur {criterion}, le faire à la main dépend de la mémoire un jour chargé ; imaginez le même cas fictif répondu à l'heure et jugez avec vos chiffres.",
        "Sur {criterion}, comptez les heures que personne n'avait ; le système envoie la relance à l'heure, données fictives et désinscription facile.",
        "Sur {criterion}, le silence coûte cher ; ChamaLead répond quand le client se souvient encore de sa demande et votre équipe voit chaque conversation.",
        "Enfin {criterion} : résultat illustratif, jamais une garantie ; testez avec votre propre liste avant de croire un panneau."],
 "DE": ["Bei {criterion} hängt Handarbeit vom Gedächtnis an einem vollen Tag ab; stelle dir denselben fiktiven Fall planmäßig beantwortet vor und entscheide mit deinen Zahlen.",
        "Bei {criterion} zähle die Stunden, die niemand hatte; das System sendet das planmäßige Nachfassen, fiktive Daten und einfache Abmeldung.",
        "Bei {criterion} ist Schweigen die teure Option; ChamaLead antwortet, solange der Kunde sich an seine Anfrage erinnert, und dein Team sieht jedes Gespräch.",
        "Zuletzt {criterion}: nur illustratives Ergebnis, nie eine Garantie; teste mit deiner eigenen Liste, bevor du einem Panel glaubst."]}
for _lang, _vals in _PAIN_VARIANTS.items():
    _BODY_VARIANTS[_lang]["compare"] = _vals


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
    currency = _clean(ev.get("currency"), 10).upper()
    period = _clean(ev.get("period"), 30)
    try:
        checked_date = date.fromisoformat(checked)
    except ValueError:
        checked_date = None
    if (amount and re.fullmatch(r"[0-9][0-9., ]{0,20}", amount)
            and source.startswith("https://") and checked_date
            and checked_date <= date.today()
            and region == locale["region"]
            and currency == locale["currency"] and period):
        return (f"{amount} {locale['currency']} / {period} "
                f"({source}, {checked}, {region}).")
    return fallback


def build_content_package(
        *, idioma_alvo: str, pilar: str, ferramenta_foco: str,
        tema_video: str, config: Dict[str, Any],
        competitor: Optional[str] = None,
        affiliate_product: Optional[str] = None,
        stack_presented: Sequence[str] = (),
        price_evidence: Optional[Dict[str, Any]] = None,
        year: Optional[int] = None,
        target_words: int = 1750) -> Dict[str, Any]:
    """Pacote completo de produção (dry-run; não publica/renderiza)."""
    if idioma_alvo not in LOCALES:
        raise ValueError(f"idioma_alvo invalido: {idioma_alvo}")
    pilar = _PILLAR_ALIASES.get(pilar, pilar)
    if pilar not in PILLARS:
        raise ValueError(f"pilar invalido: {pilar}")
    locale = LOCALES[idioma_alvo]
    region = locale["region"]
    # Derik 28/12: solucao e sempre ChamaLead; Make nunca entra,
    # mesmo se chamador legado passar a ferramenta antiga.
    tool = "ChamaLead"
    theme = _clean(tema_video, 120)
    # So barra Make ferramenta; "make follow-up automatic" e tema
    # legitimo e nao pode ser descartado pelo substring.
    if not theme or re.search(
            r"(?i)make\.com|\bmake tutorial\b", theme) or \
            theme.strip().lower() == "make":
        theme = PAIN_THEMES[idioma_alvo][0]
    _rival_raw = _clean(competitor, 60)
    if re.search(r"(?i)make\.com", _rival_raw) or \
            _rival_raw.strip().lower() == "make":
        _rival_raw = ""
    rival = _rival_raw or {
        "EN-US": "doing it by hand", "ES": "hacerlo a mano",
        "FR": "le faire a la main",
        "DE": "alles von Hand"}[idioma_alvo]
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

    _hooks = build_hooks(idioma_alvo, slots.get("theme", ""))
    _sel = next((h for h in _hooks if h["passes"]), _hooks[0])
    add("hook", _sel["text"],
        "concept diagram: lead arrives, silence, competitor replies "
        "first; cost in numbers on screen")
    add("mapa_logico", " ".join(fill(s) for s in t["map"]) + " " + analogy_line(idioma_alvo) + " " + planting_line(idioma_alvo),
        "simple diagram: lead arrives -> fast reply + follow-up "
        "-> team closes; practical system, any tool")
    demo_beats: List[str] = []
    if pilar == "tutorial_chamalead":
        for i, step in enumerate(t["steps"], 1):
            beat = f"demo_step_{i}"
            demo_beats.append(beat)
            body = fill(_BODY_VARIANTS[idioma_alvo]["step"]
                        [(i - 1) % 4], step=step)
            add(beat, fill(t["demo_intro"]) + " " + body
                if i == 1 else body,
                f"concept diagram/card teaching the step: {step}; "
                "numbers, fictional example, checklist")
    elif pilar == "dor_mercado":
        for i, criterion in enumerate(t["criteria"], 1):
            beat = f"compare_{i}"
            demo_beats.append(beat)
            add(beat, fill(_BODY_VARIANTS[idioma_alvo]["compare"]
                           [(i - 1) % 4], criterion=criterion),
                f"concept diagram/card: {criterion}; manual way vs "
                "system way, numbers and fictional example")
    else:
        for i, integration in enumerate(locale["integrations"], 1):
            beat = f"system_block_{i}"
            demo_beats.append(beat)
            add(beat, fill(_BODY_VARIANTS[idioma_alvo]["system"]
                           [(i - 1) % 4],
                           integration=integration),
                f"concept diagram: system block with {integration}; "
                "input, decision, result, fictional example")
        for i, step in enumerate(t["steps"][:4], 1):
            beat = f"demo_step_{i}"
            demo_beats.append(beat)
            add(beat, fill(_BODY_VARIANTS[idioma_alvo]["step"]
                           [(i - 1) % 4], step=step),
                f"concept diagram/card teaching the step: {step}; "
                "example and mistake to avoid")
    price_fallback = {
        "EN-US": "Check the current price in USD on the official "
                 "page; plans and limits change.",
        "ES": "Comprueba el precio actual en la página oficial; "
              "los planes y límites cambian.",
        "FR": "Vérifiez le prix actuel sur la page officielle ; "
              "les offres et limites changent.",
        "DE": "Prüfe den aktuellen Preis auf der offiziellen "
              "Seite; Pläne und Grenzen ändern sich."}[idioma_alvo]
    add("midroll_chamalead", _MIDROLL_CTA[idioma_alvo],
        "ChamaLead VSL screens for this country "
        "(afiliado/vsl-chamalead) with chamalead.shop/us on "
        "screen; mid-roll ad block, fictional data", cta=True)
    add("erros_otimizacao",
        " ".join(fill(s) for s in t["errors"]) + " "
        + counterpoint_line(idioma_alvo) + " " +
        _price_sentence(price_evidence, locale, price_fallback),
        "checklist card: consent, timing, opt-out and weekly "
        "review of replies")
    add("veredito_cta", fill(t["verdict"]) + " " + payoff_line(idioma_alvo) + " " + bridge_line(idioma_alvo) + " " + fill(t["cta"]),
        "verdict card with chamalead.shop/us on screen", cta=True)
    add("end_card_qr", _END_CARD_CTA[idioma_alvo],
        "end card: QR code to chamalead.shop/us large on "
        "screen, short reminder", cta=True)

    # Expande ensino de valor (passos/numeros/erros) ate a faixa alvo.
    total = sum(_words(s["narration"]) for s in sections)
    target = max(MIN_WORDS, min(MAX_WORDS, int(target_words)))
    # Expansão com detalhe único por seção (nunca repetir parágrafo).
    extra_templates = {
        "EN-US": [
            "For this part — {detail} — pause on the highlighted "
            "field. It is the contract with the next block: if it "
            "arrives empty, the workflow must stop loudly instead "
            "of guessing. That habit separates a demo from a "
            "system a B2B team can trust on Monday morning.",
            "On {detail}, watch the sample data, not the "
            "labels. Labels lie when an API changes; the sample "
            "shows what really arrives. If the shape surprises "
            "you here, fix the mapping now, before the AI step "
            "spends a single token on the wrong input.",
            "A practical check on {detail}: run the "
            "fictional case twice. The second run proves the "
            "workflow is repeatable, not lucky, and it exposes "
            "duplicate writes before real customers ever see "
            "them. Repeatability is where the payroll saving "
            "actually lives.",
            "Notice the cost angle of {detail}. Every module "
            "that runs before the filter is paid for junk data "
            "too, so order matters: cheap checks first, "
            "expensive AI later. That ordering is invisible in "
            "screenshots and decisive in the monthly bill."],
        "ES": [
            "En esta parte — {detail} — pausa en el campo "
            "resaltado. Es el contrato con el bloque siguiente: "
            "si llega vacío, el flujo debe parar con un aviso "
            "claro en vez de adivinar. Ese hábito separa una "
            "demo de un sistema fiable el lunes por la mañana.",
            "En {detail}, mira el dato de ejemplo, no "
            "las etiquetas. Las etiquetas mienten cuando una API "
            "cambia; el ejemplo muestra lo que llega de verdad. "
            "Si la forma te sorprende aquí, corrige el mapeo "
            "antes de que la IA gaste un token en la entrada "
            "equivocada.",
            "Una comprobación práctica sobre {detail}: ejecuta el "
            "caso ficticio dos veces. La segunda ejecución prueba "
            "que el flujo es repetible, no suerte, y expone "
            "duplicados antes de que los vea un cliente real. "
            "Ahí vive el ahorro de horas del equipo.",
            "Fíjate en el coste de {detail}. Cada módulo antes "
            "del filtro también se paga con datos basura, así que "
            "el orden importa: comprobaciones baratas primero, "
            "IA cara después. Eso no se ve en una captura y "
            "decide la factura mensual."],
        "FR": [
            "Dans cette partie — {detail} — pause sur le champ en "
            "surbrillance. C'est le contrat avec le bloc suivant : "
            "s'il arrive vide, le flux doit s'arrêter avec une "
            "alerte claire au lieu de deviner. Cette habitude "
            "sépare une démo d'un système fiable le lundi matin.",
            "Sur {detail}, regardez l'exemple, pas "
            "les étiquettes. Les étiquettes mentent quand une API "
            "change ; l'exemple montre ce qui arrive vraiment. Si "
            "la forme surprend ici, corrigez le mapping avant que "
            "l'IA dépense un token sur la mauvaise entrée.",
            "Un contrôle pratique sur {detail} : lancez le cas "
            "fictif deux fois. Le deuxième passage prouve que le "
            "flux est répétable, pas chanceux, et expose les "
            "doublons avant qu'un vrai client les voie. C'est là "
            "que vivent les heures gagnées de la PME.",
            "Notez l'angle coût de {detail}. Chaque module "
            "avant le filtre est aussi payé pour les données "
            "inutiles, donc l'ordre compte : contrôles bon marché "
            "d'abord, IA coûteuse ensuite. Invisible en capture, "
            "décisif sur la facture mensuelle."],
        "DE": [
            "In diesem Teil — {detail} — halte beim markierten "
            "Feld an. Es ist der Vertrag mit dem nächsten Block: "
            "Kommt es leer an, muss der Ablauf laut stoppen statt "
            "zu raten. Diese Gewohnheit trennt eine Demo von "
            "einem System, dem ein Team am Montagmorgen trauen "
            "kann.",
            "Bei {detail} achte auf das Beispiel, "
            "nicht auf die Etiketten. Etiketten lügen, wenn sich "
            "eine API ändert; das Beispiel zeigt, was wirklich "
            "ankommt. Überrascht die Form hier, korrigiere die "
            "Zuordnung, bevor die KI einen Token für die falsche "
            "Eingabe ausgibt.",
            "Eine praktische Prüfung zu {detail}: Führe den "
            "fiktiven Fall zweimal aus. Der zweite Lauf beweist "
            "Wiederholbarkeit statt Glück und zeigt Duplikate, "
            "bevor echte Kunden sie sehen. Dort lebt die "
            "gesparte Arbeitszeit wirklich.",
            "Beachte den Kostenwinkel bei {detail}. Jedes Modul "
            "vor dem Filter wird auch für Mülldaten bezahlt, also "
            "zählt die Reihenfolge: billige Prüfungen zuerst, "
            "teure KI später. Auf Screenshots unsichtbar, auf der "
            "Monatsrechnung entscheidend."]}
    details = {}
    if pilar == "tutorial_chamalead":
        details = {f"demo_step_{i}": step for i, step in
                   enumerate(t["steps"], 1)}
    elif pilar == "dor_mercado":
        details = {f"compare_{i}": c for i, c in
                   enumerate(t["criteria"], 1)}
    else:
        details = {f"system_block_{i}": x for i, x in
                   enumerate(locale["integrations"], 1)}
        details.update({f"demo_step_{i}": step for i, step in
                        enumerate(t["steps"][:4], 1)})

    # Aprofundamento rodada 2+: frases novas por foco/detalhe,
    # nunca repetir o paragrafo da rodada 1 (legenda repetida).
    deep_templates = {
        "EN-US": [
            "On {focus} for {detail}, write the rule down before you trust it. A rule on {focus} for {detail} that nobody can read becomes a surprise in production. Test {focus} with the fictional case, then with an empty case, and only then let real customers near {detail}.",
            "For {focus} in {detail}, measure before you automate anything else. Numbers for {detail} beat opinions in every meeting about {focus}. Keep the fictional example for {detail} beside the panel until {focus} behaves the same way twice.",
            "With {focus} on {detail}, assign one owner and one weekly check. Ownership of {detail} is what keeps {focus} from drifting quietly. Review the replies for {detail}, not only the sends, whenever you audit {focus}.",
            "About {focus} and {detail}, keep the exit easy and visible. Trust around {detail} grows when {focus} respects timing and consent. Small, honest follow-up on {focus} beats loud automation for {detail} every week."],
        "ES": [
            "Sobre {focus} en {detail}, escribe la regla antes de confiar en ella. Una regla sobre {focus} en {detail} que nadie puede leer se vuelve sorpresa en producción. Prueba {focus} con el caso ficticio, luego con un caso vacío, y solo entonces acerca clientes reales a {detail}.",
            "Para {focus} en {detail}, mide antes de automatizar nada más. Los números de {detail} ganan a las opiniones en cada reunión sobre {focus}. Deja el ejemplo ficticio de {detail} junto al panel hasta que {focus} se comporte igual dos veces.",
            "Con {focus} en {detail}, asigna un responsable y una revisión semanal. La responsabilidad sobre {detail} evita que {focus} se desvíe en silencio. Revisa las respuestas de {detail}, no solo los envíos, cuando audites {focus}.",
            "Sobre {focus} y {detail}, deja la baja fácil y visible. La confianza en {detail} crece cuando {focus} respeta horario y consentimiento. Un seguimiento pequeño y honesto de {focus} gana a la automatización ruidosa en {detail}."],
        "FR": [
            "Sur {focus} pour {detail}, écrivez la règle avant de lui faire confiance. Une règle illisible sur {focus} pour {detail} devient une surprise en production. Testez {focus} avec le cas fictif, puis avec un cas vide, et seulement ensuite approchez de vrais clients de {detail}.",
            "Pour {focus} dans {detail}, mesurez avant d'automatiser autre chose. Les chiffres de {detail} battent les opinions dans chaque réunion sur {focus}. Gardez l'exemple fictif de {detail} près du panneau jusqu'à ce que {focus} se comporte pareil deux fois.",
            "Avec {focus} sur {detail}, assignez un responsable et un contrôle hebdomadaire. La responsabilité de {detail} empêche {focus} de dériver en silence. Relisez les réponses de {detail}, pas seulement les envois, quand vous auditez {focus}.",
            "Sur {focus} et {detail}, gardez la désinscription facile et visible. La confiance autour de {detail} grandit quand {focus} respecte horaire et consentement. Une relance petite et honnête sur {focus} bat l'automatisation bruyante pour {detail}."],
        "DE": [
            "Zu {focus} bei {detail} schreibe die Regel auf, bevor du ihr vertraust. Eine Regel zu {focus} bei {detail}, die niemand lesen kann, wird in Produktion zur Überraschung. Teste {focus} mit dem fiktiven Fall, dann mit einem leeren Fall, und lasse erst dann echte Kunden an {detail}.",
            "Für {focus} bei {detail} miss zuerst, bevor du mehr automatisierst. Zahlen zu {detail} schlagen Meinungen in jedem Gespräch über {focus}. Lasse das fiktive Beispiel zu {detail} neben dem Panel, bis {focus} sich zweimal gleich verhält.",
            "Mit {focus} bei {detail} bestimme eine verantwortliche Person und eine Wochenprüfung. Verantwortung für {detail} hält {focus} davon ab, leise abzudriften. Prüfe die Antworten zu {detail}, nicht nur die Sendungen, wenn du {focus} kontrollierst.",
            "Zu {focus} und {detail} halte die Abmeldung einfach und sichtbar. Vertrauen rund um {detail} wächst, wenn {focus} Zeit und Einwilligung respektiert. Kleines, ehrliches Nachfassen zu {focus} schlägt laute Automatisierung bei {detail} jede Woche."],
    }[idioma_alvo]
    idx = 0
    used = set()
    used_keys = set()
    while total < target and demo_beats:
        beat = demo_beats[idx % len(demo_beats)]
        section = next(s for s in sections if s["beat"] == beat)
        variant = extra_templates[idioma_alvo][
            idx % 4]
        round_no = idx // max(1, len(demo_beats))
        _key = idx % 4  # variante uma vez no roteiro inteiro
        _is_deep = _key in used_keys
        if _is_deep:
            _focus_list = {
                "EN-US": ["error handling", "duplicate protection",
                          "cost per run", "handoff to the team"],
                "ES": ["gestión de errores", "protección contra "
                       "duplicados", "coste por ejecución",
                       "entrega al equipo"],
                "FR": ["gestion des erreurs", "protection contre "
                       "les doublons", "coût par exécution",
                       "passage à l'équipe"],
                "DE": ["Fehlerbehandlung", "Duplikatschutz",
                       "Kosten pro Lauf", "Übergabe ans Team"],
            }[idioma_alvo]
            addition = deep_templates[idx % 4].format(
                focus=_focus_list[(idx // 4) % 4] if round_no
                else _focus_list[0],
                detail=details.get(beat, beat))
        else:
            used_keys.add(_key)
            addition = variant.format(
                detail=details.get(beat, beat))
        if round_no and not _is_deep:
            focus = {
                "EN-US": ["error handling", "duplicate protection",
                          "cost per run", "handoff to the team"],
                "ES": ["gestión de errores", "protección contra "
                       "duplicados", "coste por ejecución",
                       "entrega al equipo"],
                "FR": ["gestion des erreurs", "protection contre "
                       "les doublons", "coût par exécution",
                       "passage à l'équipe"],
                "DE": ["Fehlerbehandlung", "Duplikatschutz",
                       "Kosten pro Lauf", "Übergabe ans Team"]
            }[idioma_alvo][(round_no - 1) % 4]
            check_phrase = {
                "EN-US": "focus check", "ES": "revisión de foco",
                "FR": "contrôle ciblé", "DE": "Fokusprüfung"
            }[idioma_alvo]
            addition = addition.rstrip() + " " + {
                "EN-US": f"Focus check {round_no} on {focus}: "
                         f"apply it to {details.get(beat, beat)}.",
                "ES": f"Revisión de foco {round_no} sobre "
                      f"{focus}: aplícala a "
                      f"{details.get(beat, beat)}.",
                "FR": f"Contrôle ciblé {round_no} sur {focus} : "
                      f"appliquez-le à {details.get(beat, beat)}.",
                "DE": f"Fokusprüfung {round_no} zu {focus}: "
                      f"Wende sie auf {details.get(beat, beat)} an.",
            }[idioma_alvo]
        if addition in used:
            idx += 1
            if idx > 160:
                break
            continue
        if total + _words(addition) > MAX_WORDS:
            break
        used.add(addition)
        section["narration"] += " " + addition
        total += _words(addition)
        idx += 1
        if idx > 160:
            break

    # Mid-roll no meio de verdade: entra entre as secoes demo,
    # nao antes dos erros com timestamp sobreposto.
    _mid = next((x for x in sections
                 if x["beat"] == "midroll_chamalead"), None)
    if _mid is not None:
        sections.remove(_mid)
        _demo_idx = [i for i, x in enumerate(sections)
                     if x["beat"] in demo_beats]
        _pos = (_demo_idx[len(_demo_idx) // 2] + 1
                if _demo_idx else len(sections) - 3)
        sections.insert(_pos, _mid)

    # --- timestamps: hook 0-45, mapa 45-90, demo até -2min ---------
    duration = total / WORDS_PER_MINUTE * 60
    duration = max(8 * 60, min(15 * 60, duration))
    demo_sections = [s for s in sections
                     if s["beat"] not in ("hook", "mapa_logico",
                                          "midroll_chamalead",
                                          "erros_otimizacao",
                                          "veredito_cta",
                                          "end_card_qr")]
    demo_words = sum(_words(s["narration"]) for s in demo_sections)
    _mid_seconds = sum(
        _words(s["narration"]) / WORDS_PER_MINUTE * 60
        for s in sections if s["beat"] == "midroll_chamalead")
    cursor = 0.0
    for s in sections:
        if s["beat"] == "hook":
            start, end = 0.0, 45.0
        elif s["beat"] == "mapa_logico":
            start, end = 45.0, 90.0
        elif s in demo_sections:
            span = (duration - 90 - 120 - _mid_seconds) * (
                _words(s["narration"]) / max(1, demo_words))
            start, end = cursor, cursor + span
        elif s["beat"] == "midroll_chamalead":
            start, end = cursor, cursor + _mid_seconds
        elif s["beat"] == "erros_otimizacao":
            start, end = duration - 120, duration - 38
        elif s["beat"] == "end_card_qr":
            start, end = duration - 8, duration
        else:
            start, end = duration - 38, duration - 8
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
            script_lines.append("[CTA CHAMALEAD: "
                                "chamalead.shop/us, descrição e "
                                "comentário fixado]")
        script_lines.append(s["narration"])
    roteiro = "\n".join(script_lines)

    # --- monetização --------------------------------------------------
    presented = [tool.lower().replace(".com", "").strip()]
    for key in stack_presented:
        k = str(key).strip().lower()
        if k and k not in presented:
            presented.append(k)
    # Afiliado desligado por padrao (Derik 28/12): so entra se o
    # chamador pedir explicitamente fora do caminho padrao.
    if affiliate_product:
        affiliate = resolve_affiliate(
            config, affiliate_product.lower(), region, presented)
    else:
        affiliate = {"status": "disabled", "url": None,
                     "product_name": None}
    stack_status: Dict[str, Any] = {}
    for key in STACK_PRODUCTS:
        # Review #81: stack afiliado tambem desligado por padrao;
        # sem affiliate_product explicito, nenhum link stack entra
        # na descricao (unico destino chamalead.shop/us).
        if not affiliate_product:
            stack_status[key] = {"status": "disabled",
                                 "url": None,
                                 "product_name": None}
            continue
        # Apresentado de verdade = nome aparece no roteiro/demo,
        # não só declarado pelo chamador.
        named = key in [str(x).lower() for x in stack_presented]
        stack_status[key] = resolve_affiliate(
            config, key, region,
            presented if named else
            [x for x in presented if x != key])
    disclosure = _DISCLOSURE_DEFAULT[region]
    # Review #82: capitalizar so quando o tema abre o titulo;
    # no meio da frase ("Automate {theme}") mantem o original.
    _theme_title = theme[:1].upper() + theme[1:]
    all_titles = [
        fill(x, year=str(year),
             theme=_theme_title if x.startswith("{theme}")
             else theme)
        for x in t["titles"]]
    titles = all_titles
    thumb_words = t["thumb"][0]
    seo = {"titles": titles,
           "thumbnail_concept": {
               "text": thumb_words,
               "word_count": _words(thumb_words),
               "visual": "ignored phone messages beside a "
                         "ChamaLead panel answering in seconds; "
                         "original artwork, no copied face/logo"}}
    asset_map = {
        "format": "demo-request.json", "tool": tool,
        "demo_real_required": True, "fail_closed": True,
        "value_first": True, "demo_max_ratio": 0.15,
        "demo_only": "midroll_chamalead+end_card_qr",
        "fictional_data_only": True,
        "assets": [
            {"id": s["beat"], "type": "screen_capture",
             "description": s["screen"], "required": True,
             "source": "own_recording_chamalead_web"}
            for s in sections if s["beat"] != "mapa_logico"] + [
            {"id": "mapa_logico", "type": "diagram",
             "description": "customer arrives -> ChamaLead "
                            "replies/follows up -> team closes",
             "required": True, "source": "generated_diagram"}]}
    chapters = [f"{s['timestamp']} {s['beat']}" for s in sections]
    desc_lines = [f"ChamaLead: {CHAMALEAD_LANDING_URL}",
                  titles[0]]
    if affiliate["status"] == "configured" and affiliate["url"]:
        desc_lines.append(f"{affiliate['product_name']}: "
                          f"{affiliate['url']}")
        desc_lines.append(disclosure)
    else:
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
    pinned = f"ChamaLead: {CHAMALEAD_LANDING_URL}"
    if affiliate["status"] == "configured" and affiliate["url"]:
        pinned += (f" | {t['blueprint']}: {affiliate['url']} — "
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
        "chamalead_landing": {"url": CHAMALEAD_LANDING_URL,
                              "qr_target_env": "OPP_QR_TARGET",
                              "qr_target_default": "landing"},
        "stack_status": stack_status,
        "midroll_chamalead": {
            "beat": "midroll_chamalead", "position": "middle",
            "narration": _MIDROLL_CTA[idioma_alvo],
            "url": CHAMALEAD_LANDING_URL},
        "end_card_qr": {
            "beat": "end_card_qr", "position": "end",
            "seconds": 8, "qr_target": "landing",
            "narration": _END_CARD_CTA[idioma_alvo],
            "url": CHAMALEAD_LANDING_URL},
        "demo_real_required": True, "publishes": False,
        "upload_enabled": False}
    # V2 Documentary & Retention: hooks/atos/loops/gates.
    package["documentary"] = build_documentary_package(package)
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
            beats[-2:] != ["veredito_cta", "end_card_qr"] \
            or "midroll_chamalead" not in beats:
        errors.append("estrutura sem erros/otimizacao + CTA final")
    thumb = (package.get("seo") or {}).get("thumbnail_concept") or {}
    if thumb.get("word_count", 99) > 5:
        errors.append("thumbnail acima de 5 palavras")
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
    sentences = [x.strip().lower() for x in re.split(
        r"[.!?]+", package.get("roteiro", "")) if len(x) > 80]
    if len(sentences) != len(set(sentences)):
        errors.append("roteiro com frase longa repetida")
    if not package.get("demo_real_required"):
        errors.append("demo real fail-closed obrigatoria")
    if CHAMALEAD_LANDING_URL not in publishable:
        errors.append("CTA chamalead.shop/us ausente")
    if re.search(r"(?i)make\.com|\bmake tutorial\b|"
                 r"blueprint \+ free trial", publishable):
        errors.append("Make/blueprint afiliado no pacote ChamaLead")
    if package.get("ferramenta_foco") != "ChamaLead":
        errors.append("ferramenta_foco deve ser ChamaLead")
    doc = package.get("documentary")
    if doc:
        errors.extend(validate_documentary(doc, package))
    return errors


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pacote Arquiteto de Conteudo (dry-run)")
    parser.add_argument("--idioma", choices=sorted(LOCALES),
                        default="EN-US")
    parser.add_argument("--pilar", choices=PILLARS,
                        default="dor_mercado")
    parser.add_argument("--ferramenta", default="ChamaLead")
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
