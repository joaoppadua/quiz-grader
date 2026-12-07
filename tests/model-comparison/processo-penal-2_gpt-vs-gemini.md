# Comparação de modelos — Processo Penal 2 (2026.1)

Correção assistida por LLM da **mesma** prova (28 respostas, 2 questões, escala 0–100), com o mesmo gabarito (`grading_key_pp2.yml`), prompt de sistema e parâmetros — variando apenas o `--model`. Alunos anonimizados (`S01…S28`, na ordem do CSV); **sem PII**. Gerado em 2026-07-08.

## Decisão (2026-07-08)

- **Primário: `gemini/gemini-3.5-flash`** — nas questões revisadas manualmente, foi o que mais se aproximou das notas desejadas pelo professor.
- **Fallback OpenAI: `gpt-5.5`** (substitui o `gpt-5.4`) — fica entre o `gpt-5.4` e o Gemini, e bem mais perto do Gemini (|Δ| médio 8.7 → 4.9; dispersão menor, σ 7.6). É um modelo de *reasoning* que só aceita a temperatura padrão; o corretor trata isso sozinho (ver `_complete` em `grade.py`).

- **2026-12-07:** desde esta data a correção usa **dois modelos** (`gemini/gemini-4-carbon` + `openai/gpt-6.2-astra`) com revisão do professor nas divergências, o que substitui a escolha de "um modelo por turma" acima.

## Agregado (nota total, 0–100)

| Modelo | média | mediana | mín | máx | σ |
|---|---|---|---|---|---|
| `gpt-5.4` | 79.1 | 79.5 | 56 | 95 | 9.2 |
| `gpt-5.5` | 84.1 | 83.0 | 63 | 100 | 7.6 |
| `gemini/gemini-3.5-flash` (primário) | 87.8 | 85.0 | 65 | 100 | 9.2 |

## Proximidade com o Gemini (a referência de nota escolhida)

- |Δ| médio ao Gemini: **`gpt-5.4` 8.7** · **`gpt-5.5` 4.9** (viés -8.6 → -3.6).
- `gpt-5.5` dentro de ±3 pts do Gemini em **13/28** alunos.
- Tanto o `gpt-5.5` quanto o Gemini são mais generosos que o `gpt-5.4` sobretudo na **Q2** (a questão mais difícil).

## Por aluno (nota total; ordenado por |Δ `gpt-5.4` − Gemini|)

| Aluno | gpt-5.4 | gpt-5.5 | Gemini | Δ(5.5−GEM) |
|---|---|---|---|---|
| S15 | 78 | 83 | 98 | -15 |
| S26 | 66 | 74 | 86 | -12 |
| S24 | 81 | 86 | 100 | -14 |
| S17 | 60 | 72 | 77 | -5 |
| S04 | 74 | 85 | 90 | -5 |
| S22 | 85 | 87 | 98 | -11 |
| S01 | 74 | 80 | 85 | -5 |
| S12 | 74 | 80 | 85 | -5 |
| S13 | 70 | 83 | 80 | +3 |
| S16 | 90 | 91 | 100 | -9 |
| S03 | 86 | 88 | 95 | -7 |
| S08 | 56 | 63 | 65 | -2 |
| S19 | 91 | 94 | 100 | -6 |
| S23 | 86 | 83 | 95 | -12 |
| S02 | 80 | 82 | 88 | -6 |
| S10 | 92 | 96 | 100 | -4 |
| S21 | 74 | 82 | 82 | +0 |
| S11 | 94 | 100 | 100 | +0 |
| S20 | 74 | 80 | 80 | +0 |
| S25 | 80 | 86 | 85 | +1 |
| S27 | 95 | 100 | 100 | +0 |
| S05 | 76 | 82 | 80 | +2 |
| S07 | 76 | 81 | 80 | +1 |
| S18 | 82 | 84 | 85 | -1 |
| S09 | 78 | 86 | 80 | +6 |
| S06 | 84 | 86 | 85 | +1 |
| S28 | 79 | 81 | 78 | +3 |
| S14 | 80 | 81 | 80 | +1 |

## Leitura

`gpt-5.4` é o mais rigoroso; `gemini-3.5-flash` o mais generoso (vários 100); `gpt-5.5` fica no meio, mais perto do Gemini e com notas menos dispersas. Escolha um modelo e mantenha-o para uma turma (justiça entre alunos). As notas são *sugestões*; a nota final é do professor.

## Reprodutibilidade

```
python grade.py --key grading_key_pp2.yml --answers processo-penal-2.csv --model gemini/gemini-3.5-flash
python grade.py --key grading_key_pp2.yml --answers processo-penal-2.csv --model gpt-5.5
```

Os relatórios-fonte contêm PII (e-mails e respostas) e **não** ficam no repositório — vivem na pasta do professor no Google Drive.
