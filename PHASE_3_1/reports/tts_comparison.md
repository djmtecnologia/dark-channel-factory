# Comparativo de Motores TTS Locais — Fase 3.1

## 1. Texto de Referência Utilizado
Arquivo: `PHASE_3_1/audio_tests/reference_text.txt` (296 caracteres, português brasileiro).

## 2. Mecanismos Avaliados
| Mecanismo | Status | Arquivo Gerado | Execução | Observações Técnicas |
|---|---|---|---|---|
| **Windows SAPI5** | Disponível | `sapi5.wav` (1.298.674 bytes) | Local (COM/SAPI5) | Inteligível, porém entonação mecânica e ritmo monótono. |
| **Piper TTS (`pt_BR-faber-medium`)** | Disponível | `piper.wav` (843.308 bytes) | Local (ONNX CPU) | Modelo neural pt-BR (63 MB, licença MIT). Síntese em ~20,7s (incluindo carga inicial). |
| **Kokoro TTS** | Não instalado | — | — | Pacote não instalado e sem voz pt-BR nativa equivalente leve no ambiente. |
| **Edge-TTS** | Indisponível (HTTP 403) | — | Remoto (WebSocket) | `WSServerHandshakeError: 403, message='Invalid response status'` em `wss://speech.platform.bing.com/...`. |

## 3. Avaliação Perceptiva (Critérios e Pesos)
- **Naturalidade (30%)**: Piper neural apresenta prosódia contínua superior ao SAPI5.
- **Pronúncia pt-BR (25%)**: Piper `pt_BR-faber-medium` pronuncia acentuação e fonemas nasais do português brasileiro com clareza.
- **Entonação (20%)**: Piper modula melhor finais de frase e vírgulas; SAPI5 mantém curva plana.
- **Ritmo e pausas (15%)**: Piper respeita pontuação com pausas mais orgânicas.
- **Clareza (10%)**: Ambos inteligíveis, sem clipping.

*Nota: A avaliação perceptiva final da narração do vídeo piloto v2 será consolidada após a audição da faixa completa.*

## 4. Decisão de Implementação
- **Motor Principal Local**: **Piper TTS (`pt_BR-faber-medium.onnx`)** integrado em `personal_mode/pipeline.py` (`_synthesize_piper_wav`) após tentativa de `edge-tts`.
- **Fallback Preservado**: **Windows SAPI5** mantido integralmente como fallback automático caso o modelo Piper não esteja presente ou falhe.
- **Custo Externo**: US$ 0,00.
