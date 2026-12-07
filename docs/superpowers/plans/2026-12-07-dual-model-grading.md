# Dual-Model Grading with Agreement and Professor Review — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Grade every answer with two LLMs, measure per-question agreement (ICC(A,1)), let the professor rule on divergent answers in a local browser page, and produce a final human report plus an agent-readable grade table.

**Architecture:** `grade.py` stays the entry point (loading, prompting, LLM calls, CLI with subcommands `run` / `review` / `finalize`). New flat modules beside it: `agreement.py` (pure statistics + review selection), `runstate.py` (the single JSON state file per run directory), `final_docs.py` (final scores and both final Markdown documents), `review_server.py` + `review_page.html` (stdlib HTTP server and vanilla-JS page). Every output is regenerated from `state.json`.

**Tech Stack:** Python ≥3.9 (dev venv is 3.9.6 — no `match`, use `from __future__ import annotations`), litellm, pyyaml, python-dotenv, stdlib `http.server`/`json`/`concurrent.futures`/`decimal`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-dual-model-grading-design.md`

## Global Constraints

- No new runtime dependencies; statistics, server and HTML are stdlib/vanilla only.
- Default models: `gemini/gemini-4-carbon` and `openai/gpt-6.2-astra` (env override `QUIZ_GRADER_MODELS`, comma-separated). Keep the existing no-temperature retry in `_complete`.
- Privacy: only anonymized answers go to models; names/emails/matrícula never appear in prompts nor in the review page data; the server binds `127.0.0.1` only.
- Thresholds (defaults): ICC flag `< 0.75`; question also needs mean |Δ| `≥ 0.05` × max (if ICC undefined, flag on mean |Δ| alone); review gap `≥ 0.15` × max inside flagged questions; outlier gap `≥ 0.40` × max in non-flagged questions; `2` audit answers per question.
- Final per-answer score: professor ruling if present, else mean of the two models. Total = sum of unrounded final per-question scores, capped at scale, rounded once to 1 decimal, half-up (7.25 → 7.3).
- Required review reasons: `gap`, `outlier`, `model_error`. `audit` items are optional (count as decided; a ruling exists only if the professor changed the score).
- Finalize (button and CLI) always refuses while a required item lacks a ruling. Changing any ruling after finalizing deletes both final files.
- User-facing text (page, reports, CLI messages) in Portuguese, matching the current tool.
- Run directory default `runs/<quiz-slug>-<YYYYMMDD>`; `runs/` is gitignored.
- Existing tests in `tests/test_grade.py` keep passing (update only those whose behavior the spec changes, as noted in Task 2).

## Review Focus

1. **Run interrupted midway (Ctrl-C, network loss)** — re-running `run` on the same directory must grade only students/models missing or errored, never re-pay for successes. Test in Task 6.
2. **Professor types a Portuguese decimal (`7,5`)** — must be accepted as 7.5; out-of-range (`-1`, above max) rejected with a message, not saved. Test in Task 7.
3. **A question where every student got full marks from both models (zero variance)** — ICC is undefined; no crash, no division by zero, question not flagged unless mean |Δ| ≥ 5%. Test in Task 1.
4. **Same student submitted the Google Form twice (duplicate email)** — must not silently produce two rows for the agent; `run` refuses before any API call, listing the duplicates. Test in Task 3.
5. **Port already in use / second `review` started** — server picks a free port (bind to port 0) instead of crashing. Test in Task 7.

---

### Task 1: Agreement statistics and review selection (`agreement.py`)

**Files:**
- Create: `agreement.py`
- Test: `tests/test_agreement.py`

**Interfaces:**
- Produces:
  - `icc_a1(pairs: list[tuple[float, float]]) -> float | None` — McGraw & Wong ICC(A,1), k=2. `None` when n < 2 or denominator is 0.
  - `@dataclass QuestionStats: n: int; icc: float | None; mean_abs_gap_pct: float; bias: float; flagged: bool` (`mean_abs_gap_pct` is mean |a−b| / max_points, a fraction; `bias` = mean(a−b), a = first model).
  - `question_stats(pairs, max_points: float, icc_threshold=0.75, min_gap_flag=0.05) -> QuestionStats`
  - `round_half_up(x: float, places: int = 1) -> float` (via `decimal.Decimal(str(x)).quantize(..., ROUND_HALF_UP)`).
  - `select_review_items(scores: dict[str, dict[int, tuple[float | None, float | None]]], max_points: dict[int, float], stats: dict[int, QuestionStats], gap=0.15, outlier=0.40, audit_per_question=2, seed: int = 0) -> list[dict]` — `scores[student_id][q] = (pts_model_a, pts_model_b)`, `None` = that model errored on that answer. Returns items `{"student": "S01", "q": 2, "reason": "gap"|"outlier"|"model_error"|"audit"}`, sorted by (q, student). One item per (student, q); precedence model_error > gap > outlier; audit drawn with `random.Random(seed)` per question from answers with no other item, sorted candidate list first so results are reproducible.

ICC(A,1) algorithm (two-way ANOVA, k = 2 raters, n subjects):
```
g = grand mean; row means r_i; column means c_j
MSR = k·Σ(r_i−g)²/(n−1); MSC = n·Σ(c_j−g)²/(k−1)
MSE = (SST − SSR − SSC)/((n−1)(k−1))
ICC = (MSR − MSE) / (MSR + (k−1)·MSE + (k/n)·(MSC − MSE))
```

- [ ] **Step 1: Write the failing tests**

```python
from agreement import icc_a1, question_stats, round_half_up, select_review_items, QuestionStats

def test_icc_identical_is_one():
    assert icc_a1([(1, 1), (5, 5), (3, 3)]) == pytest.approx(1.0)

def test_icc_constant_offset_penalized_absolute_agreement():
    assert icc_a1([(1, 2), (2, 3), (3, 4), (4, 5)]) == pytest.approx(0.769231, abs=1e-5)

def test_icc_noisy_reference_value():
    assert icc_a1([(8, 7), (5, 6), (9, 9), (3, 5), (6, 4)]) == pytest.approx(0.775281, abs=1e-5)

def test_icc_undefined_zero_variance_and_small_n():
    assert icc_a1([(10, 10), (10, 10), (10, 10)]) is None
    assert icc_a1([(3, 4)]) is None

def test_question_stats_zero_variance_not_flagged():          # Review Focus 3
    s = question_stats([(10, 10)] * 5, max_points=10)
    assert s.icc is None and s.flagged is False and s.mean_abs_gap_pct == 0

def test_question_stats_low_icc_but_tiny_gap_not_flagged():
    s = question_stats([(10, 9.8), (9.8, 10), (10, 10), (9.9, 10)], max_points=10)
    assert s.icc is not None and s.icc < 0.75 and s.flagged is False

def test_question_stats_low_icc_and_real_gap_flagged():
    s = question_stats([(8, 3), (2, 7), (9, 4), (5, 9)], max_points=10)
    assert s.flagged is True and s.bias == pytest.approx(0.25)

def test_round_half_up():
    assert round_half_up(7.25) == 7.3 and round_half_up(7.24) == 7.2 and round_half_up(2.65) == 2.7

def test_select_review_items_reasons_and_audit_reproducible():
    # q1 flagged, q2 not flagged; max 10 each
    scores = {f"S{i:02d}": {1: (5.0, 5.0), 2: (5.0, 5.0)} for i in range(1, 9)}
    scores["S01"][1] = (9.0, 2.0)      # gap 70% in flagged q -> gap
    scores["S02"][1] = (5.0, 4.0)      # gap 10% -> not gap
    scores["S03"][2] = (9.0, 4.0)      # 50% in non-flagged -> outlier
    scores["S04"][2] = (None, 6.0)     # model error
    stats = {1: QuestionStats(8, 0.3, 0.1, 0.0, True), 2: QuestionStats(8, 0.9, 0.08, 0.0, False)}
    items = select_review_items(scores, {1: 10, 2: 10}, stats, seed=42)
    reasons = {(i["student"], i["q"]): i["reason"] for i in items}
    assert reasons[("S01", 1)] == "gap"
    assert reasons.get(("S02", 1)) in (None, "audit")
    assert reasons[("S03", 2)] == "outlier"
    assert reasons[("S04", 2)] == "model_error"
    assert sum(1 for i in items if i["reason"] == "audit" and i["q"] == 1) == 2
    assert items == select_review_items(scores, {1: 10, 2: 10}, stats, seed=42)
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_agreement.py -q` — Expected: FAIL (`ModuleNotFoundError: agreement`).
- [ ] **Step 3: Implement `agreement.py`** with the interfaces above. `question_stats` skips no pairs (caller passes only pairs where both models succeeded).
- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_agreement.py -q` — Expected: all PASS.
- [ ] **Step 5: Commit** `git add agreement.py tests/test_agreement.py && git commit -m "Estatística de concordância ICC(A,1) e seleção de itens de revisão"`

---

### Task 2: Per-answer model errors in `_grading_from_data`

**Files:**
- Modify: `grade.py` (`QResult`, `_grading_from_data`, `compute_total`, `render_report` error cell)
- Test: `tests/test_grade.py`

**Interfaces:**
- Produces: `QResult` gains `error: str | None = None`. When the model's JSON omits question `n`, or `suggested_points` is missing/non-numeric, that `QResult` has `suggested_points=0.0` and `error="questão ausente na resposta do modelo"` / `"pontuação ilegível: <raw>"`. `compute_total` sums only non-error results. Points above max are still clamped (not an error).

- [ ] **Step 1: Write failing tests** in `tests/test_grade.py`:
  - `test_grading_from_data_missing_question_is_error`: key with 2 questions, data with only `n=1` → `g.questions[1].error` is not None, `g.questions[0].error is None`.
  - `test_grading_from_data_unreadable_points_is_error`: `{"n":1,"suggested_points":"muito bom"}` → error contains `"ilegível"`.
  - Update any existing test that asserted a silent 0 for a missing question to assert the error instead.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_grade.py -q` — Expected: new tests FAIL.
- [ ] **Step 3: Implement** the changes above; in single-model `render_report`, an errored question cell shows `⚠`.
- [ ] **Step 4: Run** `.venv/bin/pytest tests -q` — Expected: all PASS.
- [ ] **Step 5: Commit** `git commit -am "Erro por resposta quando o modelo omite a questão ou a nota é ilegível"`

---

### Task 3: Student identity and roster

**Files:**
- Modify: `grade.py` (`Student`, `load_answers`, new `load_roster`, `resolve_identities`)
- Test: `tests/test_grade.py`

**Interfaces:**
- Produces:
  - `Student` gains `fields: dict[str, str]` (default empty) — normalized header → value for every id-like column (`ID_COLUMN_NAMES` plus `"nome completo"`, `"endereço de e-mail"`). Answers columns unchanged.
  - `load_roster(path) -> dict[str, dict]` — reads a CSV (`utf-8-sig`, sniff `,`/`;` with `csv.Sniffer`), detects email column (`email`, `e-mail`, `endereço de e-mail`, `username`), name column (`nome`, `nome completo`, `name`, `aluno`), optional `matrícula`/`matricula`. Returns `{email.strip().lower(): {"name": ..., "matricula": ...}}`. `ValueError` (Portuguese) if no email or no name column.
  - `resolve_identities(students: list[Student], roster: dict | None) -> list[dict]` — returns, in order, `{"name", "email", "matricula"}`. Name from the CSV name column if present, else roster by email. Raises `ValueError` listing (a) duplicate emails among students, (b) emails with no name. Students without any email column but with a name column are allowed (email = "").

- [ ] **Step 1: Write failing tests:**
  - `test_load_roster_semicolon_and_accents(tmp_path)`: `"Matrícula;Nome Completo;E-mail\n123;Ana Sá;ANA@X.BR \n"` → `{"ana@x.br": {"name": "Ana Sá", "matricula": "123"}}`.
  - `test_resolve_identities_from_roster(tmp_path)`: forms quiz CSV (reuse `_forms_quiz_csv`) + roster → names filled, emails lower-cased.
  - `test_resolve_identities_unmatched_raises`: message contains the unmatched email.
  - `test_resolve_identities_duplicate_email_raises` (Review Focus 4): two rows with same Username → `ValueError` mentioning the email.
  - `test_resolve_identities_name_column_needs_no_roster`: `examples/answers.csv` (has `Nome`) with `roster=None` → names from CSV.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_grade.py -q` — Expected: new tests FAIL.
- [ ] **Step 3: Implement** the three interfaces.
- [ ] **Step 4: Run** `.venv/bin/pytest tests -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "Lista de alunos (--roster) para nomes; recusa e-mails duplicados ou sem nome"`

---

### Task 4: Run state file (`runstate.py`)

**Files:**
- Create: `runstate.py`
- Test: `tests/test_runstate.py`

**Interfaces:**
- Consumes: `Key`, `Question` from `grade.py`; `QuestionStats`, `question_stats`, `select_review_items` from `agreement.py`.
- Produces (state is a plain `dict`, JSON-serializable; schema below):
  - `new_state(key, students: list[dict], models: list[str], thresholds: dict, key_hash: str, answers_hash: str) -> dict` — `students` items: `{"id","name","email","matricula","answers"}`; seed = `int(answers_hash[:8], 16)`.
  - `load_state(run_dir: Path) -> dict | None`; `save_state(run_dir: Path, state: dict) -> None` (write `state.json.tmp` then `os.replace`).
  - `record_grading(state, student_id: str, model: str, grading: Grading) -> None` — stores per-question `{"points": float|None, "observation": str, "error": str|None}` (points `None` when the `QResult` or the whole `Grading` has an error) plus `"overall"`, `"error"`.
  - `pending_gradings(state) -> list[tuple[str, str]]` — (student_id, model) whose grading is absent or has a call-level `error`.
  - `scores_table(state) -> dict[str, dict[int, tuple[float|None, float|None]]]` (models in `state["models"]` order).
  - `compute_agreement(state) -> dict[int, QuestionStats]` — pairs where both points are not None.
  - `refresh_review_items(state) -> None` — recomputes `state["review_items"]` with stored thresholds and seed. Never touches `rulings`.
  - `set_ruling(run_dir, state, student_id, q: int, points: float | None, note: str = "") -> None` — `points=None` removes the ruling; validates `0 ≤ points ≤ max` else `ValueError`; saves; if `state["finalized_at"]`, deletes `relatorio-final.md` and `notas-finais.md` in `run_dir` and sets `finalized_at = None`.
  - `undecided_required(state) -> list[dict]` — items with reason in {gap, outlier, model_error} and no ruling.
  - `check_compatible(state, key_hash, answers_hash, models, thresholds) -> None` — `ValueError` (Portuguese) on any mismatch.

State schema (`version: 1`):
```
{"version":1,"created_at":iso,"quiz":str,"scale":float,
 "questions":[{"n","text","model_answer","max_points"}],
 "models":[m_a,m_b],"thresholds":{"icc":0.75,"min_gap_flag":0.05,"gap":0.15,"outlier":0.40,"audit_per_question":2},
 "seed":int,"key_hash":str,"answers_hash":str,
 "students":[{"id","name","email","matricula","answers":[...]}],
 "gradings":{"S01":{"<model>":{"questions":{"1":{"points","observation","error"}},"overall":str,"error":str|null}}},
 "review_items":[{"student","q","reason"}],
 "rulings":{"S01:2":{"points":float,"note":str,"at":iso}},
 "finalized_at":iso|null}
```

- [ ] **Step 1: Write failing tests:**
  - `test_save_load_roundtrip_atomic(tmp_path)`: save, load equal; no `state.json.tmp` left.
  - `test_pending_gradings_resume`: after recording S01 for both models and an errored call for S02 model B → pending == `[("S02", m_a), ("S02", m_b)]` minus recorded success.
  - `test_set_ruling_validates_range` and `test_set_ruling_after_finalize_deletes_final_files(tmp_path)`: create both files, set `finalized_at`, set a ruling → files gone, `finalized_at is None`.
  - `test_refresh_review_items_keeps_rulings`.
  - `test_check_compatible_rejects_changed_thresholds`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_runstate.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `runstate.py`.
- [ ] **Step 4: Run** `.venv/bin/pytest tests -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git add runstate.py tests/test_runstate.py && git commit -m "Arquivo de estado da rodada (state.json) com retomada e decisões"`

---

### Task 5: Final scores and final documents (`final_docs.py`)

**Files:**
- Create: `final_docs.py`
- Test: `tests/test_final_docs.py`

**Interfaces:**
- Consumes: state helpers from Task 4; `round_half_up` from Task 1; `fmt`, `_cell` from `grade.py`.
- Produces:
  - `final_points(state, student_id, q: int) -> tuple[float | None, str]` — `(ruling, "professor")` if ruling; else `(mean, "média")` if both models scored; else `(None, "pendente")`.
  - `final_total(state, student_id) -> float` — sum of unrounded finals, `min(…, scale)`, `round_half_up(…, 1)`.
  - `render_final_report(state) -> str` — Markdown: header (quiz, models, generated time, thresholds, seed); agreement table `Questão | n | ICC | |Δ| médio | viés | situação` (ICC shown to 2 decimals or `—`); summary matrix by **name** with per-question final score and `*` after professor-decided cells, total; per-student sections with both models' points + observations, final, professor note; list of reviewed items by reason.
  - `render_agent_table(state) -> str` — header lines explaining the columns and rules for the agent (decimal point `.`, total is the grade to enter, `revisadas` lists professor-decided questions), then one table `| id | nome | email | matrícula | Q1 … Qn | total |  revisadas |`, one row per student in CSV order; per-question values via `fmt` (≤ 2 decimals), total with exactly one decimal (`f"{t:.1f}"`).
  - `class NotReady(Exception)` carrying `.items` (list of undecided items).
  - `finalize(run_dir: Path) -> tuple[Path, Path]` — loads state; raises `NotReady` if `undecided_required`; writes `relatorio-final.md` and `notas-finais.md`; sets `finalized_at`; saves.

- [ ] **Step 1: Write failing tests** (build a 3-student, 2-question state in a fixture via `new_state` + `record_grading` with fake `Grading`s):
  - `test_final_points_mean_and_ruling`: (7, 8) → (7.5, "média"); with ruling 6 → (6, "professor").
  - `test_final_total_rounds_once_half_up`: finals 3.125 + 4.125 → total `7.3` (not 7.2 or 7.25).
  - `test_agent_table_has_names_and_one_decimal_total` and asserts `"revisadas"` column contains `Q2` for the ruled student.
  - `test_finalize_refuses_when_required_undecided(tmp_path)` → `NotReady`, no files written.
  - `test_finalize_writes_both_files(tmp_path)` after ruling all required items.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_final_docs.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `final_docs.py`.
- [ ] **Step 4: Run** `.venv/bin/pytest tests -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git add final_docs.py tests/test_final_docs.py && git commit -m "Notas finais (média ou professor) e documentos finais"`

---

### Task 6: `run` command — dual-model grading with checkpoint and resume

**Files:**
- Modify: `grade.py` (`main` → subcommand parser, new `cmd_run`, `cmd_finalize`)
- Modify: `.gitignore` (add `runs/`), `.env.example` (`QUIZ_GRADER_MODELS=gemini/gemini-4-carbon,openai/gpt-6.2-astra`; both keys needed)
- Test: `tests/test_run.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces:
  - CLI: `grade.py run --key K --answers A [--roster R] [--models M1 M2] [--model M] [--out-dir D] [--gap-threshold] [--icc-threshold] [--audit-per-question] [--id-column] [--system-prompt] [--limit] [--dry-run]`; `grade.py review D [--no-browser]`; `grade.py finalize D`. If `argv[0]` is not a subcommand, treat as `run` (backward compatible). Threshold flags default to `None`; resolved from existing state, else defaults.
  - `--model M` (single) keeps today's behavior exactly (single-model `report.md` via `render_report`, `--out`). Two models → run-directory workflow.
  - `cmd_run(args) -> int`: load key/answers/roster → `resolve_identities` (refuse before any API call on error) → hashes = sha256 of file bytes → load or `new_state` (else `check_compatible`) → for each student, grade `pending_gradings` for that student with a `ThreadPoolExecutor(max_workers=2)` (one call per model), `record_grading`, `save_state` after each student → `refresh_review_items` → print per-question agreement summary, counts per reason, and `python grade.py review <D>`.
  - Grading calls receive only `answers` (never identity fields).

- [ ] **Step 1: Write failing tests** (monkeypatch `grade.grade_student` with a fake returning deterministic `Grading`s per model; use `examples/` files plus a tmp roster when needed):
  - `test_run_creates_state_and_review_items(tmp_path)`: state has 2 models' gradings for every student, `review_items` non-empty (audit at least).
  - `test_run_resume_only_grades_missing(tmp_path)` (Review Focus 1): first run with fake raising for one (student, model) → second run calls the fake exactly once.
  - `test_run_refuses_unmatched_roster_before_api(tmp_path)`: fake must not be called; exit code 1.
  - `test_run_prompt_has_no_identity(tmp_path)`: capture messages via `build_messages` spy; no name/email substrings.
  - `test_no_subcommand_is_run` and `test_single_model_flag_keeps_legacy_report(tmp_path)`.
  - `test_finalize_cli_refuses_with_list(tmp_path, capsys)`: exit 1, stderr lists undecided `S0x Qn`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_run.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** the CLI and `cmd_run` / `cmd_finalize`.
- [ ] **Step 4: Run** `.venv/bin/pytest tests -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git add -A grade.py tests/test_run.py .gitignore .env.example && git commit -m "Comando run: correção por dois modelos com retomada"`

---

### Task 7: Review server and page

**Files:**
- Create: `review_server.py`, `review_page.html`
- Modify: `grade.py` (`cmd_review` wires `serve`)
- Test: `tests/test_review_server.py`

**Interfaces:**
- Consumes: `load_state`, `set_ruling`, `undecided_required`, `compute_agreement` (Task 4); `finalize`, `final_points`, `NotReady` (Task 5).
- Produces:
  - `build_review_view(state) -> dict` — everything the page needs, **with no name/email/matrícula**: quiz, models, thresholds, progress `{decided, required}`, per-question agreement rows, and per question its text, model answer, max, and items `{student, q, reason, answer, a:{points, observation}, b:{…}, mean, ruling}`, finalized flag.
  - `parse_points(raw: str) -> float` — accepts `"7,5"` and `"7.5"`, strips spaces; `ValueError` otherwise.
  - `make_server(run_dir: Path, port: int = 0) -> ThreadingHTTPServer` bound to `127.0.0.1`. Routes: `GET /` → `review_page.html`; `GET /api/view` → JSON view; `POST /api/ruling` body `{"student","q","points"|null,"note"}` → 200 with new view, 400 `{"erro": msg}` on bad input; `POST /api/finalize` → 200 `{"arquivos":[…]}` or 409 `{"erro", "pendentes":[…]}`.
  - `serve(run_dir, open_browser=True) -> None` — prints the URL, opens browser, serves until Ctrl-C.
  - Page (vanilla JS, no external assets): header with quiz, models, progress and **Finalizar** button (disabled until required = decided); agreement table; one section per question with collapsible statement/model answer; one card per item: label by reason (`divergência`, `discrepância extrema`, `erro do modelo`, `auditoria aleatória`), student answer, both models' points + observations, mean, input "Sua nota" + buttons `usar média` / `usar <modelo A>` / `usar <modelo B>` / `limpar`, note field, "✓ salvo" / error state. Audit cards pre-filled with the mean (no ruling saved unless changed). Save on change via `fetch`. Banner after a change post-finalize: "Notas alteradas — finalize novamente."

- [ ] **Step 1: Write failing tests** (start `make_server(tmp_run_dir, 0)` in a thread; `urllib.request`):
  - `test_view_contains_no_identity`: serialized view contains none of the students' names/emails.
  - `test_parse_points_comma_and_range` (Review Focus 2): `"7,5"` → 7.5; POST `"-1"` and `max+1` → 400, state unchanged.
  - `test_post_ruling_persists_and_updates_progress`.
  - `test_finalize_409_then_200`.
  - `test_two_servers_get_distinct_ports` (Review Focus 5).
  - `test_bound_to_localhost`: `server.server_address[0] == "127.0.0.1"`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_review_server.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `review_server.py`, `review_page.html`, `cmd_review`.
- [ ] **Step 4: Run** `.venv/bin/pytest tests -q` — Expected: PASS.
- [ ] **Step 5: Manual check:** with a short script, build a state from `examples/` with synthetic gradings (via `new_state` + `record_grading` + `refresh_review_items`) into a scratch directory, then run `python grade.py review <dir>`. In the browser: rule one item with `7,5`, reload (value persists), finalize, open both `.md` files and confirm names appear only there.
- [ ] **Step 6: Commit** `git add review_server.py review_page.html grade.py tests/test_review_server.py && git commit -m "Página de revisão local com decisões salvas e finalização"`

---

### Task 8: Documentation

**Files:**
- Modify: `README.md`, `tests/model-comparison/processo-penal-2_gpt-vs-gemini.md` (one line pointing out the July "one model per class" decision is superseded by dual-model grading, dated 2026-12-07)

- [ ] **Step 1:** README: new workflow (`run` → `review` → Finalizar), `--roster` format with example, defaults (models, thresholds), ICC(A,1) explained in two sentences with Koo & Li thresholds, rounding rule, the two final files and what the agent should do with `notas-finais.md`, run directory contains PII and is gitignored, single-model `--model` still available. Update the options table and model-strings table.
- [ ] **Step 2: Run** `.venv/bin/pytest tests -q` and `python grade.py run --key examples/grading_key.yaml --answers examples/answers.csv --dry-run` — Expected: PASS; dry-run prints mapping, anonymization and prompt.
- [ ] **Step 3: Commit** `git commit -am "README: fluxo com dois modelos, revisão e finalização"`
