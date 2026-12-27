# FitLog AI

A workout journal web app with local LLM features that helps users log training sessions from free text, query their workout history (RAG), and plan a training week with an AI agent.

![Main screen and AI-1 autofill](docs/screenshots/main.png)

## Features

- Workout journal CRUD backed by SQLite (add, view full card, edit, and delete workouts)
- AI-1 (Autofill): parses free-text descriptions into structured JSON (`type`, `durationMinutes`, `notes`) via `POST /api/ai/workout-assist` with user review before saving
- AI-2 (RAG): answers questions over saved workout notes using PostgreSQL (`pgvector`) and `embeddinggemma` via `POST /api/ai/ask`
- AI-3 (Agent): reads workout history for a period and creates planned workouts using tool calls via `POST /api/ai/agent`
- Resilience & security: timeouts, retries (up to 2), Circuit Breaker (threshold 3, cooldown 30s), rate limiting (10 req/min → HTTP 429), `num_predict: 500`, graceful HTTP 503/504/502 handling, `fitlog.ai` telemetry logging, and XML-escaped prompt-injection guards (`SECURITY:` prompt rules)

## Screenshots

![AI-2 RAG search over workout notes](docs/screenshots/rag.png)
![AI-3 planning agent and workout list](docs/screenshots/agent-workouts.png)

## Architecture

![Architecture diagram](docs/architecture.png)

## Tech stack

Python, Flask, SQLite, PostgreSQL + pgvector, Ollama (`qwen3:4b-instruct`, `embeddinggemma`), HTML/CSS/JavaScript, pytest

## Project structure

- `src/app.py` — Flask routes and server entry point
- `src/ai_service.py` — AI-1 autofill service (`prompts/ai1-system.txt`, `temperature=0.2`)
- `src/rag_service.py` — AI-2 PostgreSQL/`pgvector` RAG search (`prompts/ai2-rag-system.txt`)
- `src/agent_service.py`, `src/agent_tools.py` — AI-3 planning agent and tool calls (`prompts/ai3-system.txt`)
- `src/ai_resilience.py` — timeouts, retries, Circuit Breaker, rate limiter, XML escaping, and telemetry
- `src/templates/index.html`, `src/static/app.js`, `src/static/style.css` — web UI
- `tests/` — automated and security tests (`test_app.py`, `test_agent.py`, `test_security.py`)
- `docs/` — AI log (`ai-log.md`), architecture diagram (`architecture.png`), backlog (`backlog.md`), code review (`code-review.md`), and screenshots (`screenshots/`)

## How to run

1. Clone the repository and install dependencies:
   ```bash
   git clone [https://github.com/karpetskyysvitoslav-ux/workout-journal.git](https://github.com/karpetskyysvitoslav-ux/workout-journal.git)
   cd workout-journal
   python -m venv .venv
   source .venv/Scripts/activate  # Git Bash on Windows
   pip install -r requirements.txt
   ```
2. Install and start Ollama, then pull the LLM model (and `embeddinggemma` for RAG):
   ```bash
   ollama pull qwen3:4b-instruct
   ollama pull embeddinggemma
   ollama list
   ```
   You can verify Ollama is running at `http://localhost:11434` (`Ollama is running`). Optional environment variables: `OLLAMA_ENDPOINT` (default `http://localhost:11434`), `OLLAMA_MODEL` (default `qwen3:4b-instruct`), `OLLAMA_TIMEOUT` (default `180` s).
3. Start the PostgreSQL + `pgvector` container (`ragdb`) for AI-2 RAG search:
   ```bash
   docker start ragdb
   ```
4. Configure your local `.env` file if needed (excluded from Git) and start the app:
   ```bash
   python src/app.py
   ```
   The SQLite database is created automatically at `src/workouts.db`.
5. Open `http://127.0.0.1:5000`.

## Tests

```bash
pytest
```

## What I learned

- Built reliable local LLM integrations that degrade gracefully (`503`/`429`) without crashing core CRUD workflows.
- Applied defense-in-depth against prompt injection (`SECURITY:` rules, `wrap_untrusted_xml`, and automated tests in `tests/test_security.py`) and observed how small local models can skip tool calls on simple date queries.
- Logged latency and token metrics (`fitlog.ai`) to evaluate prompt changes systematically.

## Author

Sviatoslav Karpetskyy · [GitHub](https://github.com/karpetskyysvitoslav-ux) · [Portfolio](https://karpetskyysvitoslav-ux.github.io)