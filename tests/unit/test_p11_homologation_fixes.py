"""
Testes obrigatórios de homologação P1.1:
1. Resolução explícita 1920x1080 no cabeçalho [Script Info] do ASS.
2. Preservação integral do texto das legendas em blocos de até 2 linhas.
3. Quality Gate diferenciando geometria do contrato vs rendered_visual_overlap: NOT_VERIFIED.
"""
from __future__ import annotations

from pathlib import Path
from PIL import Image

from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import SceneContract, VisualIdentity
from agents.video_editor.subtitle_generator import _wrap_subtitle_lines, generate_hormozi_subtitles
from agents.video_editor.video_assembler import _apply_hormozi_style


def _parse_srt_blocks(srt_text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    for raw_block in srt_text.strip().split("\n\n"):
        lines = [ln.strip() for ln in raw_block.splitlines() if ln.strip()]
        if len(lines) >= 3 and "-->" in lines[1]:
            blocks.append(lines[2:])
    return blocks


def test_ass_header_sets_1920x1080_without_duplicates(tmp_path: Path) -> None:
    ass_file = tmp_path / "sample.ass"
    ass_file.write_text(
        "[Script Info]\n"
        "Title: Sample\n"
        "ScriptType: v4.00+\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,3,1,0,2,10,10,10,1\n",
        encoding="utf-8",
    )

    _apply_hormozi_style(str(ass_file))
    result = ass_file.read_text(encoding="utf-8")

    assert result.count("PlayResX: 1920") == 1
    assert result.count("PlayResY: 1080") == 1
    assert "PlayResX:" in result
    assert "PlayResY:" in result
    assert "ScriptType: v4.00+" in result
    # Fonte 52 e BorderStyle=1 preservados
    style_lines = [ln for ln in result.splitlines() if ln.startswith("Style: Default,")]
    assert len(style_lines) == 1
    fields = style_lines[0].split(",")
    assert fields[2] == "52"
    assert fields[15] == "1"


def test_ass_header_replaces_existing_or_duplicate_playres(tmp_path: Path) -> None:
    ass_file = tmp_path / "dup.ass"
    ass_file.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 384\n"
        "PlayResX: 640\n"
        "PlayResY: 288\n\n"
        "[V4+ Styles]\n"
        "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1\n",
        encoding="utf-8",
    )

    _apply_hormozi_style(str(ass_file))
    result = ass_file.read_text(encoding="utf-8")

    assert result.count("PlayResX:") == 1
    assert result.count("PlayResY:") == 1
    assert "PlayResX: 1920" in result
    assert "PlayResY: 1080" in result


def test_subtitle_wrapping_preserves_all_words_and_two_lines_per_block(tmp_path: Path) -> None:
    cases = [
        "Texto curto.",
        "Este texto cabe perfeitamente em duas linhas curtas de legenda.",
        (
            "A inteligência artificial está transformando profundamente a operação das empresas "
            "modernas em todo o Brasil, aumentando produtividade, reduzindo custos operacionais "
            "e exigindo governança clara."
        ),
        "Supercalifragilisticexpialidociouspalavraenorme continua funcionando normalmente.",
        "Acentuação: ação, coração, órgão, Antônio, café, você, público, ênfase.",
        "Pontuação: olá! Tudo bem? Sim; claro: vamos lá - agora.",
        "Números e siglas: ROI de 150% em 2026 com IA, API e KPIs.",
        " ".join(f"palavra{i}" for i in range(1, 45)),
    ]

    for idx, text in enumerate(cases):
        srt_path = tmp_path / f"sub_{idx}.srt"
        generate_hormozi_subtitles(
            scenes=[{"text": text}],
            audio_durations=[12.0],
            output_path=str(srt_path),
            words_per_cue=30,
            max_chars_per_line=36,
            max_lines=2,
        )
        blocks = _parse_srt_blocks(srt_path.read_text(encoding="utf-8"))
        assert len(blocks) >= 1
        for block_lines in blocks:
            assert len(block_lines) <= 2

        reconstructed_words = " ".join(" ".join(b) for b in blocks).split()
        expected_words = text.split()
        assert reconstructed_words == expected_words

    # _wrap_subtitle_lines também não pode descartar palavras quando chamado diretamente
    wrapped = _wrap_subtitle_lines("um dois três quatro cinco seis sete oito nove dez", max_chars_per_line=12, max_lines=2)
    assert wrapped.split() == "um dois três quatro cinco seis sete oito nove dez".split()


def _make_valid_image(path: Path) -> str:
    img = Image.new("RGB", (1920, 1080), (15, 25, 45))
    # Adiciona variação para não falhar no stddev >= 6.0
    for x in range(100, 500):
        for y in range(100, 300):
            img.putpixel((x, y), (220, 180, 60))
    img.save(path)
    return str(path)


def _make_scene(
    img_path: str,
    primary=(80, 80, 1200, 820),
    text_reg=(1240, 120, 1840, 820),
    sub_reg=(160, 880, 1760, 1030),
) -> SceneContract:
    return SceneContract(
        scene_id="scene_01",
        narration_text="A IA transforma processos.",
        narration_start=0.0,
        narration_end=5.0,
        duration_seconds=5.0,
        visual_description="Diagrama corporativo",
        visual_prompt="corporate diagram",
        visual_category="corporate",
        visual_style="corporate_dark",
        required_visual_elements=["diagram"],
        forbidden_visual_elements=[],
        asset_path=img_path,
        asset_match_score=95.0,
        primary_visual_region=primary,
        text_region=text_reg,
        subtitle_region=sub_reg,
    )


def test_quality_gate_geometry_and_not_verified_status(tmp_path: Path) -> None:
    img_path = _make_valid_image(tmp_path / "ok.png")
    identity = VisualIdentity(
        project_theme="IA nas empresas",
        visual_category="corporate",
        palette={"bg": "#0F172A"},
        typography="Inter",
        contrast="high",
        lighting="studio",
        composition="balanced",
        image_style="corporate_dark",
        camera_motions=["static"],
        transitions=["fade"],
        subtitle_style="hormozi",
        recurring_elements=[],
    )
    ffprobe = {
        "valid": True,
        "video_codec": "h264",
        "pix_fmt": "yuv420p",
        "audio_codec": "aac",
        "width": 1920,
        "height": 1080,
        "has_audio": True,
        "duration_s": 5.0,
    }
    gate = AudiovisualQualityGate()

    # 6. Geometria correta, mas validação visual renderizada não executada
    ok_report = gate.evaluate([_make_scene(img_path)], identity, ffprobe, require_cta=False)
    assert ok_report.approved is True
    assert ok_report.contract_geometry_verified is True
    assert ok_report.rendered_visual_overlap == "NOT_VERIFIED"
    assert any("NOT_VERIFIED" in w for w in ok_report.warnings)

    # 1. Sobreposição entre legenda e região visual principal
    overlap_primary = gate.evaluate(
        [_make_scene(img_path, primary=(100, 100, 1200, 950), sub_reg=(160, 880, 1760, 1030))],
        identity,
        ffprobe,
    )
    assert overlap_primary.approved is False
    assert any("elemento principal" in b for b in overlap_primary.blocking_issues)

    # 2. Elemento fora da safe area / tela
    out_of_bounds = gate.evaluate(
        [_make_scene(img_path, primary=(-10, 80, 1200, 820))],
        identity,
        ffprobe,
    )
    assert out_of_bounds.approved is False
    assert any("fora da tela" in b for b in out_of_bounds.blocking_issues)

    # 3. Região de legenda inválida
    invalid_sub = gate.evaluate(
        [_make_scene(img_path, sub_reg=(1760, 880, 160, 1030))],
        identity,
        ffprobe,
    )
    assert invalid_sub.approved is False
    assert any("subtitle_region" in b for b in invalid_sub.blocking_issues)

    # 4. Texto fora da região reservada / sobreposição legenda x texto
    overlap_text = gate.evaluate(
        [_make_scene(img_path, text_reg=(1200, 120, 1840, 950), sub_reg=(160, 880, 1760, 1030))],
        identity,
        ffprobe,
    )
    assert overlap_text.approved is False
    assert any("texto descritivo" in b for b in overlap_text.blocking_issues)

    # 5. Contrato sem informações suficientes
    no_asset = gate.evaluate([_make_scene("")], identity, ffprobe)
    assert no_asset.approved is False
    assert len(no_asset.blocking_issues) > 0
