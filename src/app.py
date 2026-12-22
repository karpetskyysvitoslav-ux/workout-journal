import os
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import date
from pathlib import Path

from flask import Flask, jsonify, render_template, request

try:
    from ai_service import (
        AiInvalidResponseError,
        AiService,
        AiTimeoutError,
        AiUnavailableError,
    )
except ImportError:
    from src.ai_service import (
        AiInvalidResponseError,
        AiService,
        AiTimeoutError,
        AiUnavailableError,
    )


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
ai_service = AiService()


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
        return jsonify(error=str(exc)), 503
    except AiTimeoutError as exc:
        return jsonify(error=str(exc)), 504
    except AiInvalidResponseError as exc:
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
    return jsonify(dict(row)), 201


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
    return jsonify(dict(row)), 200


@app.delete("/api/workouts/<int:workout_id>")
def delete_workout(workout_id):
    with closing(get_database_connection()) as connection, connection:
        existing = connection.execute(
            "SELECT id FROM workouts WHERE id = ?", (workout_id,)
        ).fetchone()
        if existing is None:
            return jsonify(error="Workout not found"), 404
        connection.execute("DELETE FROM workouts WHERE id = ?", (workout_id,))
    return jsonify(message="Workout deleted"), 200


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "False").lower() in ("1", "true", "yes", "on"))
