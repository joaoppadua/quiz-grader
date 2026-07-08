# Quiz Grader — seu TA de correção

Um script de terminal que lê o **gabarito** de uma prova discursiva, as
**respostas dos alunos** e um **prompt de sistema**, e escreve **um** relatório
em Markdown com **notas sugeridas e observações** — para você dar a palavra
final. Pensado para provas de Direito (respostas dissertativas), mas serve para
qualquer prova discursiva.

- **Você corrige menos.** O script sugere pontos por questão + total + observações; você só edita.
- **Trocar de modelo é uma palavra.** OpenAI, Gemini, modelos locais (Ollama) ou Claude, via [LiteLLM](https://github.com/BerriAI/litellm).
- **Privacidade.** Os **nomes dos alunos nunca são enviados** à API — só as respostas, com um id interno (`S01`, `S02`…). O nome volta apenas no seu relatório local.

---

## Instalação

Escolha **um** dos três caminhos abaixo. Todos exigem Python **3.9+** e instalam
o mesmo conjunto de dependências de runtime.

### venv + pip

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### conda / mamba

```bash
# cria o ambiente (as deps PyPI vêm do requirements.txt) e o ativa
conda env create -f environment.yml   # ou: mamba env create -f environment.yml
conda activate quiz-grader            # ou: mamba activate quiz-grader
```

### pixi

```bash
# instala tudo (conda + PyPI) a partir do pixi.toml, num ambiente isolado do projeto
pixi install
```

---

Feito **qualquer** um dos caminhos, copie o `.env` e preencha **apenas a chave do
provedor que você usa**:

```bash
cp .env.example .env
# edite .env: GEMINI_API_KEY=... (ou OPENAI_API_KEY, ANTHROPIC_API_KEY)
```

> **Rodar.** Com o ambiente **ativado** (venv, conda ou mamba), os comandos são
> idênticos — ex.: `python grade.py --key examples/grading_key.yaml --answers
> examples/answers.csv`. No **pixi** não precisa ativar nada: prefixe com
> `pixi run` (ex.: `pixi run grade -- --key examples/grading_key.yaml --answers
> examples/answers.csv`). Para modelos locais via [Ollama](https://ollama.com),
> nenhuma chave é necessária — nada sai da sua máquina.

---

## Os três arquivos que você controla

| Arquivo | O que é | Com que frequência você mexe |
|---|---|---|
| `system_prompt.md` | O "cérebro" do corretor: papel, método e calibração. | Raramente. |
| `grading_key.yaml` | O gabarito **desta** prova: questões, respostas-modelo, pesos e suas instruções. | A cada prova. |
| `answers.csv` | As respostas dos alunos (formato largo). | A cada prova. |

Comece pelo **template em branco** — copie e preencha, sem copiar e colar do
exemplo:

```bash
cp grading_key.template.yaml prova-2026-01.yaml
```

Há também um exemplo já preenchido em [`examples/`](examples/) para referência.

### 1. Gabarito (a partir de [`grading_key.template.yaml`](grading_key.template.yaml))

Preencha os campos entre `< >`. Textos longos usam `|` (bloco) — escreva à
vontade (pode usar Markdown). A **ordem das questões** aqui deve ser a mesma
ordem das colunas de resposta no CSV. Campos omitidos assumem padrões sensatos
(idioma `Portuguese`, rigor `brando`).

```yaml
quiz: "Direito Constitucional — Semana 3"
grading:
  scale: 10                 # nota máxima total
  language: Portuguese
  strictness: moderado      # texto livre
  partial_credit: true
  blank_answer_score: 0
  instructions: |           # o que você quer orientar nesta prova
    Conceda crédito parcial com generosidade...
questions:
  - weight: 3               # opcional; se todos forem omitidos, divide igual
    question: |
      <enunciado>
    model_answer: |
      <resposta esperada / rubrica>
    notes: |                # opcional
      <erros comuns>
```

Os `weight` são reescalados para somar a `scale`. Se você omitir **todos**, a
nota é dividida igualmente entre as questões. Se **misturar** (alguns com peso,
outros sem), as questões sem peso contam como peso `1` e entram no rateio — na
dúvida, defina o peso de todas ou de nenhuma.

### 2. Respostas (`answers.csv`) — formato largo

Uma linha por aluno. Uma coluna identifica o aluno; as demais são as respostas
a Q1..QN, **da esquerda para a direita**, na mesma ordem do gabarito.

```csv
Nome,Q1,Q2,Q3
Ana Silva,"resposta 1...","resposta 2...","resposta 3..."
```

- A coluna de identificação é detectada automaticamente (`Nome`, `Email`,
  `Username`, `Aluno`, `Matrícula`…) ou informe com `--id-column "Nome"`.
- Colunas de controle de formulários são ignoradas: `Carimbo de data/hora`/
  `Timestamp` e a nota total do quiz (`Total score`/`Pontuação`).
- Exportações de **quiz do Google Forms** funcionam direto, mesmo quando trazem
  três colunas por pergunta (a resposta e mais `[Score]`/`[Feedback]` —
  ou `[Pontuação]`/`[Comentários]`): as colunas de nota e feedback são
  descartadas e só a resposta é enviada ao modelo. Confira com `--dry-run`.

---

## Uso

**1. Confira antes de gastar (sem chamar a API):**

```bash
python grade.py --key examples/grading_key.yaml --answers examples/answers.csv --dry-run
```

Mostra o mapeamento **coluna → questão**, a tabela **id → nome** e o **prompt
montado** — para você ver se tudo bateu.

**2. Corrija de verdade:**

```bash
python grade.py --key examples/grading_key.yaml --answers examples/answers.csv --out report.md
# usa o modelo padrão (gemini/gemini-3.5-flash); troque com --model se quiser
```

**3. Abra `report.md`.** No topo, o **Resumo** (nota por questão + total de toda
a turma); abaixo, a análise por aluno com espaço para a `nota final: ____`.

### Opções

| Flag | Padrão | Para quê |
|---|---|---|
| `--key` | — | Gabarito YAML (obrigatório). |
| `--answers` | — | CSV de respostas (obrigatório). |
| `--model` | `QUIZ_GRADER_MODEL` ou `gemini/gemini-3.5-flash` | Modelo do LiteLLM. |
| `--system-prompt` | `system_prompt.md` | Trocar o "cérebro" do corretor. |
| `--out` | `report.md` | Onde salvar o relatório. |
| `--id-column` | (detectar) | Nome da coluna que identifica o aluno. |
| `--dry-run` | — | Monta os prompts sem chamar a API. |
| `--limit N` | — | Corrigir só os N primeiros (teste barato). |

### Strings de modelo (LiteLLM)

| Provedor | `--model` | Chave no `.env` |
|---|---|---|
| Google Gemini **(padrão)** | `gemini/gemini-3.5-flash` | `GEMINI_API_KEY` |
| OpenAI (ChatGPT) | `gpt-5.5` | `OPENAI_API_KEY` |
| Anthropic (Claude) | `claude-sonnet-5` | `ANTHROPIC_API_KEY` |
| Local (Ollama) | `ollama/llama3.1` | — (nada sai da máquina) |

> Dica: comece com `--limit 2` em um modelo barato para calibrar as instruções
> do gabarito e o tom das observações antes de rodar a turma inteira.
>
> Modelos de *reasoning* (ex.: `gpt-5.5`) que só aceitam a temperatura padrão são
> detectados automaticamente — o corretor refaz a chamada sem a temperatura
> customizada, sem configuração extra.

A escolha do modelo **muda as notas**: em provas discursivas, modelos diferentes
tendem a ser mais ou menos generosos (ver `tests/model-comparison/`). Escolha um
modelo e mantenha-o para uma mesma turma, por justiça entre os alunos.

---

## Privacidade

Os nomes dos alunos **não são enviados** ao provedor: cada aluno vira um id
interno (`S01`…) nas chamadas, e o nome só é reanexado localmente no relatório.
Se quiser que **nada** saia da sua máquina, use um modelo local via Ollama — é o
mesmo comando, trocando o `--model`.

---

## Testes

Os testes usam **pytest** (ferramenta de desenvolvimento — fora do runtime, por
isso não está no `requirements.txt`).

- **conda / mamba** e **pixi** já trazem o pytest no ambiente:
  - conda/mamba (ambiente ativo): `pytest tests/ -q`
  - pixi: `pixi run test`
- **venv + pip**: instale antes — `pip install pytest && pytest tests/ -q`

Cobrem as funções puras (leitura do gabarito e do CSV, anonimização, soma da
nota, montagem do prompt e geração do relatório) — sem gastar tokens.
