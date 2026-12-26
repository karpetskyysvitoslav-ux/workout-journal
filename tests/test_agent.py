from datetime import date
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src import app as workout_app
from src.agent_service import AgentService, MAX_ITERATIONS
from src.agent_tools import AgentTools, TOOL_SCHEMAS
from src.ai_service import AiInvalidResponseError, AiTimeoutError, AiUnavailableError


class AgentToolsTests(unittest.TestCase):
    def _build_tools(self, records=None, saved=None):
        records = [] if records is None else records
        saved = [] if saved is None else saved

        def list_fn(from_date, to_date):
            return [
                r
                for r in records
                if (not from_date or r["date"] >= from_date)
                and (not to_date or r["date"] <= to_date)
            ]

        def create_fn(workout):
            item = {"id": len(saved) + 1, **workout}
            saved.append(item)
            return item

        return AgentTools(
            list_workouts_fn=list_fn,
            create_workout_fn=create_fn,
            validate_workout_fn=workout_app.validate_workout_payload,
            today_fn=lambda: date(2026, 12, 26),
        )

    def test_schemas_contain_only_three_allowed_tools(self):
        names = [item["function"]["name"] for item in TOOL_SCHEMAS]
        self.assertEqual(names, ["get_today", "list_workouts", "create_workout"])

    def test_get_today_returns_precomputed_ranges(self):
        tools = self._build_tools()
        output = tools.get_today()
        self.assertIn("today: 2026-12-26", output)
        self.assertIn("previous_week: from=2026-12-14, to=2026-12-20", output)
        self.assertIn("this_month: from=2026-12-01, to=2026-12-26", output)
        self.assertIn("next_7_days: from=2026-12-27, to=2027-01-02", output)
        self.assertEqual(tools.actions, ["get_today() -> 2026-12-26"])

    def test_list_workouts_validates_dates_and_filters_records(self):
        records = [
            {"id": 1, "date": "2026-12-10", "activity_type": "Біг", "duration_minutes": 30, "notes": ""},
            {"id": 2, "date": "2026-12-20", "activity_type": "Плавання", "duration_minutes": 45, "notes": ""},
        ]
        tools = self._build_tools(records=records)

        self.assertTrue(tools.list_workouts("26-12-2026", "").startswith("Error:"))
        self.assertTrue(tools.list_workouts("2026-12-25", "2026-12-01").startswith("Error:"))

        result = tools.list_workouts("2026-12-15", "2026-12-26")
        self.assertIn("Плавання", result)
        self.assertNotIn("Біг", result)

    def test_create_workout_validation_returns_error_without_saving(self):
        saved = []
        tools = self._build_tools(saved=saved)

        result = tools.create_workout("2026-12-28", "Біг", 999, "")
        self.assertTrue(result.startswith("Error:"))
        self.assertEqual(saved, [])

    def test_create_workout_valid_saves_and_logs_action(self):
        saved = []
        tools = self._build_tools(saved=saved)

        result = tools.create_workout("2026-12-28", "Біг", 45, "План")
        self.assertIn("Created workout with id 1", result)
        self.assertEqual(len(saved), 1)
        self.assertEqual(tools.actions, ["create_workout(2026-12-28, Біг, 45 хв) -> id=1"])

    def test_execute_blocks_forbidden_tool(self):
        tools = self._build_tools()
        result = tools.execute("delete_workout", {"id": 1})
        self.assertTrue(result.startswith("Error: unknown or forbidden tool"))


class AgentServiceTests(unittest.TestCase):
    def _build_tools(self):
        return AgentTools(
            list_workouts_fn=lambda f, t: [],
            create_workout_fn=lambda w: {"id": 1, **w},
            validate_workout_fn=workout_app.validate_workout_payload,
            today_fn=lambda: date(2026, 12, 26),
        )

    def test_run_executes_tool_call_and_returns_final_answer(self):
        responses = [
            {"tool_calls": [{"function": {"name": "get_today", "arguments": {}}}]},
            {"content": "Сьогодні 2026-12-26."},
        ]
        service = AgentService(chat_fn=lambda messages: responses.pop(0))

        result = service.run("Яка сьогодні дата?", self._build_tools(), instructions="Test")
        self.assertEqual(result.answer, "Сьогодні 2026-12-26.")
        self.assertEqual(result.actions, ["get_today() -> 2026-12-26"])

    def test_run_stops_at_max_iterations(self):
        calls = 0

        def endless_tool_call(messages):
            nonlocal calls
            calls += 1
            return {"tool_calls": [{"function": {"name": "get_today", "arguments": {}}}]}

        service = AgentService(chat_fn=endless_tool_call)
        result = service.run("Зациклення", self._build_tools(), instructions="Test")

        self.assertEqual(calls, MAX_ITERATIONS)
        self.assertEqual(len(result.actions), MAX_ITERATIONS)
        self.assertIn(f"ліміту кроків ({MAX_ITERATIONS})", result.answer)


class AgentEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_workouts.db"
        self.db_patch = patch.object(workout_app, "DATABASE_PATH", self.db_path)
        self.rag_patch = patch.object(workout_app, "_sync_workout_to_rag")
        self.db_patch.start()
        self.mock_sync_rag = self.rag_patch.start()
        workout_app.initialize_database()
        self.client = workout_app.app.test_client()

    def tearDown(self):
        self.rag_patch.stop()
        self.db_patch.stop()
        self.tmpdir.cleanup()

    def test_temporary_agent_test_endpoint_removed(self):
        res = self.client.get("/api/ai/agent-test")
        self.assertEqual(res.status_code, 404)

    def test_agent_endpoint_validates_payload(self):
        for body in [None, {}, {"text": "   "}, {"text": "а" * 1001}]:
            with self.subTest(body=body):
                res = self.client.post("/api/ai/agent", json=body)
                self.assertEqual(res.status_code, 400)

    def test_agent_endpoint_creates_and_reads_in_isolated_sqlite(self):
        responses = [
            {
                "tool_calls": [
                    {
                        "function": {
                            "name": "create_workout",
                            "arguments": {
                                "date": "2026-12-27",
                                "type": "Біг",
                                "duration": 40,
                                "notes": "Заплановано",
                            },
                        }
                    }
                ]
            },
            {
                "tool_calls": [
                    {
                        "function": {
                            "name": "list_workouts",
                            "arguments": {"from": "2026-12-27", "to": "2026-12-27"},
                        }
                    }
                ]
            },
            {"content": "Створено тренування id=1."},
        ]
        fake_service = AgentService(chat_fn=lambda messages: responses.pop(0))

        with patch.object(workout_app, "agent_service", fake_service):
            res = self.client.post("/api/ai/agent", json={"text": "Додай біг"})

        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        self.assertEqual(payload["answer"], "Створено тренування id=1.")
        self.assertEqual(len(payload["actions"]), 2)
        self.mock_sync_rag.assert_called_once()

        workouts = self.client.get("/api/workouts").get_json()
        self.assertEqual(len(workouts), 1)
        self.assertEqual(workouts[0]["activity_type"], "Біг")

    def test_agent_endpoint_maps_ai_errors_to_http_codes(self):
        cases = [
            (AiUnavailableError("down"), 503),
            (AiTimeoutError("slow"), 504),
            (AiInvalidResponseError("bad"), 502),
        ]
        for exc, expected_code in cases:
            with self.subTest(expected_code=expected_code):
                with patch.object(workout_app.agent_service, "run", side_effect=exc):
                    res = self.client.post("/api/ai/agent", json={"text": "Тест"})
                self.assertEqual(res.status_code, expected_code)


if __name__ == "__main__":
    unittest.main()
