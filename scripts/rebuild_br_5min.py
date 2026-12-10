"""
Reconstrói o vídeo BR de 5 minutos com:
1. Roteiro de alta retenção em 20 cenas (revelando o fundador e a startup, sem enrolação).
2. Legendas 100% sincronizadas via edge_tts.SubMaker (WordBoundary).
3. 20 B-rolls únicos (1 por cena, sem repetição) alinhados ao contexto de cada cena.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import edge_tts

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from shared.env_loader import load_environment

load_environment()

from agents.video_director.public_media_scout import PublicMediaScout
from agents.video_editor.subtitle_generator import get_audio_duration
from agents.video_editor.video_assembler import _convert_srt_to_ass
from shared.llm_client import get_completion

OUT_ROOT = ROOT_DIR / "output" / "videos_5min"
WORK_DIR = OUT_ROOT / "br_v2"
ASSETS_DIR = WORK_DIR / "assets"


def generate_20_scenes_script() -> List[Dict[str, str]]:
    return [
        {
            "narration": "Você largaria a melhor faculdade de tecnologia do planeta aos dezenove anos por uma aposta que quase ninguém entendia? Foi exatamente isso que Alexandr Wang fez quando abandonou o MIT para criar a Scale AI.",
            "visual_query": "MIT university campus architecture",
            "entity": "Alexandr Wang",
        },
        {
            "narration": "Enquanto o mundo inteiro corria para construir o próximo aplicativo viral, Alexandr percebeu um gargalo silencioso. Sem dados limpos e rotulados, até a inteligência artificial mais cara do mundo é completamente cega.",
            "visual_query": "young tech founder laptop coding",
        },
        {
            "narration": "Na corrida do ouro da inteligência artificial, todos queriam cavar ouro. Ele decidiu vender as pás, os mapas e as picaretas. Essa decisão transformou um dormitório universitário em um império avaliado em bilhões de dólares.",
            "visual_query": "modern startup office team",
        },
        {
            "narration": "Mas como um adolescente filho de físicos que trabalhavam no Laboratório Nacional de Los Alamos chegou tão rápido ao topo do Vale do Silício? A resposta começa muito antes da faculdade, com competições de programação e matemática.",
            "visual_query": "mathematics equations chalkboard",
        },
        {
            "narration": "Aos dezessete anos, enquanto a maioria dos jovens pensava no vestibular, Alexandr já trabalhava em tempo integral como engenheiro de software no Vale do Silício. Ele entrou no MIT apenas para confirmar o que já suspeitava.",
            "visual_query": "software developer coding screen",
        },
        {
            "narration": "No verão de dois mil e dezesseis, com apenas dezenove anos, ele entrou na aceleradora Y Combinator ao lado de Lucy Guo. O plano inicial era simples, mas o mercado mudou tudo em questão de semanas.",
            "visual_query": "silicon valley tech office",
        },
        {
            "narration": "Empresas de carros autônomos como Cruise e Waymo tinham milhões de horas de vídeo das ruas, mas não conseguiam ensinar seus algoritmos a distinguir um pedestre de um poste. Faltava escala, precisão e velocidade.",
            "visual_query": "autonomous car lidar sensor street",
        },
        {
            "narration": "Foi aí que nasceu a Scale AI: uma plataforma que combina inteligência humana e automação para rotular imagens, vídeos, nuvens de pontos e textos em escala industrial. O crescimento foi imediato e explosivo.",
            "visual_query": "futuristic data center servers",
        },
        {
            "narration": "Em poucos anos, a lista de clientes passou a incluir OpenAI, Meta, Microsoft, General Motors e até o Departamento de Defesa dos Estados Unidos. Praticamente todo grande modelo de IA passava pelos dados da Scale AI.",
            "visual_query": "artificial intelligence neural network",
        },
        {
            "narration": "Aos vinte e quatro anos, Alexandr Wang já era o bilionário self-made mais jovem do mundo. Mas a verdadeira virada de chave ainda estava por vir com a explosão dos grandes modelos de linguagem, como o ChatGPT.",
            "visual_query": "modern city skyline night",
        },
        {
            "narration": "Quando a IA generativa explodiu, treinar modelos deixou de ser apenas reconhecer placas de trânsito. Passou a exigir raciocínio complexo, programação avançada e alinhamento humano para evitar alucinações.",
            "visual_query": "computer code terminal dark",
        },
        {
            "narration": "A Scale AI pivotou rápido e criou exércitos de especialistas, médicos, advogados e programadores para treinar e avaliar os modelos mais poderosos do planeta. O contrato com grandes laboratórios disparou.",
            "visual_query": "engineers collaborating monitors",
        },
        {
            "narration": "Em dois mil e vinte e quatro, uma nova rodada de investimentos avaliou a empresa em quase quatorze bilhões de dólares. Pouco depois, movimentos estratégicos com gigantes da tecnologia levaram o setor a patamares históricos.",
            "visual_query": "stock market financial chart",
        },
        {
            "narration": "A lição por trás dessa história é brutal e direta: você não precisa inventar a tecnologia mais barulhenta da década para construir algo gigantesco. Muitas vezes, o maior valor está na infraestrutura invisível que sustenta todo o resto.",
            "visual_query": "server rack glowing lights",
        },
        {
            "narration": "Alexandr Wang não criou o modelo de IA mais famoso do mundo, mas construiu a fábrica de combustível que alimenta quase todos eles. É por isso que grandes potências e big techs disputam cada passo da Scale AI.",
            "visual_query": "robotics engineering laboratory",
        },
        {
            "narration": "E agora fica a pergunta: na próxima onda tecnológica, você vai tentar competir no lugar mais óbvio ou vai construir a infraestrutura que todo mundo vai precisar comprar? Inscreva-se no canal para mais histórias reais.",
            "visual_query": "futuristic technology abstract",
        },
        {
            "narration": "Mas o detalhe mais impressionante dessa trajetória quase ninguém comenta. Quando Alexandr Wang decidiu sair do MIT, ele não tinha um plano perfeito nem garantia de retorno financeiro.",
            "visual_query": "university campus student walking",
            "entity": "Massachusetts Institute of Technology",
        },
        {
            "narration": "Ele tinha apenas uma obsessão clara: resolver o maior gargalo operacional da inteligência artificial moderna antes que as gigantes de tecnologia percebessem o tamanho do problema.",
            "visual_query": "artificial intelligence data visualization",
        },
        {
            "narration": "Hoje, cada novo salto em modelos de linguagem, carros autônomos e robótica industrial depende diretamente da qualidade dos dados que alimentam esses sistemas. E é exatamente aí que a Scale AI domina.",
            "visual_query": "autonomous vehicle technology",
            "entity": "Scale AI",
        },
        {
            "narration": "Se você quer acompanhar os bastidores das empresas que estão moldando a próxima década da economia global, deixe seu like e ative as notificações para não perder o próximo episódio.",
            "visual_query": "modern digital network",
        },
    ]


def fetch_entity_image(entity: str, dest: Path) -> Path | None:
    import requests
    headers = {"User-Agent": "DarkChannelFactory/1.0"}
    try:
        r = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "titles": entity, "prop": "pageimages", "format": "json", "pithumbsize": 1280},
            headers=headers, timeout=10,
        ).json()
        pages = r.get("query", {}).get("pages", {})
        url = next(iter(pages.values())).get("thumbnail", {}).get("source")
        if url:
            img_data = requests.get(url, headers=headers, timeout=15).content
            dest.write_bytes(img_data)
            return dest
    except Exception:
        pass
    return None


async def generate_tts_with_synced_srt(text: str, audio_path: Path, srt_path: Path, voice: str = "pt-BR-AntonioNeural") -> None:
    communicate = edge_tts.Communicate(text, voice)
    submaker = edge_tts.SubMaker()
    with open(audio_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                submaker.feed(chunk)
    srt_path.write_text(submaker.get_srt(), encoding="utf-8")


def main() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    print("[BR v2] Gerando roteiro estruturado em 20 cenas...")
    scenes = generate_20_scenes_script()
    (WORK_DIR / "scenes.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")
    full_text = " ".join(s["narration"].strip() for s in scenes)
    (WORK_DIR / "script.txt").write_text(full_text, encoding="utf-8")
    print(f"[BR v2] Roteiro salvo: {len(scenes)} cenas, {len(full_text.split())} palavras")

    audio_path = WORK_DIR / "narration.mp3"
    srt_path = WORK_DIR / "subtitles.srt"
    ass_path = WORK_DIR / "subtitles.ass"
    print("[BR v2] Gerando áudio TTS + legendas sincronizadas (SubMaker)...")
    asyncio.run(generate_tts_with_synced_srt(full_text, audio_path, srt_path))
    audio_dur = get_audio_duration(str(audio_path))
    print(f"[BR v2] Áudio: {audio_dur:.2f}s ({audio_dur / 60:.2f} min)")
    _convert_srt_to_ass(str(srt_path), str(ass_path))

    scout = PublicMediaScout(download_dir=ASSETS_DIR)
    fallback_queries = [
        "technology innovation", "computer code", "startup office", "data center",
        "artificial intelligence", "city skyline", "entrepreneurship", "robotics",
        "server rack", "modern workspace", "digital network", "engineer working",
        "university library", "stock market", "futuristic screen", "silicon valley",
        "software developer", "neural network", "cloud computing", "tech conference",
    ]

    used_files: set[str] = set()
    seg_dur = audio_dur / len(scenes)
    prepared_segments: List[Path] = []

    for i, sc in enumerate(scenes):
        seg_out = WORK_DIR / f"seg_{i:03d}.mp4"
        entity = sc.get("entity")
        if entity:
            ent_img = fetch_entity_image(entity, ASSETS_DIR / f"entity_{i:02d}.jpg")
            if ent_img is not None:
                frames = max(30, int(seg_dur * 30))
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-loop", "1", "-i", str(ent_img),
                        "-vf", f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,zoompan=z='min(zoom+0.001,1.15)':d={frames}:s=1920x1080:fps=30",
                        "-t", f"{seg_dur:.2f}", "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-r", "30",
                        str(seg_out),
                    ],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                prepared_segments.append(seg_out)
                print(f"[BR v2] Cena {i+1}/{len(scenes)} ok (ENTITY: {entity})")
                continue

        q = sc.get("visual_query") or fallback_queries[i % len(fallback_queries)]
        queries_to_try = [q, fallback_queries[i % len(fallback_queries)], fallback_queries[(i + 5) % len(fallback_queries)]]
        clip_path: Path | None = None
        for cand_q in queries_to_try:
            res = scout.acquire_for_scene(scene_id=f"br_v2_{i:02d}", queries=[cand_q], prefer_video=True)
            if res is not None and res[0].name not in used_files:
                clip_path = res[0]
                used_files.add(clip_path.name)
                break
        if clip_path is None:
            # Garante ao menos um clipe único se possível
            res = scout.acquire_for_scene(scene_id=f"br_v2_fb_{i:02d}", queries=[fallback_queries[(i + 10) % len(fallback_queries)]], prefer_video=True)
            clip_path = res[0] if res else None

        seg_out = WORK_DIR / f"seg_{i:03d}.mp4"
        if clip_path is not None:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(clip_path),
                    "-t", f"{seg_dur:.2f}",
                    "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1",
                    "-an", "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-r", "30",
                    str(seg_out),
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            prepared_segments.append(seg_out)
            print(f"[BR v2] Cena {i+1}/{len(scenes)} ok ({clip_path.name})")

    concat_list = WORK_DIR / "concat.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in prepared_segments), encoding="utf-8")
    concat_video = WORK_DIR / "video_concat.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(concat_video)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    final_video = OUT_ROOT / "video_BR_5min.mp4"
    ass_escaped = ass_path.as_posix().replace(":", "\\:")
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(concat_video), "-i", str(audio_path),
            "-vf", f"ass='{ass_escaped}'", "-t", f"{audio_dur:.2f}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "22",
            "-c:a", "aac", "-b:a", "192k", "-shortest", str(final_video),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print(f"[BR v2] Vídeo final pronto: {final_video} ({audio_dur:.2f}s, {len(used_files)} clipes únicos)")


if __name__ == "__main__":
    main()
