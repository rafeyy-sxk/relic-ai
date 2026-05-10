# Relic

![Python](https://img.shields.io/badge/Python-3.11-blue?logo=python&logoColor=white)
![Typer](https://img.shields.io/badge/Typer-CLI-000000?logo=typer&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-2.0%20Flash-4285F4?logo=google&logoColor=white)
![OpenAI](https://img.shields.io/badge/OpenAI-GPT--4o--mini-412991?logo=openai&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-llama3.2-000000)
![pytest](https://img.shields.io/badge/pytest-tested-0A9EDC?logo=pytest&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green)

**Relic** is a CLI tool that autonomously refactors legacy Python code using a **test-driven safety net**. It generates tests for existing code, refactors the implementation, runs the tests to verify correctness is preserved, and commits the result to a new git branch — all automatically.

---

## How It Works

```
legacy_file.py
      │
      ▼
1. Analyse existing behaviour
      │
      ▼
2. Generate pytest test suite  ←── AI (Ollama / Gemini / OpenAI)
      │
      ▼
3. Run tests → confirm they pass against the original
      │
      ▼
4. Refactor implementation      ←── AI
      │
      ▼
5. Run tests again → verify correctness preserved
      │
      ▼
6. git commit to feature/relic-<filename> branch
      │
      ▼
refactored_file.py  ✓
```

If tests fail after refactoring, Relic retries (up to 3 attempts) before aborting without modifying your codebase.

---

## Features

| Feature | Description |
|---|---|
| Auto test generation | Generates a full `pytest` suite before touching any code |
| Safety net | Refactoring only commits if tests still pass |
| Multi-provider | Ollama (free/local) → OpenAI → Gemini fallback chain |
| Git integration | Creates a clean feature branch via GitPython |
| Structured logging | JSON logs for every run in `.relic/logs/` |
| Zero cost option | Fully functional with Ollama + llama3.2 (no API keys needed) |

---

## Install

```bash
git clone https://github.com/yourusername/relic-ai.git
cd relic-ai
pip install -e .
```

This exposes the `relic` CLI command globally.

---

## Usage

### Basic — refactor a file (auto-selects provider)

```bash
relic path/to/legacy_file.py
```

Provider selection order:
1. **Ollama** — if `ollama serve` is running locally (free, no key needed)
2. **Gemini** — if `GOOGLE_API_KEY` is set
3. **OpenAI** — if `OPENAI_API_KEY` is set

### Specify a model explicitly

```bash
relic path/to/legacy_file.py --model gemini-2.0-flash
relic path/to/legacy_file.py --model gpt-4o-mini
relic path/to/legacy_file.py --model llama3.2   # requires Ollama
```

### Use OpenAI inline

```bash
OPENAI_API_KEY=sk-... relic path/to/legacy_file.py
```

### Dry run — generate tests only, do not refactor

```bash
relic path/to/legacy_file.py --dry-run
```

### Options

```
relic [OPTIONS] FILE

Arguments:
  FILE  Path to the legacy Python file to refactor

Options:
  --model TEXT       AI model to use [default: auto-detect]
  --dry-run          Generate tests only, skip refactoring
  --no-commit        Refactor in-place without git commit
  --retries INT      Max refactor retries on test failure [default: 3]
  --verbose          Show full agent reasoning
  --help             Show this message and exit
```

---

## Project Structure

```
relic-ai/
├── relic/
│   ├── __init__.py
│   ├── cli.py              # Typer CLI entrypoint
│   ├── pipeline.py         # Orchestrates analyse → test → refactor → verify → commit
│   ├── providers/
│   │   ├── base.py         # Abstract LLMProvider
│   │   ├── ollama.py       # Ollama (local)
│   │   ├── gemini.py       # Google Gemini
│   │   └── openai.py       # OpenAI
│   ├── git_ops.py          # GitPython branch + commit helpers
│   ├── test_runner.py      # pytest subprocess wrapper
│   └── logger.py           # Structured JSON logger
├── tests/
│   └── test_pipeline.py
├── .env.example
├── pyproject.toml
└── README.md
```

---

## Provider Setup

### Option 1 — Ollama (free, runs locally)

```bash
# Install Ollama: https://ollama.com
ollama pull llama3.2
ollama serve
# No API key needed — relic auto-detects a running Ollama instance
```

### Option 2 — Google Gemini

```bash
cp .env.example .env
# Add GOOGLE_API_KEY to .env
```

Get a free key at [https://aistudio.google.com](https://aistudio.google.com).

### Option 3 — OpenAI

```bash
cp .env.example .env
# Add OPENAI_API_KEY to .env
```

---

## Example Output

```
$ relic src/legacy_parser.py

[1/4] Analysing legacy_parser.py...
[2/4] Generating test suite...  ✓  9 tests generated
[3/4] Running tests against original... ✓  9/9 passed
[4/4] Refactoring...            ✓  tests still passing (9/9)

Committed to branch: feature/relic-legacy_parser
Changes: 87 lines → 54 lines (-38%), cyclomatic complexity 12 → 5
```

---

## Logging

Every run produces a structured JSON log in `.relic/logs/`:

```json
{
  "timestamp": "2025-05-10T14:32:01Z",
  "file": "src/legacy_parser.py",
  "provider": "ollama/llama3.2",
  "tests_generated": 9,
  "tests_passed_before": 9,
  "tests_passed_after": 9,
  "lines_before": 87,
  "lines_after": 54,
  "branch": "feature/relic-legacy_parser",
  "success": true
}
```

---

## License

MIT
