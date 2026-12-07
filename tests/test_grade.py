"""Testes das funções puras do grade.py (sem chamadas de API)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import grade  # noqa: E402
from grade import (  # noqa: E402
    Grading,
    QResult,
    _grading_from_data,
    anonymize,
    build_messages,
    compute_total,
    extract_json,
    fmt,
    load_answers,
    load_roster,
    resolve_identities,
    load_key,
    render_report,
)

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


# --------------------------------------------------------------------------- #
# load_key: parsing YAML + cálculo dos máximos por questão
# --------------------------------------------------------------------------- #

def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_load_key_example_weights_map_to_scale():
    key = load_key(EXAMPLES / "grading_key.yaml")
    assert key.scale == 10
    assert [q.max_points for q in key.questions] == [3, 4, 3]
    assert sum(q.max_points for q in key.questions) == 10
    assert key.questions[0].n == 1
    assert "difuso" in key.questions[0].model_answer.lower()


def test_load_key_weights_rescaled_when_not_summing_to_scale(tmp_path):
    p = write(tmp_path, "k.yaml", """
quiz: T
grading:
  scale: 10
questions:
  - weight: 1
    question: a
    model_answer: a
  - weight: 1
    question: b
    model_answer: b
""")
    key = load_key(p)
    assert [q.max_points for q in key.questions] == [5, 5]


def test_load_key_equal_split_when_no_weights(tmp_path):
    p = write(tmp_path, "k.yaml", """
quiz: T
grading:
  scale: 9
questions:
  - {question: a, model_answer: a}
  - {question: b, model_answer: b}
  - {question: c, model_answer: c}
""")
    key = load_key(p)
    assert [q.max_points for q in key.questions] == [3, 3, 3]


def test_load_key_no_questions_raises(tmp_path):
    p = write(tmp_path, "k.yaml", "quiz: T\ngrading: {scale: 10}\n")
    with pytest.raises(ValueError):
        load_key(p)


# --------------------------------------------------------------------------- #
# load_answers: CSV largo, detecção de id, ignorar Timestamp
# --------------------------------------------------------------------------- #

def test_load_answers_example():
    students, headers = load_answers(EXAMPLES / "answers.csv")
    assert headers == ["Q1", "Q2", "Q3"]
    assert [s.name for s in students] == ["Ana Silva", "Bruno Costa", "Carla Souza"]
    assert len(students[0].answers) == 3
    # Carla deixou Q2 e Q3 em branco
    assert students[2].answers[1] == ""
    assert students[2].answers[2] == ""


def test_load_answers_ignores_timestamp_and_detects_email(tmp_path):
    p = write(tmp_path, "a.csv",
              "Carimbo de data/hora,Email,Q1,Q2\n"
              "2024-01-01 10:00,ana@x.com,resp1,resp2\n")
    students, headers = load_answers(p)
    assert headers == ["Q1", "Q2"]          # Timestamp e Email fora
    assert students[0].name == "ana@x.com"  # Email vira identificador
    assert students[0].answers == ["resp1", "resp2"]


def test_load_answers_excludes_all_identity_columns_no_name_leak(tmp_path, capsys):
    # Layout comum de diário: Matrícula + Nome + questões. O Nome NÃO pode
    # virar "resposta" (vazaria para o modelo) nem deslocar as colunas.
    p = write(tmp_path, "a.csv",
              "Matrícula,Nome,Q1,Q2,Q3\n"
              "123,Ana Silva,r1,r2,r3\n")
    students, headers = load_answers(p)
    assert headers == ["Q1", "Q2", "Q3"]           # nem Matrícula nem Nome
    assert students[0].name == "Ana Silva"         # prefere a coluna de nome p/ exibir
    assert students[0].answers == ["r1", "r2", "r3"]
    assert "Ana Silva" not in students[0].answers  # invariante de privacidade
    assert "123" not in students[0].answers
    assert "identificar o aluno" in capsys.readouterr().err  # avisa da ambiguidade


def test_build_messages_never_contains_student_name(tmp_path):
    # Garante a invariante ponta-a-ponta: o nome jamais aparece no prompt.
    p = write(tmp_path, "a.csv", "Matrícula,Nome,Q1\n123,Ana Silva,minha resposta\n")
    students, _ = load_answers(p)
    anon, _ = anonymize(students)
    key = load_key(EXAMPLES / "grading_key.yaml")
    msgs = build_messages("PERSONA", key, anon[0]["answers"])
    blob = msgs[0]["content"] + msgs[1]["content"]
    assert "Ana Silva" not in blob
    assert "123" not in blob


def test_load_answers_explicit_id_column(tmp_path):
    p = write(tmp_path, "a.csv", "A,B,Matrícula\nx,y,123\n")
    students, headers = load_answers(p, id_column="Matrícula")
    assert students[0].name == "123"
    assert headers == ["A", "B"]


def test_load_answers_first_column_when_unknown(tmp_path):
    p = write(tmp_path, "a.csv", "Pessoa,Q1\nJoão,resp\n")
    students, headers = load_answers(p)
    assert students[0].name == "João"
    assert headers == ["Q1"]


# --------------------------------------------------------------------------- #
# load_answers: exportação de *quiz* do Google Forms (formato real de produção)
# Layout: Timestamp, Username(e-mail), Total score, e TRÊS colunas por questão
# (a resposta, "<pergunta> [Score]" e "<pergunta> [Feedback]").
# --------------------------------------------------------------------------- #

def _forms_quiz_csv(tmp_path):
    import csv as _csv
    p = tmp_path / "forms.csv"
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = _csv.writer(f)
        w.writerow([
            "Timestamp", "Username", "Total score",
            "Questão 1. Tese de defesa?",
            "Questão 1. Tese de defesa? [Score]",
            "Questão 1. Tese de defesa? [Feedback]",
            "Questão 2. Confirmar ou reformar?",
            "Questão 2. Confirmar ou reformar? [Score]",
            "Questão 2. Confirmar ou reformar? [Feedback]",
        ])
        w.writerow([
            "2026/06/30 10:58:23 AM GMT-3", "ana@id.uff.br", "0.00 / 100",
            "Resposta da Ana à Q1", "-- / 50", "",
            "Resposta da Ana à Q2", "-- / 50", "",
        ])
    return p


def test_load_answers_google_forms_quiz_export(tmp_path):
    students, headers = load_answers(_forms_quiz_csv(tmp_path))
    # Só as DUAS colunas de resposta reais são respostas — nada de Timestamp,
    # Username, Total score nem as colunas [Score]/[Feedback] de cada questão.
    assert headers == [
        "Questão 1. Tese de defesa?",
        "Questão 2. Confirmar ou reformar?",
    ]
    assert len(students) == 1
    assert students[0].answers == ["Resposta da Ana à Q1", "Resposta da Ana à Q2"]
    # Username (e-mail) vira o identificador — só local, nunca uma resposta.
    assert students[0].name == "ana@id.uff.br"


def test_load_answers_forms_quiz_never_leaks_email_or_scores(tmp_path):
    # Invariante de privacidade sobre o formato real de produção.
    students, headers = load_answers(_forms_quiz_csv(tmp_path))
    assert "ana@id.uff.br" not in students[0].answers      # e-mail fora
    assert "0.00 / 100" not in students[0].answers          # Total score fora
    assert "-- / 50" not in students[0].answers             # [Score] fora
    assert not any(h.endswith("[Score]") for h in headers)
    assert not any(h.endswith("[Feedback]") for h in headers)


def test_load_answers_drops_per_question_score_feedback_pt(tmp_path):
    # Variante em português do Forms: total "Pontuação" e sufixos por questão
    # "[Pontuação]"/"[Comentários]". Com coluna Nome, ela é o identificador.
    p = write(tmp_path, "pt.csv",
              "Carimbo de data/hora,Nome,Pontuação,"
              "Q1,Q1 [Pontuação],Q1 [Comentários]\n"
              "2026-01-01 10:00,Ana Silva,3 / 10,resp1,3,muito bom\n")
    students, headers = load_answers(p)
    assert headers == ["Q1"]
    assert students[0].name == "Ana Silva"
    assert students[0].answers == ["resp1"]


# --------------------------------------------------------------------------- #
# anonymize
# --------------------------------------------------------------------------- #

def test_anonymize_hides_names_and_maps_back():
    students, _ = load_answers(EXAMPLES / "answers.csv")
    anon, id_to_name = anonymize(students)
    assert [a["id"] for a in anon] == ["S01", "S02", "S03"]
    assert id_to_name["S01"] == "Ana Silva"
    # As estruturas anônimas não contêm o nome
    assert all("name" not in a for a in anon)


# --------------------------------------------------------------------------- #
# compute_total
# --------------------------------------------------------------------------- #

def test_compute_total_sums_and_caps_at_scale():
    key = load_key(EXAMPLES / "grading_key.yaml")
    g = Grading("S01", [
        QResult(1, 3, 3, ""), QResult(2, 4, 4, ""), QResult(3, 3, 3, ""),
    ], "", 0, key.scale)
    assert compute_total(g, key) == 10

    g_over = Grading("S01", [
        QResult(1, 3, 3, ""), QResult(2, 4, 4, ""), QResult(3, 99, 3, ""),
    ], "", 0, key.scale)
    assert compute_total(g_over, key) == 10  # limitado à escala


def test_grading_from_data_missing_question_is_error():
    key = load_key(EXAMPLES / "grading_key.yaml")
    g = _grading_from_data({"questions": [{"n": 1, "suggested_points": 2}]}, key, "S01")
    assert g.questions[0].error is None
    assert g.questions[1].error == "questão ausente na resposta do modelo"
    assert g.questions[1].suggested_points == 0.0
    assert g.total == 2  # questões com erro não somam


def test_grading_from_data_unreadable_points_is_error():
    key = load_key(EXAMPLES / "grading_key.yaml")
    g = _grading_from_data(
        {"questions": [{"n": 1, "suggested_points": "muito bom"}]}, key, "S01")
    assert "ilegível" in g.questions[0].error
    g2 = _grading_from_data({"questions": [{"n": 1}]}, key, "S01")
    assert "ilegível" in g2.questions[0].error
    g3 = _grading_from_data({"questions": [{"n": 1, "suggested_points": "1.5"}]}, key, "S01")
    assert g3.questions[0].error is None and g3.questions[0].suggested_points == 1.5


@pytest.mark.parametrize("raw", [float("nan"), float("inf"), float("-inf"), "NaN", "Infinity", True, False])
def test_grading_from_data_non_finite_or_bool_points_is_error(raw):
    key = load_key(EXAMPLES / "grading_key.yaml")
    g = _grading_from_data({"questions": [{"n": 1, "suggested_points": raw}]}, key, "S01")
    assert g.questions[0].error == f"pontuação ilegível: {raw}"
    assert g.questions[0].suggested_points == 0.0
    assert g.total == 0


def test_compute_total_ignores_error_results():
    key = load_key(EXAMPLES / "grading_key.yaml")
    g = Grading("S01", [QResult(1, 3, 3, "", "x"), QResult(2, 4, 4, "")], "", 0, key.scale)
    assert compute_total(g, key) == 4


# --------------------------------------------------------------------------- #
# extract_json: tolerância a cercas / lixo em volta
# --------------------------------------------------------------------------- #

def test_extract_json_plain():
    assert extract_json('{"a": 1}') == {"a": 1}


def test_extract_json_with_code_fence():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_extract_json_with_surrounding_text():
    txt = 'Claro! Aqui está:\n{"questions": [], "overall_observation": "ok"}\nEspero ajudar.'
    assert extract_json(txt)["overall_observation"] == "ok"


def test_extract_json_with_braces_inside_strings_and_prose():
    # Observação contém chaves soltas E há texto em volta: o parser tolerante
    # (raw_decode) precisa decodificar o objeto certo sem se confundir.
    txt = ('Segue a correção:\n'
           '{"questions": [{"n": 1, "suggested_points": 2, '
           '"observation": "faltou fechar a chave } no exemplo {sic}"}], '
           '"overall_observation": "ok"}\n'
           'Qualquer coisa, avise.')
    obj = extract_json(txt)
    assert obj["questions"][0]["suggested_points"] == 2
    assert "}" in obj["questions"][0]["observation"]
    assert obj["overall_observation"] == "ok"


# --------------------------------------------------------------------------- #
# build_messages: prompt do sistema + contrato JSON; respostas em branco
# --------------------------------------------------------------------------- #

def test_build_messages_structure_and_blank_answer():
    key = load_key(EXAMPLES / "grading_key.yaml")
    msgs = build_messages("PERSONA", key, ["resp1", "", "resp3"])
    assert msgs[0]["role"] == "system"
    assert "PERSONA" in msgs[0]["content"]
    assert "JSON" in msgs[0]["content"]           # contrato anexado pelo código
    user = msgs[1]["content"]
    assert "(máx: 4)" in user                     # máximo da questão 2
    assert "(em branco)" in user                  # resposta vazia sinalizada
    assert "resp3" in user


# --------------------------------------------------------------------------- #
# render_report: matriz do Resumo + seções por aluno + falha suave
# --------------------------------------------------------------------------- #

def test_render_report_summary_matrix_and_per_student():
    key = load_key(EXAMPLES / "grading_key.yaml")
    id_to_name = {"S01": "Ana Silva", "S02": "Bruno Costa"}
    results = [
        Grading("S01", [
            QResult(1, 3, 3, "ok1"), QResult(2, 3.5, 4, "ok2"), QResult(3, 3, 3, "ok3"),
        ], "muito bom", 9.5, 10),
        Grading("S02", [], "", 0, 10, error="ValueError: JSON incompleto"),
    ]
    md = render_report(key, results, id_to_name, model="gpt-5.4")
    # Cabeçalho da matriz tem uma coluna por questão + total
    assert "| Aluno | Q1 | Q2 | Q3 | Nota sugerida | Observações |" in md
    # Linha da Ana com total
    assert "9.5 / 10" in md
    # Seção individual com o slot de nota final
    assert "nota final: ____" in md
    assert "muito bom" in md
    # Aluno com erro aparece marcado, sem derrubar o relatório
    assert "erro de leitura" in md
    assert "não foi possível corrigir" in md


def test_fmt_integers_and_fractions():
    assert fmt(3.0) == "3"
    assert fmt(3.5) == "3.5"
    assert fmt(3.333333) == "3.33"


# --------------------------------------------------------------------------- #
# Chamada ao modelo: fallback de temperatura para modelos que só aceitam o padrão
# (ex.: modelos de "reasoning" da OpenAI, como gpt-5.5).
# --------------------------------------------------------------------------- #

class _FakeLLM:
    """Fake do módulo litellm: registra as chamadas e simula (ou não) a recusa
    da temperatura customizada."""
    def __init__(self, reject_temperature=False):
        self.reject_temperature = reject_temperature
        self.calls = []

    def completion(self, **kwargs):
        self.calls.append(kwargs)
        if self.reject_temperature and "temperature" in kwargs:
            raise Exception(
                "litellm.BadRequestError: OpenAIException - Unsupported value: "
                "'temperature' does not support 0.2 with this model. Only the "
                "default (1) value is supported.")
        return "RESP"


def test_is_temperature_unsupported_detects_openai_message():
    err = Exception("Unsupported value: 'temperature' does not support 0.2 with "
                    "this model. Only the default (1) value is supported.")
    assert grade._is_temperature_unsupported(err) is True


def test_is_temperature_unsupported_ignores_unrelated_errors():
    assert grade._is_temperature_unsupported(Exception("RateLimitError: 429")) is False


def test_complete_sends_temperature_by_default():
    llm = _FakeLLM()
    resp = grade._complete(llm, "gpt-5.4", [{"role": "user", "content": "x"}])
    assert resp == "RESP"
    assert len(llm.calls) == 1
    assert llm.calls[0]["temperature"] == 0.2


def test_complete_retries_without_temperature_when_rejected():
    llm = _FakeLLM(reject_temperature=True)
    resp = grade._complete(llm, "gpt-5.5", [{"role": "user", "content": "x"}])
    assert resp == "RESP"                      # sucesso na 2ª tentativa
    assert len(llm.calls) == 2
    assert "temperature" in llm.calls[0]       # 1ª: com temperatura
    assert "temperature" not in llm.calls[1]   # 2ª: usa o padrão do modelo


def test_complete_reraises_non_temperature_errors():
    class Boom:
        def completion(self, **kwargs):
            raise Exception("RateLimitError: 429 quota")
    with pytest.raises(Exception, match="429"):
        grade._complete(Boom(), "gpt-5.4", [])


def test_temperature_fallback_warns_once_per_model(monkeypatch, capsys):
    monkeypatch.setattr(grade, "_TEMP_FALLBACK_WARNED", set())
    llm = _FakeLLM(reject_temperature=True)
    for _ in range(3):
        grade._complete(llm, "openai/gpt-x", [])
    grade._complete(llm, "gemini/gem-y", [])
    err = capsys.readouterr().err
    assert err.count("[aviso]") == 2
    assert err.count("openai/gpt-x") == 1 and "gemini/gem-y" in err
    assert "temperatura" in err


def test_no_temperature_warning_when_accepted(monkeypatch, capsys):
    monkeypatch.setattr(grade, "_TEMP_FALLBACK_WARNED", set())
    grade._complete(_FakeLLM(), "openai/gpt-x", [])
    assert "[aviso]" not in capsys.readouterr().err


def test_grade_student_silences_litellm_banner(monkeypatch):
    """O litellm imprime "Give Feedback / Get Help" em todo erro, mesmo os recuperados."""
    import types
    fake = types.ModuleType("litellm")
    fake.suppress_debug_info = False
    msg = types.SimpleNamespace(content="")
    fake.completion = lambda **kw: types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=msg)])
    monkeypatch.setitem(sys.modules, "litellm", fake)
    key = grade.load_key(str(EXAMPLES / "grading_key.yaml"))
    grade.grade_student("fake/m", "prompt", key, ["a"] * len(key.questions), "S01")
    assert fake.suppress_debug_info is True


def test_load_roster_semicolon_and_accents(tmp_path):
    p = tmp_path / "roster.csv"
    p.write_text("Matrícula;Nome Completo;E-mail\n123;Ana Sá;ANA@X.BR \n", encoding="utf-8")
    assert load_roster(p) == {"ana@x.br": {"name": "Ana Sá", "matricula": "123"}}


def test_load_roster_requires_email_and_name(tmp_path):
    p = tmp_path / "roster.csv"
    p.write_text("Nome,Turma\nAna,A\n", encoding="utf-8")
    with pytest.raises(ValueError, match="e-mail"):
        load_roster(p)
    p.write_text("Email,Turma\nana@x.br,A\n", encoding="utf-8")
    with pytest.raises(ValueError, match="nome"):
        load_roster(p)


def test_resolve_identities_from_roster(tmp_path):
    students, _ = load_answers(_forms_quiz_csv(tmp_path))
    roster = {"ana@id.uff.br": {"name": "Ana Souza", "matricula": "42"}}
    assert resolve_identities(students, roster) == [
        {"name": "Ana Souza", "email": "ana@id.uff.br", "matricula": "42"}]


def test_resolve_identities_unmatched_raises(tmp_path):
    students, _ = load_answers(_forms_quiz_csv(tmp_path))
    with pytest.raises(ValueError, match="ana@id.uff.br"):
        resolve_identities(students, {"outro@x.br": {"name": "O", "matricula": ""}})


def test_resolve_identities_duplicate_email_raises():
    s = [grade.Student("a", [], {"username": "Ana@X.br"}),
         grade.Student("b", [], {"username": "ana@x.br"})]
    roster = {"ana@x.br": {"name": "Ana", "matricula": ""}}
    with pytest.raises(ValueError, match="ana@x.br"):
        resolve_identities(s, roster)


def test_resolve_identities_no_name_no_email_mentions_row():
    s = [grade.Student("a", [], {"nome": "Ana"}), grade.Student("(sem nome)", [], {})]
    with pytest.raises(ValueError, match="linha 2"):
        resolve_identities(s, None)


def test_resolve_identities_name_column_needs_no_roster():
    students, _ = load_answers(Path(__file__).resolve().parent.parent / "examples" / "answers.csv")
    ids = resolve_identities(students, None)
    assert ids[0]["name"] == "Ana Silva" and ids[0]["email"] == ""


def test_resolve_identities_custom_id_column(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("Aluno(a),Q1\nAna Silva,resp\n", encoding="utf-8")
    students, _ = load_answers(p, id_column="Aluno(a)")
    assert resolve_identities(students, None)[0]["name"] == "Ana Silva"
