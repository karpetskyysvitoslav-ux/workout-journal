import logging
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

try:
    from ai_service import (
        AiError,
        AiInvalidResponseError,
        AiService,
        AiTimeoutError,
        AiUnavailableError,
    )
    from agent_service import AgentService
    from agent_tools import AgentTools
    from ai_resilience import FixedWindowRateLimiter
    from rag_service import DEFAULT_TOP_K, RagService
except ImportError:
    from src.ai_service import (
        AiError,
        AiInvalidResponseError,
        AiService,
        AiTimeoutError,
        AiUnavailableError,
    )
    from src.agent_service import AgentService
    from src.agent_tools import AgentTools
    from src.ai_resilience import FixedWindowRateLimiter
    from src.rag_service import DEFAULT_TOP_K, RagService


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024


def _configure_ai_logging() -> None:
    ai_logger = logging.getLogger("fitlog.ai")
    ai_logger.setLevel(logging.INFO)
    if not ai_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s %(name)s: %(message)s")
        )
        ai_logger.addHandler(handler)
        ai_logger.propagate = False


_configure_ai_logging()
ai_service = AiService()
rag_service = RagService()
agent_service = AgentService()
AI_RATE_LIMITED_PATHS = frozenset({
    "/api/ai/workout-assist",
    "/api/ai/reindex",
    "/api/ai/ask",
    "/api/ai/agent",
})
ai_rate_limiter = FixedWindowRateLimiter(limit=10, window_seconds=60.0)


@app.before_request
def enforce_ai_rate_limit():
    if not app.config.get("AI_RATE_LIMIT_ENABLED", not app.testing):
        return None
    if request.method == "POST" and request.path in AI_RATE_LIMITED_PATHS:
        if not ai_rate_limiter.allow():
            app.logger.warning("ai_rate_limited path=%s", request.path)
            return jsonify(error="Забагато запитів, спробуйте за хвилину"), 429
    return None


@app.errorhandler(413)
def request_entity_too_large(error):
    return jsonify(error="Request body must not exceed 16 KB"), 413


DATABASE_PATH = Path(__file__).resolve().parent / "workouts.db"


def get_database_connection():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with closing(get_database_connection()) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS workouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                activity_type TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL,
                notes TEXT
            )
            """
        )


def fetch_workout_by_id(connection, workout_id):
    return connection.execute(
        """
        SELECT id, date, activity_type, duration_minutes, notes
        FROM workouts
        WHERE id = ?
        """,
        (workout_id,),
    ).fetchone()


def _sync_workout_to_rag(workout: dict) -> None:
    try:
        rag_service.index_workout(workout)
    except AiError as exc:
        app.logger.warning("RAG sync failed for workout %s: %s", workout.get("id"), exc)


def _delete_workout_from_rag(workout_id: int) -> None:
    try:
        rag_service.delete_workout(workout_id)
    except AiError as exc:
        app.logger.warning("RAG delete failed for workout %s: %s", workout_id, exc)


def validate_workout_payload(payload):
    if not isinstance(payload, dict):
        return None, "Request body must be a JSON object"

    workout_date = payload.get("date")
    activity_type = payload.get("activity_type")
    duration_minutes = payload.get("duration_minutes")
    notes = payload.get("notes", "")

    if not isinstance(workout_date, str):
        return None, "Date is required"
    try:
        parsed_date = date.fromisoformat(workout_date)
    except ValueError:
        return None, "Date must use the YYYY-MM-DD format"
    if parsed_date.isoformat() != workout_date:
        return None, "Date must use the YYYY-MM-DD format"

    if not isinstance(activity_type, str) or not activity_type.strip():
        return None, "Activity type is required"
    if len(activity_type.strip()) > 100:
        return None, "Activity type must not exceed 100 characters"
    if isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int):
        return None, "Duration must be an integer from 1 to 300 minutes"
    if duration_minutes < 1 or duration_minutes > 300:
        return None, "Duration must be an integer from 1 to 300 minutes"
    if not isinstance(notes, str):
        return None, "Notes must be a string"
    if len(notes.strip()) > 500:
        return None, "Notes must not exceed 500 characters"

    return {
        "date": workout_date,
        "activity_type": activity_type.strip(),
        "duration_minutes": duration_minutes,
        "notes": notes.strip(),
    }, None


initialize_database()


def _list_workouts_by_range(from_date: str | None, to_date: str | None) -> list[dict]:
    clauses = []
    params: list[str] = []
    if from_date:
        clauses.append("date >= ?")
        params.append(from_date)
    if to_date:
        clauses.append("date <= ?")
        params.append(to_date)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"""
        SELECT id, date, activity_type, duration_minutes, notes
        FROM workouts
        {where_sql}
        ORDER BY date ASC, id ASC
    """
    with closing(get_database_connection()) as connection:
        rows = connection.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def _create_workout_record(workout: dict) -> dict:
    with closing(get_database_connection()) as connection, connection:
        cursor = connection.execute(
            """
            INSERT INTO workouts (date, activity_type, duration_minutes, notes)
            VALUES (?, ?, ?, ?)
            """,
            (
                workout["date"],
                workout["activity_type"],
                workout["duration_minutes"],
                workout["notes"],
            ),
        )
        workout_id = cursor.lastrowid
        row = fetch_workout_by_id(connection, workout_id)
    created = dict(row)
    _sync_workout_to_rag(created)
    return created


def _build_agent_tools() -> AgentTools:
    return AgentTools(
        list_workouts_fn=_list_workouts_by_range,
        create_workout_fn=_create_workout_record,
        validate_workout_fn=validate_workout_payload,
    )


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    return jsonify(status="ok")


@app.post("/api/ai/workout-assist")
def workout_assist():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    description = payload.get("description")
    if not isinstance(description, str) or not description.strip():
        return jsonify(error="Введіть опис тренування"), 400

    cleaned = description.strip()
    if len(cleaned) > 1000:
        return jsonify(error="Опис тренування не може перевищувати 1000 символів"), 400

    try:
        suggestion, warnings = ai_service.parse_workout(cleaned)
    except AiUnavailableError as exc:
        app.logger.error("AI-1 unavailable (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 503
    except AiTimeoutError as exc:
        app.logger.error("AI-1 timeout (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 504
    except AiInvalidResponseError as exc:
        app.logger.error("AI-1 invalid_response (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 502

    data = asdict(suggestion)
    if warnings:
        return (
            jsonify(
                error=" ".join(warnings) + " Перевірте та заповніть поля вручну.",
                data=data,
                warnings=warnings,
            ),
            422,
        )
    return jsonify(data=data, warnings=[]), 200


@app.get("/api/ai/rag-status")
def rag_status():
    with closing(get_database_connection()) as connection:
        row = connection.execute("SELECT COUNT(*) FROM workouts").fetchone()
        workouts_count = int(row[0]) if row else 0
    state = rag_service.status()
    status_code = 200 if state.get("available") else 503
    return jsonify(workouts_count=workouts_count, **state), status_code


@app.post("/api/ai/reindex")
def rag_reindex():
    with closing(get_database_connection()) as connection:
        rows = connection.execute(
            """
            SELECT id, date, activity_type, duration_minutes, notes
            FROM workouts
            ORDER BY id ASC
            """
        ).fetchall()
    workouts = [dict(row) for row in rows]
    try:
        result = rag_service.reindex_all(workouts)
    except AiUnavailableError as exc:
        app.logger.error("AI-2-reindex unavailable (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 503
    except AiTimeoutError as exc:
        app.logger.error("AI-2-reindex timeout (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 504
    except AiInvalidResponseError as exc:
        app.logger.error("AI-2-reindex invalid_response (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 502
    return jsonify(result), 200


@app.post("/api/ai/ask")
def rag_ask():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    question = payload.get("question")
    if not isinstance(question, str) or not question.strip():
        return jsonify(error="Введіть запитання про тренування"), 400

    cleaned_question = question.strip()
    if len(cleaned_question) > 1000:
        return jsonify(error="Запитання не може перевищувати 1000 символів"), 400

    top_k = payload.get("top_k", DEFAULT_TOP_K)
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1 or top_k > 10:
        return jsonify(error="Параметр top_k має бути цілим числом від 1 до 10"), 400

    try:
        result = rag_service.answer_question(cleaned_question, top_k=top_k)
    except AiUnavailableError as exc:
        app.logger.error("AI-2 unavailable (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 503
    except AiTimeoutError as exc:
        app.logger.error("AI-2 timeout (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 504
    except AiInvalidResponseError as exc:
        app.logger.error("AI-2 invalid_response (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 502

    return (
        jsonify(
            answer=result.answer,
            sources=[asdict(src) for src in result.sources],
        ),
        200,
    )


@app.post("/api/ai/agent")
def ai_agent():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    user_text = payload.get("text")
    if not isinstance(user_text, str) or not user_text.strip():
        return jsonify(error="Введіть запит для AI-агента"), 400

    cleaned = user_text.strip()
    if len(cleaned) > 1000:
        return jsonify(error="Запит не може перевищувати 1000 символів"), 400

    try:
        result = agent_service.run(
            user_text=cleaned,
            tools=_build_agent_tools(),
        )
    except AiUnavailableError as exc:
        app.logger.error("AI-3 unavailable (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 503
    except AiTimeoutError as exc:
        app.logger.error("AI-3 timeout (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 504
    except AiInvalidResponseError as exc:
        app.logger.error("AI-3 invalid_response (%s): %s", type(exc).__name__, exc)
        return jsonify(error=str(exc)), 502

    return jsonify(answer=result.answer, actions=result.actions), 200


@app.get("/api/workouts")
def get_workouts():
    with closing(get_database_connection()) as connection:
        rows = connection.execute(
            """
            SELECT id, date, activity_type, duration_minutes, notes
            FROM workouts
            ORDER BY date DESC, id DESC
            """
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@app.post("/api/workouts")
def create_workout():
    payload = request.get_json(silent=True)
    workout, error = validate_workout_payload(payload)
    if error:
        return jsonify(error=error), 400

    with closing(get_database_connection()) as connection, connection:
        cursor = connection.execute(
            """
            INSERT INTO workouts (date, activity_type, duration_minutes, notes)
            VALUES (?, ?, ?, ?)
            """,
            (
                workout["date"],
                workout["activity_type"],
                workout["duration_minutes"],
                workout["notes"],
            ),
        )
        workout_id = cursor.lastrowid
        row = fetch_workout_by_id(connection, workout_id)
    created = dict(row)
    _sync_workout_to_rag(created)
    return jsonify(created), 201


@app.put("/api/workouts/<int:workout_id>")
def update_workout(workout_id):
    payload = request.get_json(silent=True)
    workout, error = validate_workout_payload(payload)
    if error:
        return jsonify(error=error), 400

    with closing(get_database_connection()) as connection, connection:
        existing = connection.execute(
            "SELECT id FROM workouts WHERE id = ?", (workout_id,)
        ).fetchone()
        if existing is None:
            return jsonify(error="Workout not found"), 404

        connection.execute(
            """
            UPDATE workouts
            SET date = ?, activity_type = ?, duration_minutes = ?, notes = ?
            WHERE id = ?
            """,
            (
                workout["date"],
                workout["activity_type"],
                workout["duration_minutes"],
                workout["notes"],
                workout_id,
            ),
        )
        row = fetch_workout_by_id(connection, workout_id)
    updated = dict(row)
    _sync_workout_to_rag(updated)
    return jsonify(updated), 200


@app.delete("/api/workouts/<int:workout_id>")
def delete_workout(workout_id):
    with closing(get_database_connection()) as connection, connection:
        existing = connection.execute(
            "SELECT id FROM workouts WHERE id = ?", (workout_id,)
        ).fetchone()
        if existing is None:
            return jsonify(error="Workout not found"), 404
        connection.execute("DELETE FROM workouts WHERE id = ?", (workout_id,))
    _delete_workout_from_rag(workout_id)
    return jsonify(message="Workout deleted"), 200


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "False").lower() in ("1", "true", "yes", "on"))
