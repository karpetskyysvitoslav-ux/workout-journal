from collections.abc import Callable
from datetime import date, timedelta
import json
import sqlite3

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_today",
            "description": "Returns today's date (YYYY-MM-DD) and ready-to-use from/to ranges for previous_week, last_7_days, this_month, and next_7_days. Returns dates only, NOT workouts.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_workouts",
            "description": (
                "Lists workouts within an optional date range. "
                "Returns id, date, activity_type, duration_minutes, and notes. "
                "REQUIRED before listing, counting, summarizing, or answering whether any workouts exist."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "from": {
                        "type": "string",
                        "description": "Start date in YYYY-MM-DD format (inclusive). Empty for no lower bound.",
                    },
                    "to": {
                        "type": "string",
                        "description": "End date in YYYY-MM-DD format (inclusive). Empty for no upper bound.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_workout",
            "description": (
                "Creates a new planned workout in the journal. "
                "Date must be YYYY-MM-DD, type is required (1-100 chars), "
                "duration must be an integer from 1 to 300 minutes, notes are optional (max 500 chars)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "Planned workout date in YYYY-MM-DD format.",
                    },
                    "type": {
                        "type": "string",
                        "description": "Workout type in Ukrainian (e.g., 'Біг', 'Плавання', 'Силове тренування').",
                    },
                    "duration": {
                        "type": "integer",
                        "description": "Duration in minutes as an integer from 1 to 300.",
                    },
                    "notes": {
                        "type": "string",
                        "description": "Optional exercises or details in Ukrainian (max 500 chars).",
                    },
                },
                "required": ["date", "type", "duration"],
            },
        },
    },
]


def _parse_iso_date(value: object, field_name: str) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, f"'{field_name}' must be a string in YYYY-MM-DD format."
    cleaned = value.strip()
    if not cleaned:
        return None, None
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError:
        return None, f"'{field_name}' must use the YYYY-MM-DD format."
    if parsed.isoformat() != cleaned:
        return None, f"'{field_name}' must use the YYYY-MM-DD format."
    return cleaned, None


class AgentTools:
    def __init__(
        self,
        list_workouts_fn: Callable[[str | None, str | None], list[dict]],
        create_workout_fn: Callable[[dict], dict],
        validate_workout_fn: Callable[[dict], tuple[dict | None, str | None]],
        today_fn: Callable[[], date] = date.today,
    ) -> None:
        self._list_workouts_fn = list_workouts_fn
        self._create_workout_fn = create_workout_fn
        self._validate_workout_fn = validate_workout_fn
        self._today_fn = today_fn
        self.actions: list[str] = []

    def get_today(self) -> str:
        today = self._today_fn()
        today_str = today.isoformat()
        current_week_start = today - timedelta(days=today.weekday())
        prev_week_start = current_week_start - timedelta(days=7)
        prev_week_end = current_week_start - timedelta(days=1)
        last_7_start = today - timedelta(days=7)
        month_start = today.replace(day=1)
        next_7_start = today + timedelta(days=1)
        next_7_end = today + timedelta(days=7)
        self.actions.append(f"get_today() -> {today_str}")
        return (
            f"today: {today_str}\n"
            f"previous_week: from={prev_week_start.isoformat()}, to={prev_week_end.isoformat()}\n"
            f"last_7_days: from={last_7_start.isoformat()}, to={today_str}\n"
            f"this_month: from={month_start.isoformat()}, to={today_str}\n"
            f"next_7_days: from={next_7_start.isoformat()}, to={next_7_end.isoformat()}\n"
            "NOTE: get_today returns dates only, NOT workouts. Call list_workouts to read actual records."
        )

    def list_workouts(self, from_date: object = "", to_date: object = "") -> str:
        norm_from, err_from = _parse_iso_date(from_date, "from")
        if err_from:
            self.actions.append(f"list_workouts(from={from_date}, to={to_date}) -> Error: {err_from}")
            return f"Error: {err_from}"

        norm_to, err_to = _parse_iso_date(to_date, "to")
        if err_to:
            self.actions.append(f"list_workouts(from={from_date}, to={to_date}) -> Error: {err_to}")
            return f"Error: {err_to}"

        if norm_from and norm_to and norm_from > norm_to:
            error = "'from' date must be earlier than or equal to 'to' date."
            self.actions.append(f"list_workouts(from={norm_from}, to={norm_to}) -> Error: {error}")
            return f"Error: {error}"

        try:
            items = self._list_workouts_fn(norm_from, norm_to)
        except sqlite3.Error as exc:
            error = f"failed to read workouts ({exc})."
            self.actions.append(f"list_workouts(from={norm_from or '*'}, to={norm_to or '*'}) -> Error: {error}")
            return f"Error: {error}"

        self.actions.append(
            f"list_workouts(from={norm_from or '*'}, to={norm_to or '*'}) -> {len(items)} records"
        )
        if not items:
            return "No workouts found for this period."
        return json.dumps(items, ensure_ascii=False)

    def create_workout(
        self,
        workout_date: object,
        activity_type: object,
        duration_minutes: object,
        notes: object = "",
    ) -> str:
        payload = {
            "date": workout_date,
            "activity_type": activity_type,
            "duration_minutes": duration_minutes,
            "notes": "" if notes is None else notes,
        }
        cleaned, error = self._validate_workout_fn(payload)
        if error or cleaned is None:
            err_text = error or "Invalid workout data."
            self.actions.append(
                f"create_workout({workout_date}, {activity_type}, {duration_minutes}) -> Error: {err_text}"
            )
            return f"Error: {err_text}"

        try:
            created = self._create_workout_fn(cleaned)
        except (sqlite3.Error, ValueError) as exc:
            err_text = f"failed to save workout ({exc})."
            self.actions.append(
                f"create_workout({cleaned['date']}, {cleaned['activity_type']}, {cleaned['duration_minutes']}) -> Error: {err_text}"
            )
            return f"Error: {err_text}"

        self.actions.append(
            f"create_workout({created['date']}, {created['activity_type']}, {created['duration_minutes']} хв) -> id={created['id']}"
        )
        return (
            f"Created workout with id {created['id']}: "
            f"{created['date']}, {created['activity_type']}, {created['duration_minutes']} min."
        )

    def execute(self, name: str, args: object) -> str:
        if not isinstance(args, dict):
            self.actions.append(f"{name}() -> Error: invalid arguments")
            return "Error: tool arguments must be a JSON object."

        if name == "get_today":
            return self.get_today()
        if name == "list_workouts":
            return self.list_workouts(
                from_date=args.get("from", args.get("from_date", "")),
                to_date=args.get("to", args.get("to_date", "")),
            )
        if name == "create_workout":
            return self.create_workout(
                workout_date=args.get("date"),
                activity_type=args.get("type", args.get("activity_type")),
                duration_minutes=args.get("duration", args.get("duration_minutes")),
                notes=args.get("notes", ""),
            )

        self.actions.append(f"{name}() -> Error: tool not allowed")
        return (
            f"Error: unknown or forbidden tool '{name}'. "
            "Allowed tools: get_today, list_workouts, create_workout."
        )
