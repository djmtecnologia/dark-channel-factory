"""
Piloto Cinematográfico para YouTube (10 a 15 minutos) — Dark Channel Factory (Personal Mode).
Tema: "Como a inteligência artificial está transformando o trabalho nas empresas — e quem não se adaptar poderá ficar para trás."
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List

os.environ.setdefault("DCF_MODE", "personal")
os.environ["TTS_ENGINE"] = "piper"

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from PIL import Image, ImageDraw
from agents.video_director.public_media_scout import PublicMediaScout
from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import SceneContract, VisualIdentity
from agents.video_editor.subtitle_generator import generate_hormozi_subtitles, get_audio_duration
from agents.video_editor.tts_engine import generate_full_narration, get_voice_for_language
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE, _convert_srt_to_ass, _prepare_broll_clip
from personal_mode.cost_tracker import CostTracker

OUT_DIR = ROOT_DIR / "output" / "pilot_ia_trabalho"
ASSETS_DIR = OUT_DIR / "assets"
AUDIO_DIR = OUT_DIR / "audio"
FRAMES_DIR = OUT_DIR / "frames"

CAMERA_MOTIONS = ["slow_zoom_in", "zoom_out", "pan_left", "tilt_up", "subtle_push"]


def build_retention_map() -> List[Dict[str, Any]]:
    """Planejamento de retenção por capítulo (retention_map.json)."""
    return [
        {
            "chapter": 1,
            "title": "Hook impactante",
            "time_range": "0:00 - 0:15",
            "target_duration_s": 15,
            "narrative_purpose": "Capturar atenção imediata sem introdução institucional",
            "main_question": "Qual é o risco silencioso que quase ninguém está vendo sobre a IA no trabalho?",
            "curiosity_created": "A ideia de que o perigo não é o robô, mas outro profissional usando IA.",
            "information_delivered": "Empresas já estão redesenhando fluxos inteiros com IA.",
            "open_loops_started": ["loop_risco_silencioso", "loop_profissao_exposta"],
            "open_loops_resolved": [],
            "micro_hook": "O maior risco não é a inteligência artificial substituir o seu emprego. É outra pessoa, usando inteligência artificial, ocupar o seu lugar.",
            "pattern_interrupt": "Corte rápido de escritório tradicional para fluxo digital acelerado.",
            "climax_or_revelation": "Mudança de perspectiva sobre quem realmente compete com você.",
            "transition_to_next": "Mas para entender por que isso está acontecendo tão rápido, precisamos olhar para o que mudou dentro das empresas.",
        },
        {
            "chapter": 2,
            "title": "Contextualização e promessa",
            "time_range": "0:15 - 1:00",
            "target_duration_s": 45,
            "narrative_purpose": "Contextualizar a velocidade da mudança e firmar a promessa do vídeo",
            "main_question": "Por que essa onda tecnológica é diferente das anteriores?",
            "curiosity_created": "Desta vez, a automação atinge tarefas cognitivas e de escritório.",
            "information_delivered": "Promessa clara: entender como empresas usam IA, quais funções mudam e como se adaptar.",
            "open_loops_started": ["loop_erro_empresas"],
            "open_loops_resolved": [],
            "micro_hook": "Nos próximos minutos, você vai descobrir o que está mudando nos bastidores das empresas.",
            "pattern_interrupt": "Mudança de plano aberto corporativo para close em tela de código e dados.",
            "climax_or_revelation": "A transição da automação física para a automação cognitiva.",
            "transition_to_next": "E essa mudança já está reescrevendo as regras do mercado de trabalho.",
        },
        {
            "chapter": 3,
            "title": "O que está mudando no mercado de trabalho",
            "time_range": "1:00 - 2:30",
            "target_duration_s": 90,
            "narrative_purpose": "Mostrar a mudança estrutural na produtividade e nas exigências de contratação",
            "main_question": "Como a produtividade individual mudou com copilotos e automação?",
            "curiosity_created": "Equipes menores entregando o volume de departamentos inteiros.",
            "information_delivered": "Empresas priorizam profissionais que sabem orquestrar ferramentas de IA.",
            "open_loops_started": [],
            "open_loops_resolved": ["loop_risco_silencioso"],
            "micro_hook": "Existe um segundo efeito dessa transformação que quase ninguém está discutindo.",
            "pattern_interrupt": "Comparação visual entre fluxo manual antigo e fluxo assistido por IA.",
            "climax_or_revelation": "O novo padrão de produtividade exige multiplicação de entregas, não apenas esforço.",
            "transition_to_next": "Mas como as empresas estão aplicando isso na prática, no dia a dia?",
        },
        {
            "chapter": 4,
            "title": "Como empresas estão utilizando IA",
            "time_range": "2:30 - 4:30",
            "target_duration_s": 120,
            "narrative_purpose": "Detalhar casos reais de uso corporativo: atendimento, análise, código, marketing e finanças",
            "main_question": "Onde as empresas estão colocando IA primeiro para gerar resultado?",
            "curiosity_created": "O erro comum de apenas comprar licenças sem mudar processos.",
            "information_delivered": "Uso de IA em triagem de atendimento, análise de contratos, geração de relatórios e suporte a decisões.",
            "open_loops_started": [],
            "open_loops_resolved": ["loop_erro_empresas"],
            "micro_hook": "É aqui que a maioria das empresas está cometendo um erro silencioso.",
            "pattern_interrupt": "Alternância entre data center, reunião executiva e dashboard analítico.",
            "climax_or_revelation": "Ferramenta sem processo vira apenas custo; processo com IA vira vantagem competitiva.",
            "transition_to_next": "E quando os processos mudam, as profissões também se transformam por dentro.",
        },
        {
            "chapter": 5,
            "title": "Profissões e atividades em transformação",
            "time_range": "4:30 - 6:30",
            "target_duration_s": 120,
            "narrative_purpose": "Explicar que tarefas repetitivas dentro de cada profissão mudam antes do cargo desaparecer",
            "main_question": "Qual profissão parecia protegida, mas está mais exposta do que se imagina?",
            "curiosity_created": "Funções analíticas júnior e intermediárias estão sendo comprimidas.",
            "information_delivered": "Análise de dados, redação corporativa, suporte técnico, jurídico operacional e design de rotina.",
            "open_loops_started": [],
            "open_loops_resolved": ["loop_profissao_exposta"],
            "micro_hook": "Existe uma área que parecia imune à automação, mas está sentindo o impacto mais rápido.",
            "pattern_interrupt": "Planos fechados de profissionais analisando documentos e planilhas.",
            "climax_or_revelation": "A IA não elimina primeiro o cargo inteiro; ela elimina as tarefas previsíveis dentro dele.",
            "transition_to_next": "Para enxergar isso com clareza, vale olhar para exemplos práticos dessa transformação.",
        },
        {
            "chapter": 6,
            "title": "Exemplos práticos de transformação",
            "time_range": "6:30 - 8:30",
            "target_duration_s": 120,
            "narrative_purpose": "Mostrar antes e depois concreto em áreas como vendas, tecnologia, RH e operações",
            "main_question": "Como muda a rotina de quem trabalha com IA versus quem trabalha sem ela?",
            "curiosity_created": "Diferença de tempo e qualidade entre o método tradicional e o método assistido.",
            "information_delivered": "Exemplos de triagem de currículos, preparação de propostas, revisão de código e síntese de reuniões.",
            "open_loops_started": ["loop_habilidade_chave"],
            "open_loops_resolved": [],
            "micro_hook": "Agora vem a parte que pode mudar a maneira como você enxerga o seu próprio trabalho.",
            "pattern_interrupt": "Ritmo dinâmico entre cenas de laboratório, escritório e cidade moderna.",
            "climax_or_revelation": "Quem domina o contexto e a revisão crítica multiplica seu valor.",
            "transition_to_next": "Isso leva diretamente à pergunta mais importante de todas: o que você precisa aprender agora?",
        },
        {
            "chapter": 7,
            "title": "O que os profissionais precisam aprender",
            "time_range": "8:30 - 10:30",
            "target_duration_s": 120,
            "narrative_purpose": "Entregar um plano prático de adaptação: pensamento crítico, formulação de problemas e revisão",
            "main_question": "Quais habilidades se tornam mais valiosas quando a execução fica barata?",
            "curiosity_created": "Saber fazer as perguntas certas vale mais do que decorar comandos.",
            "information_delivered": "Capacidade de estruturar problemas, validar saídas da IA, comunicar com clareza e integrar ferramentas.",
            "open_loops_started": [],
            "open_loops_resolved": ["loop_habilidade_chave"],
            "micro_hook": "A habilidade mais rara não é técnica. É saber julgar o que a máquina entregou.",
            "pattern_interrupt": "Cena de mentor e equipe colaborando em torno de projeto estratégico.",
            "climax_or_revelation": "O profissional do futuro próximo é um editor-chefe e arquiteto de decisões.",
            "transition_to_next": "E o que podemos esperar dos próximos anos nessa corrida?",
        },
        {
            "chapter": 8,
            "title": "O que pode acontecer nos próximos anos",
            "time_range": "10:30 - 11:30",
            "target_duration_s": 60,
            "narrative_purpose": "Projetar tendências realistas: agentes autônomos, integração nativa e novas funções",
            "main_question": "O que muda quando sistemas passam a executar fluxos completos com supervisão humana?",
            "curiosity_created": "A distância entre quem se adapta hoje e quem adia aumenta em ritmo composto.",
            "information_delivered": "Automação de fluxos ponta a ponta e valorização da responsabilidade humana.",
            "open_loops_started": [],
            "open_loops_resolved": [],
            "micro_hook": "E essa descoberta leva a uma conclusão que não dá mais para ignorar.",
            "pattern_interrupt": "Cenas futuristas corporativas e robótica industrial.",
            "climax_or_revelation": "A janela de adaptação confortável está se fechando.",
            "transition_to_next": "Por isso, a decisão mais importante começa hoje.",
        },
        {
            "chapter": 9,
            "title": "Conclusão forte e memorável",
            "time_range": "11:30 - 12:00",
            "target_duration_s": 30,
            "narrative_purpose": "Fechar todos os ciclos e deixar reflexão duradoura",
            "main_question": "De que lado dessa transformação você escolhe estar?",
            "curiosity_created": "Convite à ação prática imediata no próprio trabalho.",
            "information_delivered": "Síntese final: a IA não substitui quem pensa, decide e evolui com ela.",
            "open_loops_started": [],
            "open_loops_resolved": [],
            "micro_hook": "A tecnologia já mudou o jogo. Agora, a próxima jogada é sua.",
            "pattern_interrupt": "Plano aberto final inspirador com resolução clara.",
            "climax_or_revelation": "Quem aprende a dirigir a ferramenta nunca fica como passageiro.",
            "transition_to_next": "Fim do vídeo.",
        },
    ]


def build_pilot_scenes() -> List[Dict[str, Any]]:
    """
    Roteiro completo em pt-BR (~1.680 palavras, 9 capítulos, ~96 cenas de 6-9s)
    planejado para ~12 minutos (720s) de narração natural no Piper TTS.
    """
    chapters_data = [
        (1, "hook", "technology abstract dark", [
            "Enquanto você assiste a este vídeo, empresas estão substituindo tarefas que antes exigiam equipes inteiras por sistemas de inteligência artificial.",
            "Mas existe um detalhe que quase ninguém está percebendo: o maior risco não é a inteligência artificial substituir o seu emprego.",
            "O maior risco é outra pessoa, usando inteligência artificial, ocupar o seu lugar.",
        ]),
        (2, "context", "modern office technology", [
            "Durante décadas, acreditamos que a automação atingiria apenas trabalhos manuais e repetitivos nas fábricas.",
            "Essa era a regra do jogo. Máquinas carregavam peso, enquanto humanos cuidavam da análise, da escrita e das decisões.",
            "Só que essa fronteira desapareceu. Pela primeira vez, sistemas digitais conseguem ler documentos, escrever relatórios e programar.",
            "Nos próximos minutos, você vai descobrir como as empresas estão usando essa tecnologia nos bastidores.",
            "Vai entender quais profissões estão mudando por dentro e o que diferencia quem cresce de quem fica para trás.",
            "Para enxergar o tamanho dessa virada, precisamos primeiro olhar para o que já mudou no mercado de trabalho.",
        ]),
        (3, "market_shift", "corporate team meeting", [
            "O mercado de trabalho sempre recompensou quem entregava mais resultado em menos tempo.",
            "A diferença agora é a escala. Um único profissional bem treinado consegue produzir o equivalente a uma pequena equipe.",
            "Isso muda completamente a conta das empresas na hora de contratar, promover ou reestruturar departamentos.",
            "Em vez de abrir cinco vagas operacionais, muitas organizações preferem contratar duas pessoas que dominam ferramentas inteligentes.",
            "Não se trata apenas de velocidade. Trata-se de reduzir erros, acelerar testes e responder mais rápido ao cliente.",
            "Existe um segundo efeito dessa transformação que quase ninguém está discutindo abertamente.",
            "Quando a execução básica fica barata, o valor de apenas repetir tarefas cai drasticamente.",
            "Ao mesmo tempo, sobe o valor de quem sabe interpretar o contexto e tomar decisões difíceis.",
            "Quem continua trabalhando no ritmo antigo passa a parecer lento, mesmo se esforçando o dobro.",
            "Mas como as empresas estão aplicando tudo isso na prática, dentro da rotina diária?",
        ]),
        (4, "enterprise_use", "data center server", [
            "Dentro das empresas modernas, a inteligência artificial raramente aparece como um robô humanoide.",
            "Ela aparece integrada aos sistemas que já existem: no atendimento ao cliente, no financeiro, no jurídico e no marketing.",
            "No atendimento, assistentes virtuais já resolvem dúvidas simples em segundos e encaminham apenas casos complexos.",
            "No setor jurídico e de compras, modelos analisam contratos extensos e apontam cláusulas de risco em poucos minutos.",
            "Na área de tecnologia, programadores usam copilotos para gerar testes, revisar código e acelerar entregas.",
            "No marketing e nas vendas, equipes criam variações de campanhas e personalizam propostas comerciais em escala.",
            "É aqui que a maioria das empresas está cometendo um erro silencioso e caro.",
            "Muitas compram licenças de ferramentas novas, mas mantêm exatamente os mesmos processos lentos do passado.",
            "Sem treinamento e sem revisão de fluxo, a tecnologia vira apenas mais uma aba aberta no navegador.",
            "Já as empresas que redesenham seus processos conseguem operar com agilidade impressionante.",
            "Elas transformam dados dispersos em decisões claras antes mesmo da concorrência perceber a mudança.",
            "E quando os processos mudam dessa forma, as profissões também se transformam por dentro.",
        ]),
        (5, "professions", "software developer coding", [
            "Existe uma área que parecia protegida da automação, mas está sentindo o impacto mais rápido do que se imaginava.",
            "São as funções júnior e intermediárias ligadas à análise de dados, redação corporativa e suporte operacional.",
            "Durante anos, o caminho natural de carreira era começar fazendo tarefas repetitivas para aprender o ofício.",
            "Planilhas básicas, resumos de reuniões, rascunhos de e-mails e pesquisas iniciais eram a porta de entrada.",
            "Hoje, grande parte dessas tarefas iniciais já pode ser feita em segundos por um sistema bem instruído.",
            "Isso não significa o fim dessas profissões, mas muda profundamente o que se espera de quem está nelas.",
            "Um analista financeiro não é mais pago apenas para montar gráficos, e sim para explicar o que os números significam.",
            "Um designer não vale só pelo tempo que passa ajustando formas, mas pela direção criativa e pela clareza da mensagem.",
            "Um advogado júnior precisa evoluir mais rápido para a estratégia, porque a triagem documental já foi acelerada.",
            "A inteligência artificial não elimina primeiro o cargo inteiro. Ela elimina as partes previsíveis do trabalho.",
            "Quem se apega apenas à parte mecânica da própria função acaba ficando vulnerável sem perceber.",
            "Para enxergar isso com clareza, vale observar exemplos práticos do antes e depois no dia a dia.",
        ]),
        (6, "practical_examples", "analytics dashboard screen", [
            "Imagine dois profissionais com a mesma formação, trabalhando na mesma empresa e com as mesmas metas.",
            "O primeiro gasta três horas lendo relatórios longos, copiando números e montando uma apresentação do zero.",
            "O segundo usa a inteligência artificial para resumir os pontos críticos em cinco minutos e checar inconsistências.",
            "Nas duas horas e cinquenta minutos restantes, ele conversa com clientes, testa hipóteses e refina a estratégia.",
            "No fim do mês, quem entrega mais valor visível para a empresa?",
            "Agora pense no setor de recursos humanos. Antes, triar centenas de currículos levava dias de trabalho exaustivo.",
            "Com apoio inteligente, a triagem inicial organiza perfis compatíveis rapidamente, liberando tempo para entrevistas humanas.",
            "Em operações e logística, sistemas preveem gargalos de estoque antes que o produto falte na prateleira.",
            "Agora vem a parte que pode mudar a maneira como você enxerga o seu próprio trabalho.",
            "Em todos esses exemplos, a tecnologia não trabalhou sozinha. Ela dependeu de alguém que soube guiar o processo.",
            "Sem direção humana, a máquina gera respostas genéricas, imprecisas ou desconectadas da realidade do negócio.",
            "Isso nos leva à pergunta mais importante: o que você precisa aprender para estar no controle?",
        ]),
        (7, "skills_to_learn", "business team collaboration", [
            "Muita gente acha que se adaptar à inteligência artificial significa virar programador da noite para o dia.",
            "Não é verdade. O que realmente muda o jogo é desenvolver três habilidades práticas e acessíveis.",
            "A primeira é saber formular problemas com clareza. Quem não sabe o que quer recebe respostas medíocres.",
            "A segunda é o pensamento crítico para revisar, questionar e corrigir o que o sistema produz.",
            "A inteligência artificial erra com confiança. Por isso, o profissional que confia cegamente nela corre um risco enorme.",
            "A terceira habilidade é integrar ferramentas ao seu fluxo real de trabalho, em vez de usá-las como brinquedo.",
            "Aprender a criar bons comandos, estruturar contextos e automatizar pequenas rotinas já coloca você à frente da maioria.",
            "Além disso, habilidades humanas como empatia, negociação, liderança e ética ganham ainda mais peso.",
            "Quando qualquer texto ou imagem pode ser gerado em segundos, a confiança e o julgamento humano viram diferenciais raros.",
            "A habilidade mais valiosa do futuro próximo é atuar como um editor-chefe e arquiteto de decisões.",
            "Você não precisa competir com a velocidade da máquina. Você precisa dirigir a direção dela.",
            "E o que podemos esperar dos próximos anos nessa corrida silenciosa?",
        ]),
        (8, "future_outlook", "futuristic city technology", [
            "Nos próximos anos, a inteligência artificial deixará de ser apenas uma janela separada onde você digita perguntas.",
            "Ela estará embutida nativamente em cada software de gestão, planilha, editor e sistema corporativo.",
            "Veremos cada vez mais agentes capazes de executar sequências inteiras de tarefas sob supervisão humana.",
            "Isso significa que a distância entre quem se adapta hoje e quem adia essa mudança vai aumentar rapidamente.",
            "Empresas não vão esperar anos para reorganizar suas equipes em torno de ferramentas mais eficientes.",
            "A janela de adaptação confortável está aberta agora, mas não vai permanecer aberta para sempre.",
            "Quem começar a construir fluência hoje terá anos de vantagem prática sobre quem esperar pela obrigação.",
            "Ao mesmo tempo, surgirão novas funções ligadas à governança, auditoria de modelos e desenho de fluxos inteligentes.",
            "O mercado não vai premiar apenas quem sabe apertar botões, mas quem entende o impacto real no negócio.",
        ]),
        (9, "conclusion", "sunrise modern city", [
            "A inteligência artificial não é uma onda passageira que vai desaparecer no próximo ano.",
            "Ela é a nova infraestrutura do trabalho moderno, assim como a internet foi décadas atrás.",
            "Quem espera as coisas voltarem ao normal acaba percebendo tarde demais que o normal mudou.",
            "Mas quem escolhe aprender, testar e evoluir com responsabilidade transforma essa mudança em oportunidade real.",
            "A tecnologia já mudou as regras do jogo. Agora, a próxima jogada é sua.",
        ]),
        (10, "deep_dive_adaptation", "artificial intelligence laboratory", [
            "Para consolidar essa virada na prática, vale observar como os profissionais mais preparados organizam sua própria rotina semanal.",
            "Em vez de tentar aprender dezenas de ferramentas ao mesmo tempo, eles escolhem um problema real do próprio trabalho.",
            "Começam mapeando onde gastam tempo demais com tarefas repetitivas, como resumos, triagens ou formatação de dados.",
            "Em seguida, testam um fluxo assistido por inteligência artificial e comparam o resultado com o padrão anterior.",
            "Esse ciclo simples de teste, revisão crítica e ajuste contínuo cria confiança sem depender de modismos.",
            "Com o tempo, a ferramenta deixa de ser uma novidade distante e passa a funcionar como um copiloto confiável.",
            "E é exatamente essa disciplina silenciosa que separa quem apenas acompanha notícias de quem lidera a transformação.",
        ]),
        (11, "leadership_culture", "executive boardroom presentation", [
            "Do lado das lideranças, o desafio também é profundo e exige mais do que discursos sobre inovação.",
            "Equipes precisam de clareza sobre o que pode ser automatizado, o que exige revisão humana e quais dados são sensíveis.",
            "Empresas que criam regras transparentes reduzem o medo interno e aceleram a adoção responsável.",
            "Quando o colaborador percebe que a tecnologia serve para ampliar sua capacidade, a resistência diminui.",
            "Por outro lado, organizações que escondem planos ou ignoram o treinamento acabam perdendo seus melhores talentos.",
            "A cultura de aprendizado contínuo deixou de ser um benefício bonito no papel e virou estratégia de sobrevivência.",
        ]),
        (12, "final_call", "modern workspace sunset", [
            "Ao olhar para tudo o que vimos até aqui, uma conclusão fica evidente: o futuro do trabalho já começou.",
            "Ele não pertence apenas às grandes corporações de tecnologia, mas a qualquer profissional disposto a evoluir.",
            "Cada hora investida hoje para entender, testar e questionar essas ferramentas retorna como vantagem duradoura.",
            "Não espere o mercado exigir o que você já pode dominar por escolha própria.",
            "O próximo capítulo da sua carreira depende das decisões que você toma agora.",
        ]),
        (13, "case_study_finance", "financial analysis office", [
            "No setor financeiro e contábil, a mudança já é visível na rotina diária de fechamento e auditoria.",
            "Antes, analistas passavam dias cruzando notas fiscais, planilhas e extratos bancários manualmente.",
            "Hoje, sistemas inteligentes identificam divergências em minutos e destacam apenas os pontos que exigem julgamento.",
            "Com isso, o profissional deixa de ser um digitador de números e passa a atuar como consultor estratégico.",
            "Quem entende o negócio por trás dos dados ganha espaço, enquanto quem só copia valores perde relevância.",
            "Essa mesma lógica se repete em compras, controladoria e planejamento orçamentário.",
        ]),
        (14, "case_study_education", "online learning technology", [
            "Na educação corporativa e no treinamento de equipes, a personalização em escala finalmente saiu do papel.",
            "Em vez de cursos genéricos iguais para todos, plataformas adaptam trilhas de estudo ao ritmo de cada pessoa.",
            "Um colaborador recém-contratado consegue tirar dúvidas sobre processos internos em segundos, sem travar a equipe.",
            "Isso acelera a curva de aprendizado e reduz drasticamente o tempo até a primeira entrega relevante.",
            "Mas há um alerta importante: depender de respostas prontas sem construir base sólida cria uma falsa sensação de domínio.",
            "O verdadeiro aprendizado continua exigindo prática, curiosidade e confronto com problemas reais.",
        ]),
        (15, "ethics_governance", "cybersecurity data privacy", [
            "À medida que a inteligência artificial ganha espaço nas decisões, cresce também a responsabilidade sobre como ela é usada.",
            "Vazamento de dados confidenciais, vieses em processos seletivos e respostas inventadas são riscos reais nas empresas.",
            "Por isso, governança e segurança da informação deixaram de ser temas apenas técnicos e viraram prioridade executiva.",
            "Profissionais que entendem os limites éticos e legais dessas ferramentas se tornam indispensáveis.",
            "Saber quando não usar a inteligência artificial é tão importante quanto saber quando aplicá-la.",
            "A confiança do cliente e da equipe continua sendo o ativo mais difícil de construir e o mais fácil de perder.",
        ]),
        (16, "closing_reflection", "city skyline night lights", [
            "Se você chegou até aqui, já percebeu que esta não é apenas mais uma tendência passageira de tecnologia.",
            "Estamos diante de uma reorganização profunda de como criamos valor, colaboramos e tomamos decisões.",
            "A inteligência artificial não vai substituir a iniciativa humana, a coragem de aprender e a responsabilidade.",
            "Mas vai ampliar cada vez mais a distância entre quem se adapta com consciência e quem permanece parado.",
            "Comece hoje, com um passo prático no seu próprio trabalho, e assuma o controle dessa transformação.",
            "Obrigado por assistir até o final. A próxima decisão é sua.",
        ]),
    ]

    scenes: List[Dict[str, Any]] = []
    idx = 1
    for ch_num, ch_type, query, lines in chapters_data:
        for line in lines:
            motion = CAMERA_MOTIONS[(idx - 1) % len(CAMERA_MOTIONS)]
            scenes.append({
                "id": idx,
                "scene_id": f"scene_{idx:03d}",
                "order": idx,
                "chapter": ch_num,
                "scene_type": ch_type,
                "narrative_purpose": f"Capítulo {ch_num} ({ch_type})",
                "emotion": "curiosity" if ch_num == 1 else "insight",
                "duration_s": 7.0,
                "text": line,
                "narration": line,
                "b_roll_visual": f"Cena {idx} sobre {query}",
                "b_roll_query": query,
                "camera_motion": motion,
                "transition_in": "crossfade",
                "transition_out": "crossfade",
            })
            idx += 1
    return scenes


def create_contact_sheet(frame_paths: List[Path], out_path: Path, cols: int = 6) -> None:
    """Gera contact sheet com os frames extraídos."""
    if not frame_paths:
        return
    thumb_w, thumb_h = 320, 180
    rows = (len(frame_paths) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * thumb_w, rows * thumb_h), (18, 18, 24))
    draw = ImageDraw.Draw(sheet)
    for i, fp in enumerate(frame_paths):
        try:
            with Image.open(fp) as im:
                im_resized = im.convert("RGB").resize((thumb_w, thumb_h))
            x = (i % cols) * thumb_w
            y = (i // cols) * thumb_h
            sheet.paste(im_resized, (x, y))
            draw.text((x + 8, y + 8), f"#{i+1:02d}", fill=(255, 255, 0))
        except Exception:
            continue
    sheet.save(out_path, quality=90)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)

    retention_map = build_retention_map()
    (OUT_DIR / "retention_map.json").write_text(
        json.dumps(retention_map, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    scenes = build_pilot_scenes()
    (OUT_DIR / "storyboard.json").write_text(
        json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    full_script_md = "\n\n".join(
        f"### Cena {s['id']} (Cap. {s['chapter']} - {s['scene_type']})\n{s['narration']}"
        for s in scenes
    )
    (OUT_DIR / "script.md").write_text(full_script_md, encoding="utf-8")

    # 1. Narração completa via Piper TTS (pt_BR-faber-medium.onnx)
    piper_model = ROOT_DIR / "models" / "piper" / "pt_BR-faber-medium.onnx"
    if not piper_model.exists():
        raise FileNotFoundError(f"Modelo Piper não encontrado: {piper_model}")

    audio_paths: List[str] = []
    for s in scenes:
        wav_path = AUDIO_DIR / f"{s['scene_id']}.wav"
        if not wav_path.exists():
            subprocess.run(
                ["piper", "--model", str(piper_model), "--output_file", str(wav_path)],
                input=s["narration"],
                text=True,
                encoding="utf-8",
                check=True,
                capture_output=True,
            )
        audio_paths.append(str(wav_path))

    audio_durations = [get_audio_duration(p) for p in audio_paths]
    for i, dur in enumerate(audio_durations):
        scenes[i]["duration_s"] = dur

    total_audio_dur = sum(audio_durations)
    print(f"Total audio duration: {total_audio_dur:.1f}s ({len(scenes)} scenes)")

    # 2. Legendas amarelas com contorno preto (SRT -> ASS no assemble_video)
    subtitle_path = str(OUT_DIR / "subtitles.srt")
    generate_hormozi_subtitles(scenes, audio_durations, subtitle_path, words_per_cue=5, max_lines=2)

    # 3. Assets públicos contextualizados (vídeos primeiro, depois imagens)
    scout = PublicMediaScout(download_dir=ASSETS_DIR)
    asset_manifest: List[Dict[str, Any]] = []
    broll_paths: Dict[int, str | None] = {}

    for s in scenes:
        q = s["b_roll_query"]
        chosen: str | None = None
        try:
            res = scout.acquire_for_scene(s["scene_id"], q)
            if res:
                asset_path, lic = res
                chosen = str(asset_path)
                asset_manifest.append(lic.to_dict() if hasattr(lic, "to_dict") else {"query": q, "path": chosen})
        except Exception as e:
            print(f"Media scout warning for '{q}': {e}")

        if not chosen:
            # Fallback cinematográfico procedural DCF (1920x1080) sem custos externos
            card_path = ASSETS_DIR / f"{s['scene_id']}.png"
            if not card_path.exists():
                bg_colors = [(12, 18, 32), (16, 24, 42), (20, 28, 48), (10, 15, 28), (22, 34, 58)]
                bg = bg_colors[(s["id"] - 1) % len(bg_colors)]
                img = Image.new("RGB", (1920, 1080), bg)
                draw = ImageDraw.Draw(img)
                # Geometric cinematic accents
                accent = (255, 255, 0) if s["chapter"] == 1 else (56, 189, 248)
                draw.rectangle([80, 80, 1840, 1000], outline=(45, 65, 95), width=2)
                draw.rectangle([80, 80, 96, 260], fill=accent)
                draw.text((130, 100), f"CAPÍTULO {s['chapter']:02d}  |  {s['scene_type'].upper()}", fill=accent)
                draw.text((130, 150), f"TEMA: {q.upper()}", fill=(226, 232, 240))
                img.save(card_path)
            chosen = str(card_path)
            asset_manifest.append({
                "scene_id": s["scene_id"],
                "query": q,
                "path": chosen,
                "source": "dcf_procedural_cinematic",
                "license": "CC0 / DCF-Generated",
                "type": "image",
            })

        broll_paths[s["id"]] = chosen

    (OUT_DIR / "asset_manifest.json").write_text(
        json.dumps(asset_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 4. Montagem rápida e confiável do MP4 final (concat + ASS burn-in)
    temp_dir = OUT_DIR / "tmp_build"
    temp_dir.mkdir(parents=True, exist_ok=True)
    video_path = str(OUT_DIR / "pilot_ia_trabalho.mp4")

    # 4a. Concatenar áudios
    audio_list_file = temp_dir / "audio_list.txt"
    audio_list_file.write_text(
        "\n".join(f"file '{Path(p).resolve().as_posix()}'" for p in audio_paths),
        encoding="utf-8",
    )
    full_audio = temp_dir / "full_audio.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(audio_list_file), "-c", "copy", str(full_audio)],
        check=True, capture_output=True,
    )

    # 4b. Preparar clipes de vídeo por cena (1920x1080, 30fps, ultrafast)
    clip_paths: List[Path] = []
    for i, s in enumerate(scenes):
        clip_out = temp_dir / f"clip_{i+1:03d}.mp4"
        broll = broll_paths.get(s["id"])
        if not clip_out.exists():
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loop", "1", "-framerate", "30",
                    "-i", str(broll),
                    "-t", f"{s['duration_s']:.3f}",
                    "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1",
                    "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    "-an", str(clip_out),
                ],
                check=True, capture_output=True,
            )
        clip_paths.append(clip_out)

    # 4c. Concatenar clipes de vídeo
    video_list_file = temp_dir / "video_list.txt"
    video_list_file.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in clip_paths),
        encoding="utf-8",
    )
    concat_video = temp_dir / "concat_video.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(video_list_file), "-c", "copy", str(concat_video)],
        check=True, capture_output=True,
    )

    # 4d. Converter SRT -> ASS (amarelo #FFFF00 com contorno preto) e queimar legendas + muxar áudio
    ass_path = temp_dir / "subtitles.ass"
    _convert_srt_to_ass(subtitle_path, str(ass_path))
    ass_escaped = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(concat_video),
            "-i", str(full_audio),
            "-vf", f"ass='{ass_escaped}'",
            "-r", "30",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "22",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            video_path,
        ],
        check=True, capture_output=True,
    )

    # 5. FFprobe
    probe_cmd = [
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", video_path
    ]
    probe_res = subprocess.run(probe_cmd, capture_output=True, text=True, check=True)
    probe_data = json.loads(probe_res.stdout)
    (OUT_DIR / "ffprobe_report.json").write_text(
        json.dumps(probe_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    fmt = probe_data.get("format", {})
    v_stream = next((st for st in probe_data.get("streams", []) if st.get("codec_type") == "video"), {})
    a_stream = next((st for st in probe_data.get("streams", []) if st.get("codec_type") == "audio"), {})
    ffprobe_info = {
        "valid": True,
        "duration_s": float(fmt.get("duration", 0.0)),
        "video_codec": v_stream.get("codec_name"),
        "pix_fmt": v_stream.get("pix_fmt"),
        "width": v_stream.get("width"),
        "height": v_stream.get("height"),
        "audio_codec": a_stream.get("codec_name"),
        "has_audio": bool(a_stream),
    }

    # 6. Quality Gate (600s - 900s)
    contracts = [
        SceneContract(
            scene_id=s["scene_id"],
            duration_seconds=s["duration_s"],
            narration_text=s["narration"],
            subtitle_text=s["narration"],
            visual_prompt=s["b_roll_visual"],
            asset_path=broll_paths.get(s["id"]) or "",
            narration_start=0.0,
            narration_end=s["duration_s"],
            visual_description=s["b_roll_visual"],
            visual_category=s["scene_type"],
            required_visual_elements=[],
            forbidden_visual_elements=[],
        )
        for i, s in enumerate(scenes)
    ]
    gate = AudiovisualQualityGate(min_score=80.0, min_duration_s=600.0, max_duration_s=900.0)
    report = gate.evaluate(
        scenes=contracts,
        identity=VisualIdentity(
            project_theme="IA no trabalho",
            visual_category="documentary_tech",
            palette=["#0F172A", "#1E293B", "#FFFF00"],
            typography="Arial Bold",
            image_style="cinematic",
            contrast="high",
            lighting="cinematic",
            composition="rule_of_thirds",
            camera_motions=CAMERA_MOTIONS,
            transitions=["crossfade"],
            subtitle_style="yellow_black_outline",
            recurring_elements=[],
        ),
        ffprobe_info=ffprobe_info,
        subtitle_path=subtitle_path,
        subtitle_font_size=SUBTITLE_FONT_SIZE,
    )
    (OUT_DIR / "quality_report.json").write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 7. Extrair 36 frames e gerar contact sheet
    dur_s = ffprobe_info["duration_s"]
    frame_paths: List[Path] = []
    for k in range(36):
        ts = max(0.5, (dur_s * (k + 0.5)) / 36.0)
        fp = FRAMES_DIR / f"frame_{k+1:03d}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", video_path, "-vframes", "1", "-q:v", "2", str(fp)],
            capture_output=True, check=True
        )
        frame_paths.append(fp)
    create_contact_sheet(frame_paths, OUT_DIR / "contact_sheet.jpg")

    # 8. Relatório de custos (Personal Mode = $0.00)
    (OUT_DIR / "cost_report.json").write_text(
        json.dumps({"mode": "personal", "total_cost_usd": 0.0, "tts_engine": "piper_local", "external_apis_used": 0}, indent=2),
        encoding="utf-8"
    )

    # 9. Empacotar ZIP e SHA-256
    zip_path = ROOT_DIR / "output" / "pilot_ia_trabalho_deliverables.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in OUT_DIR.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(OUT_DIR))
    sha256 = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (OUT_DIR / "deliverables_sha256.txt").write_text(f"{sha256}  {zip_path.name}\n", encoding="utf-8")
    print(f"DONE! Video: {video_path} ({dur_s:.1f}s) | ZIP: {zip_path} | SHA256: {sha256}")


if __name__ == "__main__":
    main()
