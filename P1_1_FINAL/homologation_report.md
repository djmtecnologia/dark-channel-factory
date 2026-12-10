# DARK CHANNEL FACTORY — RELATÓRIO DE HOMOLOGAÇÃO P1.1

**Status Final:** `DARK CHANNEL FACTORY — AUDIOVISUAL P1.1 HOMOLOGADA`  
**Projeto de Referência:** `proj_e3d08eb90fc8` ("Como a inteligência artificial está transformando o trabalho nas empresas")

---

## 1. Pendências Corrigidas

1. **Manifestos SHA-256 e ZIP fonte (`dark-channel-factory-p11-source.zip`):**
   - Regerado o pacote fonte limpo a partir dos 440 arquivos rastreados pelo Git (`git ls-files`), excluindo artefatos de build, caches, ambientes virtuais e mídias geradas.
   - Atualizados `zip_manifest.txt` e `dark-channel-factory-p11-source.sha256`.
   - Reaberto o ZIP e validados todos os hashes: **440 entradas, 0 ausentes, 0 divergentes, 0 duplicadas**.
   - **SHA-256 do ZIP final:** `d18c1430c9a5e67b0ec24494c3dea3c3dbebe36307399554aa734a2041e75b5d` (`8.326.418` bytes).

2. **Reprodução da Suíte de Testes em Ambiente Adequado:**
   - Ambiente: Python `3.13.7` com dependências instaladas (incluindo `tenacity`).
   - Comando executado:
     `python -m pytest tests/unit/test_personal_mode_p1.py tests/unit/test_personal_mode_p11.py tests/unit/test_personal_mode_p12.py tests/unit/test_audiovisual_p1.py tests/unit/test_visual_p11.py tests/unit/test_p11_homologation_fixes.py -q`
   - Resultado: **52 coletados, 52 aprovados, 0 reprovados, 0 ignorados** em **41.44s**.

3. **Verificação da Preservação de Legendas (`_clean_and_split`):**
   - Arquivo inspecionado: `agents/video_editor/subtitle_generator.py` (linhas 142–147).
   - Comportamento observado (normalização intencional de apresentação, sem alteração de código):
     - **Preservados:** acentuação portuguesa (`À-ÿ`), números (`0-9`), siglas (`\w`), hífens (`-`), percentuais (`%`) e pontuação (`.`, `,`, `!`, `?`, `;`, `:`).
     - **Removidos intencionalmente:** aspas (`"`, `'`), apóstrofos (`'`), parênteses (`(`, `)`), colchetes (`[`, `]`), chaves (`{`, `}`), `<`, `>`, cifrão (`$`) e barras (`/`, `\`).
   - Confirmado que não há perda de palavras, alteração de ordem, duplicação ou truncamento.

---

## 2. Arquivos Modificados

Nenhum arquivo de código-fonte foi modificado durante esta homologação.

---

## 3. Validação do MP4 Final (`FFprobe`)

- **Arquivo:** `P1_1_FINAL/final_video/proj_e3d08eb90fc8_final.mp4`
- **Codec de Vídeo:** `h264` (High)
- **Resolução:** `1920x1080`
- **Pixel Format:** `yuv420p`
- **FPS:** `30/1` (`30.000` fps)
- **Codec de Áudio:** `aac` (LC), `22050 Hz`, `mono`
- **Duração do Vídeo:** `51.200000s`
- **Duração do Áudio:** `51.177007s`
- **Tamanho:** `8.083.743` bytes
- **SHA-256 do MP4:** `24eaef8b12568accb98660dc722b4c89d94726591428b3bc73309f10a22f2426`

---

## 4. Inspeção dos Cinco Frames Reais

Extraídos diretamente de `proj_e3d08eb90fc8_final.mp4` nos pontos `10%` (5.12s), `30%` (15.36s), `50%` (25.60s), `70%` (35.84s) e `90%` (46.08s) e inspecionados visualmente:

- `frame_10pct.png` (Cena 1 - Rede neural): legenda em 2 linhas legível, sem caixa preta opaca, diagrama completo, dentro da área segura.
- `frame_30pct.png` (Cena 2 - Fluxo Entrada -> IA + Regras -> Validação -> Entrega): legenda em 2 linhas legível, diagrama completo, sem sobreposição.
- `frame_50pct.png` (Cena 3 - Colaboração Equipe Humana <-> Inteligência Artificial): legenda em 2 linhas legível, diagrama completo, sem truncamento.
- `frame_70pct.png` (Cena 4 - Gráfico de barras T1..T5): legenda em 2 linhas legível, gráfico completo, sem texto cortado.
- `frame_90pct.png` (Cena 5 - Horizonte tecnológico concêntrico): legenda em 2 linhas legível, diagrama completo, coerente com a narrativa.

---

## 5. Limitações Conhecidas

- A função `_clean_and_split()` realiza normalização de apresentação removendo símbolos como `$`, `/`, aspas e parênteses; não se trata de preservação literal de 100% dos caracteres especiais, mas preserva integralmente as palavras, números, acentuação pt-BR, percentuais e pontuação principal.
