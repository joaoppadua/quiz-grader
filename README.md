# Quiz Grader — seu TA de correção

Um script de terminal que lê o **gabarito** de uma prova discursiva, as
**respostas dos alunos** e um **prompt de sistema**, corrige cada resposta com
**dois modelos** de IA e mostra a você, numa página local, só as respostas em que
eles **divergem** — para você dar a palavra final. No fim, escreve as notas
finais em Markdown. Pensado para provas de Direito (respostas dissertativas), mas serve para
qualquer prova discursiva.

- **Você corrige menos.** Dois modelos sugerem pontos por questão + observações; você só decide onde eles discordam (e em algumas auditorias aleatórias).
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

### uv (venv)

```bash
# cria o .venv do projeto e instala as dependências nele
uv venv
uv pip install -r requirements.txt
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
# edite .env: GEMINI_API_KEY=... e OPENAI_API_KEY=...
```

O fluxo padrão usa **dois modelos** (Gemini e OpenAI), então precisa das **duas**
chaves: `GEMINI_API_KEY` e `OPENAI_API_KEY`. Só a chave do provedor de cada modelo
que você escolher com `--models` é necessária (modelos locais via Ollama não
precisam de chave).

> **Rodar.** Com o venv **ativado**, os comandos são idênticos — ex.: `python
> grade.py run --key examples/grading_key.yaml --answers examples/answers.csv`.
> No **uv** não precisa ativar nada: prefixe com `uv run` (ex.: `uv run python
> grade.py run --key examples/grading_key.yaml --answers examples/answers.csv`).
> No **pixi** também não: prefixe com
> `pixi run` (ex.: `pixi run grade -- run --key examples/grading_key.yaml --answers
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

### 3. Lista de alunos (`--roster`)

Opcional. Quando o CSV de respostas não traz o nome do aluno (como nas exportações
do Google Forms, que só têm o e-mail), passe uma lista de alunos com `--roster`: o
script casa pelo **e-mail** e recupera o nome e a matrícula, que entram nos
documentos finais. Separador vírgula **ou** ponto e vírgula; o cabeçalho precisa
ter uma coluna de e-mail (`E-mail`, `Email`…), uma de nome (`Nome Completo`,
`Nome`…) e, opcionalmente, `Matrícula`:

```csv
Matrícula;Nome Completo;E-mail
2024001;Ana Silva;ana.silva@exemplo.edu.br
2024002;Bruno Souza;bruno.souza@exemplo.edu.br
```

Os nomes e e-mails ficam só na sua máquina; nada disso é enviado à API.

---

## Uso

O fluxo tem três passos: **`run`** (dois modelos corrigem todos os alunos) →
**`review`** (você decide na página local) → **Finalizar** (gera os documentos
finais).

**1. Confira antes de gastar (sem chamar a API):**

```bash
python grade.py run --key examples/grading_key.yaml --answers examples/answers.csv --dry-run
```

Mostra o mapeamento **coluna → questão**, a tabela **id → nome** e o **prompt
montado** — para você ver se tudo bateu.

**2. Corrija de verdade, com os dois modelos:**

```bash
python grade.py run --key examples/grading_key.yaml --answers examples/answers.csv \
    --roster alunos.csv
```

Cada aluno é corrigido pelos dois modelos e o resultado é salvo **aluno por
aluno** no diretório da rodada (`runs/<prova>-<data>/`, ou o que você passar em
`--out-dir`). No fim, o terminal mostra a concordância entre os modelos por
questão e quantos itens vão para a sua revisão.

**3. Revise as divergências:**

```bash
python grade.py review runs/<prova>-<data>
```

Abre no navegador uma página **local** (só no seu computador, em `127.0.0.1`).
Para cada item, ela mostra a resposta do aluno, a nota e a observação de cada
modelo e a média, e você escolhe os pontos (pode usar a média ou a nota de um dos
modelos) e, se quiser, deixa uma nota. As decisões são **salvas a cada clique**;
pode fechar e voltar depois. Quando todos os itens obrigatórios (não as auditorias) estiverem
decididos, o botão **Finalizar** é habilitado.

**4. Finalize.** O botão **Finalizar** da página (ou `python grade.py finalize
runs/<prova>-<data>`, que recusa e lista o que falta se ainda houver itens sem
decisão) escreve dois arquivos no diretório da rodada — ver
[Documentos finais](#documentos-finais).

### Quais respostas vão para a sua revisão

- **Divergência:** a diferença entre os modelos é de **15% ou mais dos pontos da
  questão**, numa questão **sinalizada** — ICC abaixo de **0,75** e |Δ| médio de
  **5% ou mais** dos pontos da questão (ver [Concordância](#concordância-entre-os-modelos-icca1)).
- **Discrepância extrema:** diferença de **40% ou mais** dos pontos, nas demais
  questões (as não sinalizadas).
- **Erro do modelo:** um dos modelos falhou ou não devolveu a nota daquela questão.
- **Auditoria:** **2 respostas aleatórias por questão** (entre as que não têm outro
  motivo), para você conferir se os modelos concordam *e* acertam.

Divergência, discrepância extrema e erro do modelo **precisam** de decisão sua para finalizar; as auditorias são opcionais (se você não decidir, vale a média dos modelos).

### Nota final

A nota de cada questão é a **sua decisão**, quando houver; senão, a **média dos
dois modelos**. O total soma as questões, é **limitado à escala** da prova e
**arredondado uma única vez**, para **1 casa decimal** (meio para cima: 7,25
vira 7,3). Se alguma questão ficar sem nota (modelo com erro e sem decisão sua),
a rodada não finaliza.

### Documentos finais

Escritos no diretório da rodada:

- **`relatorio-final.md`** — para você: parâmetros, concordância por questão,
  notas finais (com `*` onde a nota é decisão sua), detalhe por aluno com o que cada
  modelo disse e a lista dos itens revisados.
- **`notas-finais.md`** — uma tabela simples (`id`, `nome`, `email`, `matrícula`,
  `Q1…Qn`, `total`, `revisadas`) pensada para o **agente que lança as notas na
  planilha da instituição**: ele deve ler **esse** arquivo e usar `email` ou
  `matrícula` para localizar cada aluno e lançar o `total`.

`notas-finais.md` só existe **completo**: se você mudar qualquer nota depois de
finalizar, os dois arquivos são **apagados** e é preciso finalizar de novo — assim
um agente nunca lê notas desatualizadas.

### Concordância entre os modelos (ICC(A,1))

O **ICC(A,1)** (McGraw & Wong) mede o quanto dois avaliadores dão **os mesmos
pontos** aos mesmos alunos, em cada questão: vai de ≤ 0 (nenhuma concordância) a 1
(concordância total) e, por ser de *concordância absoluta*, também penaliza quando
um modelo é sistematicamente mais generoso que o outro. Pela referência de Koo & Li
(2016), abaixo de 0,5 a concordância é fraca, de 0,5 a 0,75 é moderada, de 0,75 a
0,9 é boa e acima de 0,9 é excelente — por isso o limiar padrão de **0,75**.

### Retomar uma rodada interrompida

Se o `run` for interrompido (erro de rede, limite da API, Ctrl+C), nada se perde:
cada aluno corrigido já está salvo. Rode **o mesmo comando** com o **mesmo
`--out-dir`** e ele continua de onde parou, sem refazer o que já foi corrigido —
ao interromper, o terminal imprime o comando exato. Use `--out-dir` explícito: o
diretório padrão inclui a data de hoje e, no dia seguinte, apontaria para outra
pasta.

### Correção com um único modelo (modo antigo)

Com `--model`, o script se comporta como antes: um só modelo, **um** relatório
(`--out`, padrão `report.md`), sem revisão nem diretório de rodada:

```bash
python grade.py run --key examples/grading_key.yaml --answers examples/answers.csv \
    --model gemini/gemini-3.5-flash --out report.md
```

Abra `report.md`: no topo, o **Resumo** (nota por questão + total da turma); abaixo,
a análise por aluno com espaço para a `nota final: ____`. (Rodar `grade.py` sem
subcomando equivale a `grade.py run`.)

### Opções

**`grade.py run`**

| Flag | Padrão | Para quê |
|---|---|---|
| `--key` | — | Gabarito YAML (obrigatório). |
| `--answers` | — | CSV de respostas (obrigatório). |
| `--roster` | — | Lista de alunos (e-mail → nome/matrícula). |
| `--models A B` | `QUIZ_GRADER_MODELS` ou `gemini/gemini-4-carbon openai/gpt-6.2-astra` | Exatamente dois modelos do LiteLLM. |
| `--model` | — | Um único modelo: relatório simples (`--out`), sem revisão. Não combina com `--models`. |
| `--out-dir` | `runs/<prova>-<data>` | Diretório da rodada (use o mesmo para retomar). |
| `--icc-threshold` | `0.75` | ICC abaixo do qual a questão é sinalizada. |
| `--gap-threshold` | `0.15` | Diferença (fração dos pontos da questão) que gera item de divergência. |
| `--audit-per-question` | `2` | Respostas sorteadas por questão para auditoria. |
| `--system-prompt` | `system_prompt.md` | Trocar o "cérebro" do corretor. |
| `--out` | `report.md` | Relatório do modo `--model`. |
| `--id-column` | (detectar) | Nome da coluna que identifica o aluno. |
| `--dry-run` | — | Monta os prompts sem chamar a API. |
| `--limit N` | — | Corrigir só os N primeiros (teste barato). |

**`grade.py review <dir>`**

| Flag | Para quê |
|---|---|
| `--no-browser` | Não abrir o navegador sozinho (o endereço é impresso no terminal). |

**`grade.py finalize <dir>`** — sem opções: gera `relatorio-final.md` e
`notas-finais.md`, ou lista o que ainda falta decidir.

### Strings de modelo (LiteLLM)

| Provedor | Modelo | Chave no `.env` |
|---|---|---|
| Google Gemini **(padrão, 1º modelo)** | `gemini/gemini-4-carbon` | `GEMINI_API_KEY` |
| OpenAI (ChatGPT) **(padrão, 2º modelo)** | `openai/gpt-6.2-astra` | `OPENAI_API_KEY` |
| Anthropic (Claude) | `claude-sonnet-5` | `ANTHROPIC_API_KEY` |
| Local (Ollama) | `ollama/llama3.1` | — (nada sai da máquina) |

O padrão (os dois primeiros) exige **as duas chaves**, `GEMINI_API_KEY` e
`OPENAI_API_KEY`. Para trocar os modelos, use `--models A B` ou
`QUIZ_GRADER_MODELS=A,B` no `.env`. Para o modo de um modelo só, `--model X`
(ex.: `--model gemini/gemini-3.5-flash`) mantém o relatório antigo.

> Dica: comece com `--limit 2` para calibrar as instruções do gabarito e o tom das
> observações antes de rodar a turma inteira.
>
> Modelos de *reasoning* (ex.: `gpt-5.5`) que só aceitam a temperatura padrão são
> detectados automaticamente — o corretor refaz a chamada sem a temperatura
> customizada, sem configuração extra.

**Por que dois modelos?** A escolha do modelo **muda as notas**: em provas
discursivas, modelos diferentes tendem a ser mais ou menos generosos (ver
`tests/model-comparison/`: na comparação de julho, numa escala de 0 a 100, o
gemini-3.5-flash deu em média ~8,7 pontos a mais que o gpt-5.4). Em vez de
apostar em um só, o script usa dois e leva à sua revisão
justamente as respostas em que a escolha do modelo faria diferença. Onde eles
concordam, a média vale; onde divergem, a palavra é sua — por justiça entre os
alunos.

---

## Privacidade

Os nomes dos alunos **não são enviados** ao provedor: cada aluno vira um id
interno (`S01`…) nas chamadas, e o nome só é reanexado localmente nos documentos.
Se quiser que **nada** saia da sua máquina, use modelos locais via Ollama — é o
mesmo comando, trocando `--models` (ou `--model`).

O **diretório da rodada** (`runs/…`) contém **nomes, e-mails, matrículas e as
respostas dos alunos**. Por isso `runs/` está no `.gitignore`: não o versione nem o
compartilhe. A página de revisão roda só em `127.0.0.1` (não é acessível pela rede).

---

## Testes

Os testes usam **pytest** (ferramenta de desenvolvimento — fora do runtime, por
isso não está no `requirements.txt`).

- **pixi** já traz o pytest no ambiente: `pixi run test`
- **uv**: instale antes — `uv pip install pytest && uv run python -m pytest tests/ -q`
- **venv + pip**: instale antes — `pip install pytest && python -m pytest tests/ -q`

Cobrem as funções puras (leitura do gabarito e do CSV, anonimização, soma da
nota, montagem do prompt, concordância entre modelos, retomada da rodada, página
de revisão e documentos finais) — sem gastar tokens.
