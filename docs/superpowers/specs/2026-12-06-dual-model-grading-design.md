# Dual-model grading with inter-rater agreement and professor review — design

Date: 2026-12-06 · Status: draft, awaiting approval (builder check done; professor answered names + rounding)

## Intent

For this semester's grading period, the professor wants every discursive answer graded
by **two strong LLMs** (one Gemini, one OpenAI) instead of one, a statistical measure
of how much the two agree **per question**, and a **review page** that surfaces only
the answers where the models genuinely diverge (plus a small random audit sample),
so the professor rules on the few cases that need a human and the rest is settled
automatically. From those rulings the tool produces (a) a human-readable final report
and (b) an agent-readable "source of truth" that a separate agent will use to type the
grades into the institution's final grade spreadsheet.

Why: grading is high-stakes; two independent strong graders plus a human tie-break on
real disagreements is more defensible than one model's suggestion, while keeping the
professor's manual work small.

## Current state (what exists)

`grade.py` (single file, ~550 lines, Python ≥3.9, deps: litellm, pyyaml, python-dotenv,
tenacity). It loads a YAML key (`load_key`), a wide CSV of answers incl. Google Forms
quiz exports (`load_answers`), anonymizes students to `S01…` (`anonymize`), makes
**one LLM call per student** returning per-question `suggested_points` + observations
(`grade_student` → `_complete`, with a no-temperature retry for models that reject a
custom temperature), and writes one Markdown report (`render_report`). Model is chosen
with `--model` (default `gemini/gemini-3.5-flash`). Tests in `tests/test_grade.py`
cover the pure functions with a fake litellm.

## Goals

1. Grade every student with **both** models: defaults `gemini/gemini-4-carbon` and
   `gpt-6.2-astra` (strongest generally-available models as of 2026-12-06; the
   professor explicitly prefers strongest over cheapest). Overridable.
2. Per question, compute an **inter-rater agreement** coefficient between the two
   models across all students, and flag questions below "strong" agreement.
3. Inside flagged questions, send to review **only the answers where the two models
   really differ** (gap ≥ 15% of the question's max points by default).
4. Add **2 random answers per question** as an audit sample (all questions).
5. A **local review server**: a browser page, easy to read and rule on; every ruling is
   saved immediately to the state file; a **Finalize** button writes the final docs.
6. **Final score rule:** professor's ruling if one was entered for that answer;
   otherwise the **mean** of the two models' scores.
7. Two final outputs: human-readable report (Markdown) and agent source of truth
   (Markdown with a strict, documented table — no JSON/CSV in anything the professor
   reads).

## Non-goals

- No change to the system prompt, the grading key format, or the CSV loading rules.
- No writing into the institution's spreadsheet (a separate agent does that).
- No hosting/online review: everything stays on the professor's machine.
- Not removing single-model use entirely (see `--models` below), but it is not the
  focus.

## Anti-goals (would be a failure even if it "works")

- Student names or emails sent to any LLM provider (the existing privacy guarantee
  must hold; the review page served to the browser is local and may show the student
  id only — see Review page).
- Losing the professor's rulings (closing a tab, crashing the server) or losing paid
  model results (a crash mid-run forcing a full re-grade).
- A review page that requires reading JSON, or that buries the few decisions in noise.
- A final score silently computed from one model when the other failed.

## Agreement statistic (decided)

Cohen's kappa is for nominal categories; scores here are continuous. Use
**ICC(A,1)** — two-way random effects, absolute agreement, single rater (McGraw &
Wong 1996; "ICC(2,1)" in Shrout & Fleiss) — computed per question over the students
both models graded successfully. Implement in pure Python (no numpy).

- Threshold for "strong": **ICC ≥ 0.75** (Koo & Li 2016: 0.75–0.90 good, >0.90
  excellent). Configurable `--icc-threshold`.
- Report next to each ICC: n, mean |Δ| as % of max points, and mean signed bias
  (Gemini − GPT), because ICC collapses when everyone scores near the max even if the
  models agree ("kappa paradox").
- **Paradox guard (builder's call, flagged for the professor):** a question is flagged
  if ICC < threshold **and** mean |Δ| ≥ 5% of max; if ICC is undefined (zero variance),
  flag only on mean |Δ|. Rationale: don't send a near-unanimous question to review just
  because the class had low variance.
- With few students the ICC is noisy; the report states n and labels the coefficient
  as descriptive, not a significance test.

## Approaches considered (for the review step)

- **A. Local review server (chosen).** `python grade.py review <dir>` starts Python's
  stdlib `http.server` on localhost, opens the browser; rulings saved to the state file
  on each change; Finalize button writes final docs. Trade-off: terminal stays open.
- B. Static HTML + "export rulings" download, then a finalize command. Rejected: no
  live connection, rulings lost if the tab closes before export, file shuffling.
- C. HTML with File System Access API. Rejected: Chromium-only, re-grant permission
  each session.

## Workflow and CLI

All outputs of one exam live in one **run directory** (`--out-dir`, default
`runs/<quiz-slug>-<YYYYMMDD>`; gitignored — it contains names and answers).

```
python grade.py run    --key K.yaml --answers A.csv [--models M1 M2] [--out-dir D]
python grade.py review D        # opens the review page; Finalize button inside
python grade.py finalize D      # same as the button, for scripted use
python grade.py run ... --dry-run   # unchanged behaviour: mapping, anonymization, prompt
```

- `run` grades each student with both models (the two calls for a student may run
  concurrently), **checkpointing after each student** into the state file; re-running
  `run` on an existing D resumes and only re-tries missing/failed gradings. At the end
  it computes agreement, selects review items, and prints the `review` command.
- Keep backwards compatibility: `python grade.py --key … --answers …` without a
  subcommand behaves as `run`.
- `--models` replaces `--model` (accept `--model` as an alias of a single model; with
  one model there is no agreement step and no review — just the report as today).
- **Student names (decided by the professor: names are required, emails are not
  enough).** Google Forms quiz exports carry only `Username` (email). New flag
  `--roster FILE`: an institutional student list (CSV/spreadsheet export, columns
  detected like `load_answers` does: an email column and a name column, optionally
  `matrícula`). Matching is by email, case- and whitespace-insensitive. If the answers
  CSV itself has a name column, `--roster` is optional. `run` **refuses before any API
  call** if any student has no name, listing the unmatched emails. Name, email and
  matrícula (if present) are stored in the state file and appear in both final docs;
  none of them is ever sent to a model.
- New flags: `--gap-threshold` (default 0.15), `--icc-threshold` (0.75),
  `--audit-per-question` (2), `--seed` (random audit sample; default derived from the
  run so it is reproducible; recorded in state).

## State file (internal, the single store)

`D/state.json` — machine file the professor never needs to open. Holds: key snapshot
(quiz, scale, questions with max points), run metadata (models, thresholds, seed,
timestamps), id→student identity (display name and the CSV identifier column value,
e.g. email/username, needed by the spreadsheet agent), anonymized answers, each
model's per-question score + observation + overall observation + error, per-question
agreement stats, the list of review items (student id, question, reason: `gap` |
`audit` | `model_error`), and the professor's rulings (score, optional note, timestamp).
Written atomically (write temp + rename) on every change.

**Re-running `run` on a folder with rulings (builder's call):** thresholds and the seed
are frozen at the first run (later flags that differ are rejected with a message). A
ruling is tied to the **answer** (student id + question), not to the reason it was
reviewed, and is never deleted: if a re-run changes which items are selected, existing
rulings still prevail in the final score. If the key or CSV changed (hash mismatch),
`run` refuses and asks for a new run directory.

## Review item selection

- **gap**: answers in a flagged question with |Δ| ≥ gap threshold × max points.
- **model_error**: any answer where a model failed after retries **or** where its reply
  omitted that question or gave an unreadable score (builder's call: today
  `_grading_from_data` silently scores those as 0; that becomes a per-answer error
  instead, and its tests are updated). Always reviewed, since the "mean" would otherwise
  come from one model. Shows the surviving score as a hint; if both models failed, the
  item has no hint.
- **audit**: per question, 2 random answers drawn from those not already in review.
- **outlier** (builder's call, flagged for the professor): answers with a very large
  gap (≥ 40% of max) in a **non-flagged** question are also listed, because a good
  class-level ICC can hide one badly mis-graded student. Required, like gap items.

## Review page (served locally)

Portuguese UI (matches the rest of the tool's output). Plain HTML/CSS/vanilla JS
served by the stdlib server; no external assets (works offline, nothing leaves the
machine). Students appear by **id only** (`S07`), to keep the professor's judgment
blind, same as the models'.

```
┌ Revisão — Processo Penal 2 · 28 alunos · Gemini 4 Carbon × GPT-6.2 Astra ┐
│ Progresso: 7 / 19 decididos            [Finalizar] (ativo quando 19/19)   │
├──────────────────────────────────────────────────────────────────────────┤
│ Concordância por questão                                                 │
│  Q1  ICC 0.88  |Δ| 4%   ✓ forte                                          │
│  Q2  ICC 0.52  |Δ| 13%  ⚑ sinalizada — 9 respostas para revisar          │
├──────────────────────────────────────────────────────────────────────────┤
│ Q2 (máx 50) ▸ enunciado / resposta-modelo (recolhível)                   │
│  ┌ S07 · divergência ──────────────────────────────────────────────────┐ │
│  │ Resposta do aluno: …                                                │ │
│  │ Gemini 42 — "Enquadra corretamente…"                                │ │
│  │ GPT    25 — "Não menciona…"            média: 33.5                  │ │
│  │ Sua nota: [____]  [usar média] [usar Gemini] [usar GPT]  nota: [__] │ │
│  │ ✓ salvo                                                             │ │
│  └─────────────────────────────────────────────────────────────────────┘ │
│  ┌ S19 · auditoria aleatória ── (pré-preenchido com a média) ──────────┐ │
```

- Gap, outlier and error items require an explicit decision; Finalize is enabled when
  all are decided. Audit items are pre-filled with the mean and count as decided; an
  audit item counts as a professor ruling only if the score was changed.
- Score input validated to 0..max; saved via POST on change; visible "saved" state.
- Re-opening the page shows prior rulings; rulings can be changed after finalizing.
  **Changing any ruling after finalizing deletes both final files** and the page says
  "finalize again" (builder's call: a stale source of truth for the agent is the costly
  failure, so it must not exist).

## Final outputs (written by Finalize into D)

1. `relatorio-final.md` (human): header (quiz, models, date, thresholds, seed);
   agreement table per question; summary matrix by **student name** with final score per
   question and total, marking the source of each score (média / professor); per-student
   section with both models' scores and observations, the final score, and the
   professor's note where present; list of what was reviewed.
2. `notas-finais.md` (agent source of truth): short header explaining columns and rules
   for the agent; one strict Markdown table, one row per student in CSV order:
   `id | nome | email | matrícula | Q1 … Qn | total | revisadas`
   plus a `revisadas` column listing the questions whose score came from the
   professor (e.g. `Q2`; empty if none) — builder's call replacing a single `origem`
   value. Numbers use `.` as decimal separator, no thousands separators. **Rounding (decided
   by the professor):** per-question scores are kept unrounded internally and shown
   with up to 2 decimals for information; the **total** = sum of unrounded final
   per-question scores, capped at scale, then rounded **once** to **one decimal place**,
   half-up (7.25 → 7.3, not banker's rounding). The total is the grade the agent
   enters. Finalize (button and CLI) **always
   refuses** while any required item is undecided, so the file only ever exists
   complete; its header records the generation time and the run directory.

## Constraints

- Python ≥3.9, stdlib-only for the server, statistics and HTML; no new runtime deps.
- Privacy: only anonymized answers go to LLMs; server binds 127.0.0.1 only.
- Existing tests must keep passing; new pure functions (ICC, selection, final-score
  rule, renderers, state round-trip) get unit tests; LLM calls faked as today.
- README and `.env.example` updated (two keys now needed; new defaults; workflow).
  Add `runs/` to `.gitignore`.

## Left to the builder

Module split (keeping `grade.py` as entry point is fine; splitting into a small package
is acceptable), exact HTML/CSS, port selection (pick a free port), concurrency details,
rounding display, how the seed is derived, wording of Portuguese labels.
