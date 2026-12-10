"""CLI local do Personal Mode (DCF_MODE=personal)."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Optional, Sequence

from personal_mode.config import PersonalModeConfig
from personal_mode.cost_tracker import CostTracker
from personal_mode.store import PersonalProjectStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="personal_mode",
        description="Dark Channel Factory — Personal Mode CLI",
    )
    parser.add_argument("--data-dir", default=None, help="Diretório base de dados locais")
    sub = parser.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new", help="Criar novo projeto")
    p_new.add_argument("--topic", default=None, help="Tema do vídeo (opcional se --auto-topic)")
    p_new.add_argument("--auto-topic", action="store_true", help="Selecionar tema autonomamente via Topic Intelligence Engine")
    p_new.add_argument("--niche", default="tecnologia", help="Nicho principal do canal para seleção autônoma")
    p_new.add_argument("--sub-niches", default="", help="Subnichos separados por vírgula")
    p_new.add_argument("--country", default="BR", help="País/região do canal (ex: BR, US)")
    p_new.add_argument("--language", default=None, help="Idioma (ex: pt-BR, en-US)")
    p_new.add_argument("--duration", type=int, default=None, help="Duração desejada em segundos")
    p_new.add_argument("--video-type", default=None, help="Tipo de vídeo")
    p_new.add_argument("--style", default=None, help="Estilo visual")
    p_new.add_argument("--audience", default=None, help="Público-alvo")
    p_new.add_argument("--notes", default="", help="Observações opcionais")
    p_new.add_argument("--max-cost", type=float, default=None, help="Limite de gasto em USD")

    p_list = sub.add_parser("list", help="Listar projetos recentes")
    p_list.add_argument("--limit", type=int, default=20)

    p_show = sub.add_parser("show", help="Mostrar detalhes de um projeto")
    p_show.add_argument("project_id")

    p_approve = sub.add_parser("approve", help="Aprovar projeto em AWAITING_APPROVAL")
    p_approve.add_argument("project_id")

    p_reject = sub.add_parser("reject", help="Rejeitar projeto em AWAITING_APPROVAL")
    p_reject.add_argument("project_id")
    p_reject.add_argument("--reason", default="")

    p_run = sub.add_parser("run", help="Executar pipeline audiovisual até gerar o MP4")
    p_run.add_argument("project_id")

    sub.add_parser("config", help="Exibir configuração efetiva do Personal Mode")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = PersonalModeConfig.from_env(args.data_dir)
    cfg.ensure_directories()
    store = PersonalProjectStore(cfg.db_path)

    if args.command == "config":
        print(json.dumps(cfg.to_safe_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "new":
        language = args.language if args.language is not None else cfg.default_language
        duration = args.duration if args.duration is not None else cfg.default_duration_s
        video_type = args.video_type if args.video_type is not None else cfg.default_video_type
        visual_style = args.style if args.style is not None else cfg.default_visual_style
        audience = args.audience if args.audience is not None else cfg.default_target_audience
        max_cost = args.max_cost if args.max_cost is not None else cfg.max_cost_per_video_usd
        if max_cost <= 0:
            raise ValueError("max_cost deve ser maior que zero")
        topic = args.topic
        selected_brief = None
        if not topic or args.auto_topic:
            from topic_intelligence import ChannelEditorialProfile, TopicHistoryStore, TopicIntelligenceEngine

            sub_niches = [s.strip() for s in args.sub_niches.split(",") if s.strip()]
            profile = ChannelEditorialProfile(
                channel_id="personal_mode_default",
                channel_name="Personal Mode Channel",
                primary_niche=args.niche,
                sub_niches=sub_niches,
                target_audience=audience,
                language=language,
                country=args.country,
            )
            history = TopicHistoryStore(cfg.data_dir / "topic_history.db")
            engine = TopicIntelligenceEngine(history_store=history)
            report = engine.select_best_topic(profile)
            if not report.chosen_topic:
                print(json.dumps({"error": "auto_topic_unavailable", "reason": report.blocked_reason}, ensure_ascii=False, indent=2))
                return 2
            topic = report.chosen_topic
            selected_brief = report.script_brief
        proj = store.create_project(
            topic=topic,
            language=language,
            duration=duration,
            video_type=video_type,
            visual_style=visual_style,
            target_audience=audience,
            notes=args.notes,
            max_cost_usd=max_cost,
            script_brief=selected_brief,
        )
        print(json.dumps(proj.__dict__, ensure_ascii=False, indent=2))
        return 0

    if args.command == "list":
        projects = store.list_projects(limit=args.limit)
        print(json.dumps([p.__dict__ for p in projects], ensure_ascii=False, indent=2))
        return 0

    if args.command == "show":
        proj = store.get_project(args.project_id)
        if proj is None:
            print(f"Projeto não encontrado: {args.project_id}", file=sys.stderr)
            return 1
        tracker = CostTracker(store)
        payload = dict(proj.__dict__)
        payload["costs"] = tracker.list_costs(args.project_id)
        payload["failures"] = store.get_failures(args.project_id)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.command == "approve":
        proj = store.approve_project(args.project_id)
        print(json.dumps(proj.__dict__, ensure_ascii=False, indent=2))
        return 0

    if args.command == "reject":
        proj = store.reject_project(args.project_id, reason=args.reason)
        print(json.dumps(proj.__dict__, ensure_ascii=False, indent=2))
        return 0

    if args.command == "run":
        from personal_mode.pipeline import run_personal_pipeline
        result = run_personal_pipeline(store=store, cfg=cfg, project_id=args.project_id)
        print(json.dumps(result.__dict__, ensure_ascii=False, indent=2, default=str))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
