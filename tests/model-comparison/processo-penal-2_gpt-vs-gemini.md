# Comparação de modelos — Processo Penal 2 (2026.1)

Correção assistida por LLM da **mesma** prova (28 respostas, 2 questões, escala 0–100), com o mesmo gabarito (`grading_key_pp2.yml`), prompt de sistema e parâmetros — variando apenas o `--model`. Alunos anonimizados (`S01…S28`, na ordem do CSV); **sem PII**. Gerado em 2026-07-08.

## Agregado (nota total, 0–100)

| Modelo | média | mediana | mín | máx | σ |
|---|---|---|---|---|---|
| `gpt-5.4` | 79.1 | 79.5 | 56 | 95 | 9.2 |
| `gemini/gemini-3.5-flash` | 87.8 | 85 | 65 | 100 | 9.2 |

- Δ médio (Gemini − GPT): **+8.6** · |Δ| médio 8.7 · |Δ| máx 20
- Gemini deu nota **≥ GPT em 27/28** (o único caso contrário foi −1 ponto); |Δ| **≥ 15** em **5** alunos; concordância exata em **1/28**.
- A leniência do Gemini se concentra na **Q2** (a questão mais difícil): ele elevou repetidamente a Q2 (ex.: 30→48, 34→50), enquanto a Q1 ficou próxima.

## Por aluno (ordenado por |Δ total| desc)

| Aluno | GPT Q1/Q2/T | GEM Q1/Q2/T | Δ total |
|---|---|---|---|
| S15 | 48/30/78 | 50/48/98 | +20 |
| S26 | 32/34/66 | 38/48/86 | +20 |
| S24 | 47/34/81 | 50/50/100 | +19 |
| S17 | 32/28/60 | 42/35/77 | +17 |
| S04 | 44/30/74 | 50/40/90 | +16 |
| S22 | 47/38/85 | 50/48/98 | +13 |
| S01 | 46/28/74 | 50/35/85 | +11 |
| S12 | 46/28/74 | 50/35/85 | +11 |
| S13 | 42/28/70 | 48/32/80 | +10 |
| S16 | 50/40/90 | 50/50/100 | +10 |
| S03 | 42/44/86 | 50/45/95 | +9 |
| S08 | 22/34/56 | 30/35/65 | +9 |
| S19 | 46/45/91 | 50/50/100 | +9 |
| S23 | 48/38/86 | 48/47/95 | +9 |
| S02 | 46/34/80 | 50/38/88 | +8 |
| S10 | 48/44/92 | 50/50/100 | +8 |
| S21 | 44/30/74 | 47/35/82 | +8 |
| S11 | 48/46/94 | 50/50/100 | +6 |
| S20 | 46/28/74 | 48/32/80 | +6 |
| S25 | 50/30/80 | 50/35/85 | +5 |
| S27 | 47/48/95 | 50/50/100 | +5 |
| S05 | 42/34/76 | 45/35/80 | +4 |
| S07 | 42/34/76 | 45/35/80 | +4 |
| S18 | 48/34/82 | 50/35/85 | +3 |
| S09 | 48/30/78 | 50/30/80 | +2 |
| S06 | 50/34/84 | 50/35/85 | +1 |
| S28 | 45/34/79 | 48/30/78 | -1 |
| S14 | 46/34/80 | 48/32/80 | +0 |

## Leitura

Não é ruído: **`gpt-5.4` é mais rigoroso e discriminante; `gemini-3.5-flash` concentra notas no topo** (7 alunos com 100). Para uma turma, escolha um modelo e mantenha-o (justiça entre alunos), ou calibre `strictness`/`instructions` no gabarito por modelo. As notas são *sugestões*; a nota final é do professor.

## Reprodutibilidade

```
python grade.py --key grading_key_pp2.yml \
  --answers processo-penal-2.csv --model gpt-5.4
python grade.py --key grading_key_pp2.yml \
  --answers processo-penal-2.csv --model gemini/gemini-3.5-flash
```

Os relatórios-fonte contêm PII (e-mails e respostas dos alunos) e **não** ficam no repositório — vivem na pasta do professor no Google Drive.
