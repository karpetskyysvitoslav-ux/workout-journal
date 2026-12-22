import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from src import app as app_module


class WorkoutApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        app_module.DATABASE_PATH = Path(self.temp_directory.name) / "workouts.db"
        app_module.initialize_database()
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def tearDown(self):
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
        # Arrange
        payload = {
            "date": "2026-12-22",
            "activity_type": "Біг",
            "duration_minutes": 1,
            "notes": "Мінімальна тривалість",
        }
        # Act
        response = self.client.post("/api/workouts", json=payload)
        # Assert
        self.assertEqual(response.status_code, 201)

    def test_create_workout_duration_300_returns_201(self):
        # Arrange
        payload = {
            "date": "2026-12-22",
            "activity_type": "Велосипед",
            "duration_minutes": 300,
            "notes": "Максимальна тривалість",
        }
        # Act
        response = self.client.post("/api/workouts", json=payload)
        # Assert
        self.assertEqual(response.status_code, 201)

    def test_create_workout_duration_0_returns_400(self):
        # Arrange
        payload = {
            "date": "2026-12-22",
            "activity_type": "Біг",
            "duration_minutes": 0,
            "notes": "",
        }
        # Act
        response = self.client.post("/api/workouts", json=payload)
        # Assert
        self.assertEqual(response.status_code, 400)

    def test_create_workout_duration_301_returns_400(self):
        # Arrange
        payload = {
            "date": "2026-12-22",
            "activity_type": "Біг",
            "duration_minutes": 301,
            "notes": "",
        }
        # Act
        response = self.client.post("/api/workouts", json=payload)
        # Assert
        self.assertEqual(response.status_code, 400)

    def test_get_workouts_orders_newest_first(self):
        # Arrange
        self.client.post("/api/workouts", json={"date": "2026-12-20", "activity_type": "Старіше", "duration_minutes": 30, "notes": ""})
        self.client.post("/api/workouts", json={"date": "2026-12-22", "activity_type": "Новіше", "duration_minutes": 45, "notes": ""})
        self.client.post("/api/workouts", json={"date": "2026-12-21", "activity_type": "Середнє", "duration_minutes": 40, "notes": ""})
        # Act
        response = self.client.get("/api/workouts")
        items = response.get_json()
        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual([w["date"] for w in items[:3]], ["2026-12-22", "2026-12-21", "2026-12-20"])


if __name__ == "__main__":
    unittest.main()
