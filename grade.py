#!/usr/bin/env python3
"""grade.py — corretor-assistente de provas discursivas via LLM.

Lê um gabarito (YAML), as respostas dos alunos (CSV largo) e um prompt de
sistema (Markdown). `run` faz dois modelos corrigirem cada resposta e guarda
tudo em runs/<prova>-<data>/state.json; `review` abre uma página local em que o
professor decide onde os modelos divergem; `finalize` gera relatorio-final.md
e notas-finais.md. Com --model (um só modelo), escreve um único relatório em
Markdown com notas sugeridas e observações, como antes.

Model-agnostic via LiteLLM: escolha os dois modelos com --models (padrão:
gemini/gemini-4-carbon e openai/gpt-6.2-astra) ou um só com --model
(ex.: gemini/gemini-3.5-flash, gpt-5.5, ollama/llama3.1, claude-sonnet-5).

Privacidade: os nomes dos alunos NÃO são enviados à API. Cada aluno recebe um
id interno (S01, S02...) usado nas chamadas; os nomes são reanexados apenas
localmente, na hora de escrever o relatório.

Uso:
    python grade.py run --key examples/grading_key.yaml \\
                        --answers examples/answers.csv [--roster alunos.csv]
        # dois modelos corrigem todos os alunos (retomável com o mesmo --out-dir)
    python grade.py review runs/<prova>-<data>     # página local de revisão
    python grade.py finalize runs/<prova>-<data>   # relatorio-final.md + notas-finais.md
    python grade.py run --key ... --answers ... --dry-run   # sem chamar a API
    python grade.py run --key ... --answers ... --model gpt-5.5
        # legado: um único modelo, relatório simples (--out)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shlex
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

import runstate

# ---------------------------------------------------------------------------
# Estruturas de dados
# ---------------------------------------------------------------------------


@dataclass
class Question:
    n: int
    text: str
    model_answer: str
    notes: str
    max_points: float


@dataclass
class Key:
    quiz: str
    scale: float
    language: str
    strictness: str
    partial_credit: bool
    blank_answer_score: float
    instructions: str
    questions: list[Question]


@dataclass
class Student:
    name: str
    answers: list[str]
    # cabeçalho normalizado → valor, para toda coluna que identifica o aluno
    fields: dict[str, str] = field(default_factory=dict)


@dataclass
class QResult:
    n: int
    suggested_points: float
    max_points: float
    observation: str
    error: str | None = None


@dataclass
class Grading:
    student_id: str
    questions: list[QResult]
    overall: str
    total: float
    max_total: float
    error: str | None = None


# Colunas que nunca são resposta (exportações de formulários costumam incluí-las).
# Mantido enxuto para não descartar por engano uma coluna de questão legítima.
# "total score"/"pontuação" é a nota total que os quizzes do Google Forms exportam.
IGNORED_COLUMNS = {
    "timestamp", "carimbo de data/hora",
    "total score", "score", "pontuação", "pontuacao",
}
# Sufixos das colunas POR QUESTÃO que os quizzes do Google Forms acrescentam a
# cada pergunta (uma de nota, uma de feedback) — nunca são respostas do aluno.
# O cabeçalho normalizado da coluna termina exatamente com um destes.
PER_QUESTION_SUFFIXES = (
    "[score]", "[feedback]", "[pontuação]", "[pontuacao]",
    "[comentários]", "[comentarios]",
)
# Nomes prováveis da coluna que identifica o aluno, em ordem de preferência para
# EXIBIÇÃO (prefere um nome legível a um login/matrícula). Todas elas são
# excluídas das respostas enviadas ao modelo — ver load_answers. "username" é o
# login (em geral o e-mail) que os quizzes do Google Forms exportam.
ID_COLUMN_PRIORITY = [
    "nome", "name", "aluno", "email", "e-mail",
    "username", "nome de usuário", "nome de usuario", "usuário", "usuario",
    "matrícula", "matricula", "id",
]
ID_COLUMN_NAMES = set(ID_COLUMN_PRIORITY) | {"nome completo", "endereço de e-mail"}

NAME_COLUMNS = ["nome", "nome completo", "name", "aluno"]
EMAIL_COLUMNS = ["email", "e-mail", "endereço de e-mail", "username"]
MATRICULA_COLUMNS = ["matrícula", "matricula"]


def _is_answer_column(i: int, norm_header: str, id_idx: int) -> bool:
    """True se a coluna i deve ser tratada como uma resposta do aluno."""
    return (
        i != id_idx
        and norm_header not in IGNORED_COLUMNS
        and norm_header not in ID_COLUMN_NAMES
        and not norm_header.endswith(PER_QUESTION_SUFFIXES)
    )


# ---------------------------------------------------------------------------
# Formatação de números (inteiros sem casas; frações enxutas)
# ---------------------------------------------------------------------------


def fmt(x) -> str:
    x = float(x)
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _cell(s) -> str:
    """Deixa um texto seguro para uma célula de tabela Markdown."""
    return str(s).replace("\n", " ").replace("|", "\\|").strip()


# ---------------------------------------------------------------------------
# Carregamento das entradas
# ---------------------------------------------------------------------------


def load_key(path) -> Key:
    """Lê o gabarito YAML e calcula o máximo de pontos de cada questão."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
    if not data or not data.get("questions"):
        raise ValueError("A chave de correção não tem questões (campo 'questions').")

    grading = data.get("grading", {}) or {}
    scale = float(grading.get("scale", 10))
    raw = data["questions"]

    weights = [q.get("weight") for q in raw]
    if all(w is None for w in weights):
        maxes = [scale / len(raw)] * len(raw)
    else:
        filled = [float(w) if w is not None else 1.0 for w in weights]
        total_w = sum(filled) or 1.0
        maxes = [scale * w / total_w for w in filled]

    questions = [
        Question(
            n=i + 1,
            text=str(q.get("question", "") or "").strip(),
            model_answer=str(q.get("model_answer", "") or "").strip(),
            notes=str(q.get("notes", "") or "").strip(),
            max_points=round(maxes[i], 4),
        )
        for i, q in enumerate(raw)
    ]

    return Key(
        quiz=str(data.get("quiz", "Prova")),
        scale=scale,
        language=str(grading.get("language") or "Portuguese").strip(),
        strictness=str(grading.get("strictness") or "brando").strip(),
        partial_credit=bool(grading.get("partial_credit", True)),
        blank_answer_score=float(grading.get("blank_answer_score", 0)),
        instructions=str(grading.get("instructions", "") or "").strip(),
        questions=questions,
    )


def load_system_prompt(path) -> str:
    return Path(path).read_text(encoding="utf-8-sig")


def load_answers(path, id_column=None):
    """Lê o CSV largo. Retorna (lista de Student, cabeçalhos das colunas de resposta).

    A coluna de identificação é: a informada em --id-column, senão uma coluna com
    nome conhecido (nome/email/aluno/...), senão a primeira. As colunas restantes
    (exceto as de controle, como Timestamp) são as respostas, na ordem.
    """
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError("O CSV de respostas está vazio.")

    header = rows[0]
    norm = [h.strip().lower() for h in header]

    if id_column is not None:
        if id_column in header:
            id_idx = header.index(id_column)
        elif id_column.strip().lower() in norm:
            id_idx = norm.index(id_column.strip().lower())
        else:
            raise ValueError(f"Coluna de identificação '{id_column}' não encontrada no CSV.")
    else:
        id_idx = next((norm.index(w) for w in ID_COLUMN_PRIORITY if w in norm), 0)

    # PRIVACIDADE: exclui das respostas TODAS as colunas que parecem identificar
    # o aluno (nome, e-mail, matrícula…), não só a escolhida como identificador —
    # assim um nome nunca é enviado ao modelo como se fosse uma resposta.
    id_like = [i for i, h in enumerate(norm) if h in ID_COLUMN_NAMES]
    if len(id_like) > 1:
        print(f"[aviso] Mais de uma coluna parece identificar o aluno "
              f"({[header[i] for i in id_like]}). Usando '{header[id_idx]}' como "
              f"identificador; as demais NÃO serão enviadas como resposta "
              f"(use --id-column para escolher outra).", file=sys.stderr)
    answer_idx = [i for i, h in enumerate(norm) if _is_answer_column(i, h, id_idx)]

    students = []
    for r in rows[1:]:
        if not any(cell.strip() for cell in r):
            continue  # pula linhas totalmente vazias
        name = (r[id_idx].strip() if id_idx < len(r) else "") or "(sem nome)"
        answers = [(r[i].strip() if i < len(r) else "") for i in answer_idx]
        fields = {norm[i]: (r[i].strip() if i < len(r) else "") for i in sorted(set(id_like) | {id_idx})}
        students.append(Student(name=name, answers=answers, fields=fields))

    return students, [header[i] for i in answer_idx]


def _first_col(cols, candidates):
    """Primeiro nome de coluna de `candidates` presente em `cols` (ou None)."""
    return next((c for c in candidates if c in cols), None)


def load_roster(path) -> dict:
    """Lê a lista de alunos (CSV). Retorna {email em minúsculas: {name, matricula}}."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        text = f.read()
    if not text.strip():
        raise ValueError("A lista de alunos está vazia.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(text.splitlines(), dialect))
    norm = [h.strip().lower() for h in rows[0]]
    email_col = _first_col(norm, EMAIL_COLUMNS)
    name_col = _first_col(norm, NAME_COLUMNS)
    if email_col is None:
        raise ValueError("A lista de alunos não tem coluna de e-mail "
                         f"(esperado: {', '.join(EMAIL_COLUMNS)}).")
    if name_col is None:
        raise ValueError("A lista de alunos não tem coluna de nome "
                         f"(esperado: {', '.join(NAME_COLUMNS)}).")
    mat_col = _first_col(norm, MATRICULA_COLUMNS)

    def cell(r, col):
        i = norm.index(col)
        return r[i].strip() if i < len(r) else ""

    roster = {}
    for r in rows[1:]:
        email = cell(r, email_col).lower()
        if not email:
            continue
        roster[email] = {"name": cell(r, name_col),
                         "matricula": cell(r, mat_col) if mat_col else ""}
    return roster


def resolve_identities(students, roster=None) -> list:
    """Retorna, em ordem, {name, email, matricula} de cada aluno.

    Nome: coluna de nome do CSV se preenchida, senão a lista de alunos (por
    e-mail). Levanta ValueError (com TODOS os problemas) se houver e-mails
    duplicados ou alunos sem nome.
    """
    roster = roster or {}
    out, problems = [], []
    seen, dups, unmatched = {}, [], []
    for pos, s in enumerate(students, start=1):
        f = s.fields
        name = next((f[c] for c in NAME_COLUMNS if f.get(c)), "")
        email = next((f[c] for c in EMAIL_COLUMNS if f.get(c)), "").lower()
        matricula = next((f[c] for c in MATRICULA_COLUMNS if f.get(c)), "")
        if not name and not email and s.name != "(sem nome)":
            # coluna de identificação personalizada (--id-column): vale como nome
            name = s.name
        entry = roster.get(email) if email else None
        if entry:
            name = name or entry.get("name", "")
            matricula = matricula or entry.get("matricula", "")
        if email:
            if email in seen and email not in dups:
                dups.append(email)
            seen[email] = True
        if not name:
            if email:
                if email not in unmatched:
                    unmatched.append(email)
            else:
                problems.append(f"linha {pos}: aluno sem nome nem e-mail.")
        out.append({"name": name, "email": email, "matricula": matricula})
    if dups:
        problems.insert(0, "E-mails duplicados nas respostas: " + ", ".join(dups) + ".")
    if unmatched:
        problems.insert(1 if dups else 0,
                        "E-mails sem nome (não constam na lista de alunos): "
                        + ", ".join(unmatched) + ".")
    if problems:
        raise ValueError("Não foi possível identificar os alunos. " + " ".join(problems))
    return out


def anonymize(students):
    """Atribui ids internos S01, S02… e devolve (respostas anônimas, id→nome)."""
    anon, id_to_name = [], {}
    for i, s in enumerate(students, start=1):
        sid = f"S{i:02d}"
        id_to_name[sid] = s.name
        anon.append({"id": sid, "answers": s.answers})
    return anon, id_to_name


# ---------------------------------------------------------------------------
# Montagem do prompt
# ---------------------------------------------------------------------------

JSON_CONTRACT = """\
## Formato da resposta (obrigatório)
Responda APENAS com um objeto JSON válido, sem nenhum texto fora dele e sem
cercas de código (```). Use exatamente esta estrutura:

{
  "questions": [
    {"n": 1, "suggested_points": 0, "observation": "..."}
  ],
  "overall_observation": "..."
}

Regras:
- Inclua um item em "questions" para cada questão, na ordem, com o número "n".
- "suggested_points" é um número entre 0 e o máximo daquela questão (indicado
  no enunciado como "(máx: X)"). Nunca ultrapasse o máximo.
- Não calcule o total: ele é somado fora do modelo."""


def render_key_block(key: Key) -> str:
    L = [f"# Prova: {key.quiz}", "", "## Instruções de correção",
         f"- Escala: 0 a {fmt(key.scale)}",
         f"- Idioma das observações: {key.language}"]
    if key.strictness:
        L.append(f"- Rigor: {key.strictness}")
    L.append(f"- Crédito parcial: {'sim' if key.partial_credit else 'não'}")
    L.append(f"- Resposta em branco vale: {fmt(key.blank_answer_score)}")
    if key.instructions:
        L.append("- Instruções do professor para esta prova:")
        L.append(key.instructions)
    L += ["", "## Questões e gabarito"]
    for q in key.questions:
        L += ["", f"### Questão {q.n} (máx: {fmt(q.max_points)})",
              f"**Enunciado:** {q.text}",
              f"**Resposta-modelo:** {q.model_answer}"]
        if q.notes:
            L.append(f"**Notas ao corretor:** {q.notes}")
    return "\n".join(L)


def build_messages(system_prompt: str, key: Key, answers: list[str]):
    system = system_prompt.rstrip() + "\n\n" + JSON_CONTRACT
    parts = [render_key_block(key), "", "## Respostas do aluno"]
    for q in key.questions:
        idx = q.n - 1
        ans = answers[idx].strip() if idx < len(answers) else ""
        parts += ["", f"### Resposta à questão {q.n}", ans or "(em branco)"]
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(parts)},
    ]


# ---------------------------------------------------------------------------
# Correção
# ---------------------------------------------------------------------------


def extract_json(text: str) -> dict:
    """Extrai um objeto JSON de uma resposta do modelo, de forma tolerante."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text.strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Fallback: decodifica o primeiro objeto JSON a partir da primeira "{".
    # raw_decode lida corretamente com chaves dentro de strings (ex.: uma
    # observação que contém "{" ou "}") e ignora o texto que vier depois.
    start = text.find("{")
    if start == -1:
        raise ValueError("Nenhum objeto JSON encontrado na resposta do modelo.")
    try:
        obj, _ = json.JSONDecoder().raw_decode(text, start)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON inválido na resposta do modelo: {e}") from e
    return obj


def compute_total(grading: Grading, key: Key) -> float:
    """Soma os pontos por questão NO CÓDIGO (não confia na aritmética do modelo)."""
    total = sum(q.suggested_points for q in grading.questions if q.error is None)
    return round(min(total, key.scale), 4)


def _grading_from_data(data: dict, key: Key, student_id: str) -> Grading:
    by_n = {}
    for item in data.get("questions", []):
        try:
            by_n[int(item.get("n"))] = item
        except (TypeError, ValueError):
            continue
    qresults = []
    for q in key.questions:
        item = by_n.get(q.n)
        error = None
        pts = 0.0
        if item is None:
            error = "questão ausente na resposta do modelo"
        else:
            raw = item.get("suggested_points")
            try:
                if isinstance(raw, bool):
                    raise ValueError
                pts = float(raw)
                if not math.isfinite(pts):
                    raise ValueError
            except (TypeError, ValueError):
                pts = 0.0
                error = f"pontuação ilegível: {raw}"
        pts = max(0.0, min(pts, q.max_points))
        qresults.append(QResult(
            n=q.n, suggested_points=round(pts, 4), max_points=q.max_points,
            observation=str((item or {}).get("observation", "") or "").strip(),
            error=error,
        ))
    g = Grading(
        student_id=student_id, questions=qresults,
        overall=str(data.get("overall_observation", "") or "").strip(),
        total=0.0, max_total=key.scale,
    )
    g.total = compute_total(g, key)
    return g


def _is_temperature_unsupported(err) -> bool:
    """True se o erro indica que o modelo não aceita temperatura customizada
    (alguns modelos de 'reasoning', como gpt-5.5, só permitem o padrão)."""
    m = str(err).lower()
    return "temperature" in m and (
        "does not support" in m or "unsupported" in m or "only the default" in m
    )


# Modelos para os quais já avisamos que a temperatura customizada foi recusada.
_TEMP_FALLBACK_WARNED: set = set()


def _complete(litellm, model, messages):
    """Chama o modelo com temperatura baixa (0.2) por determinismo; se o modelo
    recusar a temperatura customizada, refaz a chamada sem enviá-la, deixando o
    modelo usar sua temperatura padrão (e avisa uma vez por modelo)."""
    kwargs = dict(model=model, messages=messages, num_retries=3)
    try:
        return litellm.completion(temperature=0.2, **kwargs)
    except Exception as e:  # noqa: BLE001
        if _is_temperature_unsupported(e):
            if model not in _TEMP_FALLBACK_WARNED:
                _TEMP_FALLBACK_WARNED.add(model)
                print(f"[aviso] {model} não aceita temperatura customizada; "
                      "usando a padrão do modelo.", file=sys.stderr)
            return litellm.completion(**kwargs)
        raise


def grade_student(model, system_prompt, key, answers, student_id="?") -> Grading:
    """Chama o LLM para um aluno e devolve o Grading. Falha suave: nunca levanta."""
    import litellm  # import tardio: --dry-run e os testes não precisam do litellm

    # O litellm imprime "Give Feedback / Get Help" em todo erro, mesmo nos que tratamos
    # (fallback de temperatura, novas tentativas); falhas reais saem como "⚠ erro".
    litellm.suppress_debug_info = True
    messages = build_messages(system_prompt, key, answers)
    last_err = None
    for _ in range(2):  # uma nova tentativa em caso de resposta não-parseável
        try:
            resp = _complete(litellm, model, messages)
            content = resp.choices[0].message.content or ""
            return _grading_from_data(extract_json(content), key, student_id)
        except Exception as e:  # noqa: BLE001 — falha suave por aluno
            last_err = e
    return Grading(
        student_id=student_id, questions=[], overall="",
        total=0.0, max_total=key.scale,
        error=f"{type(last_err).__name__}: {last_err}",
    )


# ---------------------------------------------------------------------------
# Relatório
# ---------------------------------------------------------------------------


def render_report(key: Key, results: list[Grading], id_to_name, model="?", generated="") -> str:
    L = [f"# Relatório de correção — {key.quiz}"]
    meta = f"Modelo: {model} · Escala: 0–{fmt(key.scale)} · Alunos: {len(results)}"
    if generated:
        meta += f" · Gerado em: {generated}"
    L += [meta, "", "## Resumo"]

    cols = ["Aluno"] + [f"Q{q.n}" for q in key.questions] + ["Nota sugerida", "Observações"]
    L.append("| " + " | ".join(cols) + " |")
    L.append("|" + "|".join(["---"] * len(cols)) + "|")
    for g in results:
        name = _cell(id_to_name.get(g.student_id, g.student_id))
        if g.error:
            row = [name] + ["—"] * len(key.questions) + ["—", "⚠ erro de leitura — ver abaixo"]
        else:
            per_q = {q.n: q for q in g.questions}
            cells = [
                ("⚠" if per_q[q.n].error else f"{fmt(per_q[q.n].suggested_points)} / {fmt(q.max_points)}")
                if q.n in per_q else "—"
                for q in key.questions
            ]
            row = [name] + cells + [f"{fmt(g.total)} / {fmt(g.max_total)}", ""]
        L.append("| " + " | ".join(row) + " |")

    for g in results:
        name = id_to_name.get(g.student_id, g.student_id)
        L += ["", "---"]
        if g.error:
            L += [f"## {name} — ⚠ não foi possível corrigir automaticamente", "",
                  f"Erro: `{g.error}`", "",
                  "Corrija manualmente ou rode o script novamente."]
            continue
        L += [f"## {name} — sugerida {fmt(g.total)} / {fmt(g.max_total)}   ·   nota final: ____",
              "", "| Q | Pontos | Observação |", "|---|---|---|"]
        for q in g.questions:
            pts_cell = "⚠" if q.error else f"{fmt(q.suggested_points)} / {fmt(q.max_points)}"
            obs_cell = _cell(q.error) if q.error else _cell(q.observation)
            L.append(f"| {q.n} | {pts_cell} | {obs_cell} |")
        L += ["", f"**Geral:** {g.overall}"]

    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _print_dry_run(key, system_prompt, anon, id_to_name, answer_headers):
    print("=== MAPEAMENTO COLUNA → QUESTÃO ===")
    for i, q in enumerate(key.questions):
        col = repr(answer_headers[i]) if i < len(answer_headers) else "(faltando)"
        print(f"  Q{q.n} (máx {fmt(q.max_points)})  ←  coluna CSV: {col}")
    if len(answer_headers) > len(key.questions):
        print(f"  [colunas extras ignoradas: {answer_headers[len(key.questions):]}]")

    print("\n=== ANONIMIZAÇÃO (id → nome; fica só na sua máquina) ===")
    for a in anon:
        print(f"  {a['id']} → {id_to_name[a['id']]}")

    print("\n=== PROMPT MONTADO (primeiro aluno) ===")
    if anon:
        for m in build_messages(system_prompt, key, anon[0]["answers"]):
            print(f"\n----- {m['role'].upper()} -----\n{m['content']}")
    print("\n(dry-run: nenhuma chamada de API foi feita.)")


SUBCOMMANDS = {"run", "review", "finalize"}
DEFAULT_MODELS = ["gemini/gemini-4-carbon", "openai/gpt-6.2-astra"]
DEFAULT_THRESHOLDS = {"icc": 0.75, "min_gap_flag": 0.05, "gap": 0.15,
                      "outlier": 0.40, "audit_per_question": 2}
REASON_LABELS = runstate.REASON_LABELS


def _slug(text: str, limit: int = 40) -> str:
    """Título → trecho seguro para nome de diretório (sem acentos, minúsculo)."""
    base = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:limit].strip("-") or "prova"


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Corretor-assistente de provas discursivas.")
    sub = ap.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Corrige com dois modelos (ou um, com --model).")
    run.add_argument("--key", required=True, help="Gabarito YAML.")
    run.add_argument("--answers", required=True, help="CSV largo com as respostas.")
    run.add_argument("--roster", default=None, help="Lista de alunos (CSV com e-mail e nome).")
    run.add_argument("--models", nargs="+", default=None, metavar="MODELO",
                     help="Exatamente dois modelos do LiteLLM (ou env QUIZ_GRADER_MODELS).")
    run.add_argument("--model", default=None,
                     help="Um único modelo: relatório simples (--out), sem revisão.")
    run.add_argument("--out-dir", dest="out_dir", default=None,
                     help="Diretório da rodada (padrão: runs/<prova>-<data>).")
    run.add_argument("--icc-threshold", dest="icc_threshold", type=float, default=None)
    run.add_argument("--gap-threshold", dest="gap_threshold", type=float, default=None)
    run.add_argument("--audit-per-question", dest="audit_per_question", type=int, default=None)
    run.add_argument("--system-prompt", dest="system_prompt", default="system_prompt.md")
    run.add_argument("--out", default="report.md", help="Relatório do modo --model.")
    run.add_argument("--id-column", dest="id_column", default=None,
                     help="Nome da coluna que identifica o aluno (padrão: detectar).")
    run.add_argument("--dry-run", dest="dry_run", action="store_true",
                     help="Monta e imprime os prompts sem chamar a API.")
    run.add_argument("--limit", type=int, default=None,
                     help="Corrigir apenas os N primeiros alunos.")

    rev = sub.add_parser("review", help="Abre a página de revisão de uma rodada.")
    rev.add_argument("dir")
    rev.add_argument("--no-browser", dest="no_browser", action="store_true")

    fin = sub.add_parser("finalize", help="Gera os documentos finais de uma rodada.")
    fin.add_argument("dir")
    return ap


def _resolve_models(args):
    if args.models:
        return list(args.models)
    env = os.environ.get("QUIZ_GRADER_MODELS", "")
    models = [m.strip() for m in env.split(",") if m.strip()]
    return models or list(DEFAULT_MODELS)


def _run_single_model(args, key, system_prompt, anon, id_to_name) -> int:
    """Fluxo antigo: um modelo, um relatório Markdown (--out)."""
    results = []
    total = len(anon)
    for i, a in enumerate(anon, start=1):
        print(f"Corrigindo {a['id']} ({i}/{total})…", file=sys.stderr)
        g = grade_student(args.model, system_prompt, key, a["answers"], a["id"])
        if g.error:
            print(f"  ⚠ erro: {g.error}", file=sys.stderr)
        results.append(g)

    report = render_report(
        key, results, id_to_name, model=args.model,
        generated=datetime.now().strftime("%Y-%m-%d %H:%M"),
    )
    out_path = Path(args.out)
    if out_path.parent != Path(""):
        out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")
    graded = sum(1 for g in results if not g.error)
    print(f"\nRelatório escrito em {args.out}", file=sys.stderr)
    print(f"{graded}/{total} aluno(s) corrigido(s) automaticamente.", file=sys.stderr)
    return 0


def _print_summary(state, run_dir) -> None:
    stats = runstate.compute_agreement(state)
    print("\n=== CONCORDÂNCIA ENTRE OS MODELOS ===")
    print("  Q    ICC   |Δ| médio  sinal")
    for n in sorted(stats):
        s = stats[n]
        icc = f"{round(s.icc, 2) + 0.0:.2f}" if s.icc is not None else "—"
        flag = "⚠ sinalizada" if s.flagged else ""
        print(f"  Q{n:<3} {icc:>5}  {s.mean_abs_gap_pct * 100:7.1f}%  {flag}")
    counts = {}
    for it in state["review_items"]:
        counts[it["reason"]] = counts.get(it["reason"], 0) + 1
    print("\nItens para revisão:")
    for reason in ("model_error", "gap", "outlier", "audit"):
        if counts.get(reason):
            print(f"  {REASON_LABELS[reason]}: {counts[reason]}")
    if not state["review_items"]:
        print("  nenhum")
    print(f"\nPróximo passo: python grade.py review {run_dir}")


def _resume_command(args, models, run_dir) -> str:
    """Comando concreto para retomar a rodada (com --out-dir explícito: o padrão
    inclui a data de hoje e apontaria para outro diretório amanhã)."""
    parts = ["python grade.py run", "--key", args.key, "--answers", args.answers]
    if args.roster:
        parts += ["--roster", args.roster]
    parts += ["--models", *models]
    if args.system_prompt != "system_prompt.md":
        parts += ["--system-prompt", args.system_prompt]
    if args.id_column:
        parts += ["--id-column", args.id_column]
    if args.limit:
        parts += ["--limit", str(args.limit)]
    parts += ["--out-dir", str(run_dir)]
    return " ".join(shlex.quote(p) if i else p for i, p in enumerate(parts))


def cmd_run(args) -> int:
    if args.model and args.models:
        print("[erro] Use --model (um modelo) ou --models (dois modelos), não os dois.",
              file=sys.stderr)
        return 1
    models = None if args.model else _resolve_models(args)
    if models is not None and len(models) != 2:
        print(f"[erro] O fluxo de revisão exige exatamente 2 modelos (recebi {len(models)}).",
              file=sys.stderr)
        return 1
    if models is not None and models[0] == models[1]:
        print(f"[erro] Os dois modelos precisam ser diferentes (recebi {models[0]} duas vezes).",
              file=sys.stderr)
        return 1

    try:
        key = load_key(args.key)
        system_prompt = load_system_prompt(args.system_prompt)
        students, answer_headers = load_answers(args.answers, args.id_column)
        roster = load_roster(args.roster) if args.roster else None
    except FileNotFoundError as e:
        print(f"[erro] Arquivo não encontrado: {e.filename}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"[erro] {e}", file=sys.stderr)
        return 1

    if args.limit:
        students = students[: args.limit]

    if len(answer_headers) != len(key.questions):
        print(f"[aviso] A chave tem {len(key.questions)} questão(ões), mas o CSV tem "
              f"{len(answer_headers)} coluna(s) de resposta. Serão mapeadas as que alinharem.",
              file=sys.stderr)

    if args.model:  # fluxo antigo, sem identificação
        anon, id_to_name = anonymize(students)
        if args.dry_run:
            _print_dry_run(key, system_prompt, anon, id_to_name, answer_headers)
            return 0
        if not anon:
            print("[erro] Nenhum aluno para corrigir.", file=sys.stderr)
            return 1
        return _run_single_model(args, key, system_prompt, anon, id_to_name)

    # Identidade resolvida ANTES de qualquer estado ou chamada de API.
    try:
        identities = resolve_identities(students, roster)
    except ValueError as e:
        print(f"[erro] {e}", file=sys.stderr)
        return 1
    anon, id_to_name = anonymize(students)
    if args.dry_run:
        _print_dry_run(key, system_prompt, anon, id_to_name, answer_headers)
        if args.roster:
            print("\n=== IDENTIFICAÇÃO (lista de alunos aplicada) ===")
            for a, ident in zip(anon, identities):
                print(f"  {a['id']} → {ident['name']}")
        return 0
    if not anon:
        print("[erro] Nenhum aluno para corrigir.", file=sys.stderr)
        return 1

    run_dir = Path(args.out_dir) if args.out_dir else Path(
        "runs") / f"{_slug(key.quiz)}-{datetime.now().strftime('%Y%m%d')}"
    key_hash, answers_hash = _sha256(args.key), _sha256(args.answers)

    state = runstate.load_state(run_dir)
    base = dict(state["thresholds"]) if state else dict(DEFAULT_THRESHOLDS)
    for name, value in (("icc", args.icc_threshold), ("gap", args.gap_threshold),
                        ("audit_per_question", args.audit_per_question)):
        if value is not None:
            base[name] = value
    thresholds = base

    if state is None:
        state = runstate.new_state(
            key,
            [{"id": a["id"], "name": ident["name"], "email": ident["email"],
              "matricula": ident["matricula"], "answers": a["answers"]}
             for a, ident in zip(anon, identities)],
            models, thresholds, key_hash, answers_hash)
        with runstate.state_lock(run_dir):
            runstate.save_state(run_dir, state)
    else:
        try:
            runstate.check_compatible(state, key_hash, answers_hash, models, thresholds)
        except ValueError as e:
            print(f"[erro] {e}", file=sys.stderr)
            return 1
        if len(state["students"]) != len(anon):
            print(f"[erro] A rodada em {run_dir} tem {len(state['students'])} aluno(s), mas "
                  f"esta execução tem {len(anon)} (--limit mudou?); use outro diretório de rodada.",
                  file=sys.stderr)
            return 1

    review_items_before = list(state["review_items"])
    recorded = 0

    def finish_save() -> None:
        """Atualiza a lista de revisão e grava; se a rodada estava finalizada e algo mudou,
        os documentos finais ficaram desatualizados e são removidos."""
        runstate.refresh_review_items(state)
        with runstate.state_lock(run_dir):
            runstate.sync_rulings_from_disk(run_dir, state)
            invalidated = (recorded or state["review_items"] != review_items_before) and \
                runstate.invalidate_final(run_dir, state)
            runstate.save_state(run_dir, state)
        if invalidated:
            print("[aviso] As correções mudaram depois da finalização: os documentos finais "
                  "foram removidos. Revise e gere-os de novo com:\n"
                  f"  python grade.py finalize {shlex.quote(str(run_dir))}", file=sys.stderr)

    pending = runstate.pending_gradings(state)
    by_student = {}
    for sid, model in pending:
        by_student.setdefault(sid, []).append(model)
    answers_of = {a["id"]: a["answers"] for a in anon}
    order = [a["id"] for a in anon]
    ex = ThreadPoolExecutor(max_workers=2)
    try:
        for i, sid in enumerate(order, start=1):
            todo = by_student.get(sid)
            if not todo:
                continue
            print(f"Corrigindo {sid} ({i}/{len(order)})…", file=sys.stderr)
            futures = {m: ex.submit(grade_student, m, system_prompt, key, answers_of[sid], sid)
                       for m in todo}
            for m, fut in futures.items():
                try:
                    g = fut.result()
                except Exception as e:  # noqa: BLE001 — falha suave por (aluno, modelo)
                    g = Grading(student_id=sid, questions=[], overall="", total=0.0,
                                max_total=key.scale, error=f"{type(e).__name__}: {e}")
                if g.error:
                    print(f"  ⚠ erro ({m}): {g.error}", file=sys.stderr)
                runstate.record_grading(state, sid, m, g)
                recorded += 1
            # Lista de revisão sempre atual no disco: a página aberta durante a correção
            # não precisa regravar o estado (o que poderia sobrescrever esta gravação).
            runstate.refresh_review_items(state)
            with runstate.state_lock(run_dir):
                runstate.save_state_preserving_rulings(run_dir, state)
    except KeyboardInterrupt:
        ex.shutdown(wait=False, cancel_futures=True)
        finish_save()
        print(f"\nInterrompido. O progresso foi salvo; para retomar, rode:\n"
              f"  {_resume_command(args, models, run_dir)}", file=sys.stderr)
        return 130
    ex.shutdown(wait=True)

    finish_save()
    left = runstate.pending_gradings(state)
    if left:
        print(f"[aviso] {len(left)} correção(ões) com erro; para repetir, rode:\n"
              f"  {_resume_command(args, models, run_dir)}", file=sys.stderr)
    _print_summary(state, run_dir)
    return 0


def cmd_review(args) -> int:
    import review_server  # import tardio: review_server importa final_docs, que importa grade

    if runstate.load_state(Path(args.dir)) is None:
        print(f"[erro] Nenhuma rodada encontrada em {args.dir}.", file=sys.stderr)
        return 1
    review_server.serve(Path(args.dir), open_browser=not args.no_browser)
    return 0


def cmd_finalize(args) -> int:
    import final_docs  # import tardio: final_docs importa grade (evita ciclo)

    if runstate.load_state(Path(args.dir)) is None:
        print(f"[erro] Nenhuma rodada encontrada em {args.dir}.", file=sys.stderr)
        return 1
    try:
        with runstate.state_lock(Path(args.dir)):
            report_path, table_path = final_docs.finalize(Path(args.dir))
    except final_docs.NotReady as e:
        print("[erro] Ainda há itens sem decisão:", file=sys.stderr)
        for it in e.items:
            print(f"  {it['student']} Q{it['q']} ({REASON_LABELS.get(it['reason'], it['reason'])})",
                  file=sys.stderr)
        return 1
    print(f"Relatório final: {report_path}")
    print(f"Tabela de notas: {table_path}")
    return 0


def main(argv=None) -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in SUBCOMMANDS | {"-h", "--help"}:
        argv.insert(0, "run")
    args = _build_parser().parse_args(argv)
    return {"run": cmd_run, "review": cmd_review, "finalize": cmd_finalize}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
