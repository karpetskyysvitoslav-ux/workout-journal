import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from src import app as app_module
from src.ai_service import (
    AiInvalidResponseError,
    AiTimeoutError,
    AiUnavailableError,
)
from src.rag_service import RagAnswer, RagSource


class FakeRagService:
    def __init__(self):
        self.indexed: list[dict] = []
        self.deleted: list[int] = []
        self.reindexed: list[dict] = []
        self.next_answer: RagAnswer | None = None
        self.error: Exception | None = None
        self.status_payload = {"available": True, "indexed_records": 0}

    def index_workout(self, workout: dict) -> None:
        if self.error:
            raise self.error
        self.indexed.append(workout)

    def delete_workout(self, workout_id: int) -> None:
        if self.error:
            raise self.error
        self.deleted.append(workout_id)

    def reindex_all(self, workouts: list[dict]) -> dict:
        if self.error:
            raise self.error
        self.reindexed = list(workouts)
        return {"indexed": len(workouts), "deleted_stale": 0}

    def status(self) -> dict:
        return dict(self.status_payload)

    def answer_question(self, question: str, top_k: int = 5) -> RagAnswer:
        if self.error:
            raise self.error
        if self.next_answer is not None:
            return self.next_answer
        return RagAnswer(
            answer=f"Відповідь на: {question} (top_k={top_k})",
            sources=[
                RagSource(
                    record_id=1,
                    content="Дата: 2026-12-22; Вид тренування: Біг; Тривалість: 30 хв",
                    score=0.8765,
                )
            ],
        )


class WorkoutApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        app_module.DATABASE_PATH = Path(self.temp_directory.name) / "workouts.db"
        app_module.initialize_database()
        self.original_rag_service = app_module.rag_service
        self.fake_rag = FakeRagService()
        app_module.rag_service = self.fake_rag
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def tearDown(self):
        app_module.rag_service = self.original_rag_service
        self.temp_directory.cleanup()

    def valid_payload(self, duration=30):
        return {
            "date": "2026-12-22",
            "activity_type": "Running",
            "duration_minutes": duration,
            "notes": "Easy run",
        }

    def test_create_persists_valid_workout_and_returns_it_in_list(self):
        response = self.client.post("/api/workouts", json=self.valid_payload())
        self.assertEqual(response.status_code, 201)
        created = response.get_json()

        list_response = self.client.get("/api/workouts")
        self.assertEqual(list_response.status_code, 200)
        self.assertIn(created, list_response.get_json())

        with closing(sqlite3.connect(app_module.DATABASE_PATH)) as connection:
            row = connection.execute(
                "SELECT date, activity_type, duration_minutes, notes FROM workouts WHERE id = ?",
                (created["id"],),
            ).fetchone()
        self.assertEqual(row, ("2026-12-22", "Running", 30, "Easy run"))

    def test_create_rejects_invalid_duration_values(self):
        invalid_values = [None, "", 0, -1, 301, 1.5, "30", True]
        for value in invalid_values:
            with self.subTest(value=value):
                response = self.client.post(
                    "/api/workouts",
                    json=self.valid_payload(duration=value),
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(
                    "1 to 300",
                    response.get_json()["error"],
                )

    def test_update_rejects_duration_above_maximum(self):
        create_response = self.client.post("/api/workouts", json=self.valid_payload())
        workout_id = create_response.get_json()["id"]

        response = self.client.put(
            f"/api/workouts/{workout_id}",
            json=self.valid_payload(duration=301),
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("1 to 300", response.get_json()["error"])

    def test_update_accepts_duration_at_boundaries(self):
        create_response = self.client.post("/api/workouts", json=self.valid_payload())
        workout_id = create_response.get_json()["id"]

        for duration in (1, 300):
            with self.subTest(duration=duration):
                response = self.client.put(
                    f"/api/workouts/{workout_id}",
                    json=self.valid_payload(duration=duration),
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json()["duration_minutes"], duration)

    def test_create_workout_duration_1_returns_201(self):
        payload = {
            "date": "2026-12-22",
            "activity_type": "Біг",
            "duration_minutes": 1,
            "notes": "Мінімальна тривалість",
        }
        response = self.client.post("/api/workouts", json=payload)
        self.assertEqual(response.status_code, 201)

    def test_create_workout_duration_300_returns_201(self):
        payload = {
            "date": "2026-12-22",
            "activity_type": "Велосипед",
            "duration_minutes": 300,
            "notes": "Максимальна тривалість",
        }
        response = self.client.post("/api/workouts", json=payload)
        self.assertEqual(response.status_code, 201)

    def test_create_workout_duration_0_returns_400(self):
        payload = {
            "date": "2026-12-22",
            "activity_type": "Біг",
            "duration_minutes": 0,
            "notes": "",
        }
        response = self.client.post("/api/workouts", json=payload)
        self.assertEqual(response.status_code, 400)

    def test_create_workout_duration_301_returns_400(self):
        payload = {
            "date": "2026-12-22",
            "activity_type": "Біг",
            "duration_minutes": 301,
            "notes": "",
        }
        response = self.client.post("/api/workouts", json=payload)
        self.assertEqual(response.status_code, 400)

    def test_get_workouts_orders_newest_first(self):
        self.client.post("/api/workouts", json={"date": "2026-12-20", "activity_type": "Старіше", "duration_minutes": 30, "notes": ""})
        self.client.post("/api/workouts", json={"date": "2026-12-22", "activity_type": "Новіше", "duration_minutes": 45, "notes": ""})
        self.client.post("/api/workouts", json={"date": "2026-12-21", "activity_type": "Середнє", "duration_minutes": 40, "notes": ""})
        response = self.client.get("/api/workouts")
        items = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual([w["date"] for w in items[:3]], ["2026-12-22", "2026-12-21", "2026-12-20"])

    def test_create_update_delete_triggers_rag_sync(self):
        create_res = self.client.post("/api/workouts", json=self.valid_payload(duration=40))
        self.assertEqual(create_res.status_code, 201)
        workout_id = create_res.get_json()["id"]
        self.assertEqual(len(self.fake_rag.indexed), 1)
        self.assertEqual(self.fake_rag.indexed[0]["duration_minutes"], 40)

        update_res = self.client.put(
            f"/api/workouts/{workout_id}",
            json=self.valid_payload(duration=55),
        )
        self.assertEqual(update_res.status_code, 200)
        self.assertEqual(len(self.fake_rag.indexed), 2)
        self.assertEqual(self.fake_rag.indexed[1]["duration_minutes"], 55)

        delete_res = self.client.delete(f"/api/workouts/{workout_id}")
        self.assertEqual(delete_res.status_code, 200)
        self.assertEqual(self.fake_rag.deleted, [workout_id])

    def test_create_succeeds_when_rag_unavailable(self):
        self.fake_rag.error = AiUnavailableError("ragdb offline")
        response = self.client.post("/api/workouts", json=self.valid_payload())
        self.assertEqual(response.status_code, 201)

    def test_ask_validates_payload(self):
        cases = [
            {},
            {"question": "   "},
            {"question": 123},
            {"question": "a" * 1001},
            {"question": "Коли був біг?", "top_k": 0},
            {"question": "Коли був біг?", "top_k": 11},
            {"question": "Коли був біг?", "top_k": True},
        ]
        for body in cases:
            with self.subTest(body=body):
                res = self.client.post("/api/ai/ask", json=body)
                self.assertEqual(res.status_code, 400)

    def test_ask_returns_answer_and_sources(self):
        res = self.client.post(
            "/api/ai/ask",
            json={"question": "Скільки я бігав?", "top_k": 3},
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("top_k=3", data["answer"])
        self.assertEqual(len(data["sources"]), 1)
        self.assertEqual(data["sources"][0]["record_id"], 1)

    def test_ask_maps_ai_errors_to_http_status(self):
        cases = [
            (AiUnavailableError("down"), 503),
            (AiTimeoutError("slow"), 504),
            (AiInvalidResponseError("bad"), 502),
        ]
        for exc, expected_code in cases:
            with self.subTest(expected_code=expected_code):
                self.fake_rag.error = exc
                res = self.client.post("/api/ai/ask", json={"question": "Тест"})
                self.assertEqual(res.status_code, expected_code)

    def test_reindex_indexes_all_sqlite_workouts(self):
        self.client.post("/api/workouts", json={"date": "2026-12-20", "activity_type": "Біг", "duration_minutes": 30, "notes": ""})
        self.client.post("/api/workouts", json={"date": "2026-12-21", "activity_type": "Плавання", "duration_minutes": 45, "notes": "Басейн"})
        res = self.client.post("/api/ai/reindex")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), {"indexed": 2, "deleted_stale": 0})
        self.assertEqual(len(self.fake_rag.reindexed), 2)

    def test_rag_status_reports_counts(self):
        self.client.post("/api/workouts", json=self.valid_payload())
        self.fake_rag.status_payload = {"available": True, "indexed_records": 1}
        res = self.client.get("/api/ai/rag-status")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.get_json(),
            {"available": True, "indexed_records": 1, "workouts_count": 1},
        )


if __name__ == "__main__":
    unittest.main()
