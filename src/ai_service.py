from dataclasses import dataclass
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PROMPT_PATH = BASE_DIR / "prompts" / "ai1-system.txt"
DEFAULT_ENDPOINT = "http://localhost:11434"
DEFAULT_MODEL = "qwen3:4b-instruct"
DEFAULT_TIMEOUT_SECONDS = 180

MAX_ACTIVITY_TYPE_LEN = 100
MAX_NOTES_LEN = 500
MIN_DURATION_MINUTES = 1
MAX_DURATION_MINUTES = 300


class AiError(Exception):
    """Базова помилка АІ-сервісу."""


class AiUnavailableError(AiError):
    """Ollama недоступна або модель не знайдена."""


class AiTimeoutError(AiError):
    """Модель не відповіла у відведений час."""


class AiInvalidResponseError(AiError):
    """Модель повернула некоректний JSON або неочікувану структуру."""


@dataclass
class WorkoutSuggestion:
    type: str
    durationMinutes: int
    notes: str


WORKOUT_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {
            "type": "string",
            "description": (
                "Concise main workout type in Ukrainian (e.g., 'Біг', 'Плавання', 'Силове тренування'). "
                "Empty string if not mentioned."
            ),
        },
        "durationMinutes": {
            "type": "integer",
            "description": (
                "Total workout duration as an integer number of minutes from 1 to 300. "
                "Return 0 if duration is not explicitly stated."
            ),
        },
        "notes": {
            "type": "string",
            "description": (
                "Brief extra exercises or details mentioned by the user in Ukrainian. "
                "Empty string if there are no extra details."
            ),
        },
    },
    "required": ["type", "durationMinutes", "notes"],
}


class OllamaChatClient:
    def __init__(self, endpoint: str, model: str, timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS):
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    def chat(
        self,
        instructions: str,
        user_text: str,
        temperature: float = 0.2,
        response_schema: dict | None = None,
    ) -> str:
        payload: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": user_text},
            ],
            "stream": False,
            "options": {"temperature": temperature},
        }
        if response_schema is not None:
            payload["format"] = response_schema

        req = urllib.request.Request(
            f"{self.endpoint}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            if exc.code == 404 or "not found" in detail.lower():
                raise AiUnavailableError(f"Модель '{self.model}' не знайдена в Ollama.") from exc
            raise AiUnavailableError("АІ-функція тимчасово недоступна, спробуйте пізніше.") from exc
        except TimeoutError as exc:
            raise AiTimeoutError("Модель не встигла відповісти. Спробуйте ще раз.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise AiTimeoutError("Модель не встигла відповісти. Спробуйте ще раз.") from exc
            raise AiUnavailableError("АІ-функція тимчасово недоступна, спробуйте пізніше.") from exc
        except json.JSONDecodeError as exc:
            raise AiInvalidResponseError("Отримано некоректну відповідь від Ollama.") from exc

        content = body.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise AiInvalidResponseError("Модель повернула порожню відповідь.")
        return content


def validate_suggestion(data: dict) -> tuple[WorkoutSuggestion, list[str]]:
    if not isinstance(data, dict):
        raise AiInvalidResponseError("Очікувався JSON-об'єкт від моделі.")

    raw_type = data.get("type")
    raw_duration = data.get("durationMinutes")
    raw_notes = data.get("notes", "")

    if (
        not isinstance(raw_type, str)
        or isinstance(raw_duration, bool)
        or not isinstance(raw_duration, int)
        or not isinstance(raw_notes, str)
    ):
        raise AiInvalidResponseError("Поля JSON-відповіді мають неправильні типи.")

    cleaned_type = raw_type.strip()
    cleaned_notes = raw_notes.strip()
    warnings: list[str] = []

    if not cleaned_type:
        warnings.append("Не вдалося визначити вид тренування з опису.")
    elif len(cleaned_type) > MAX_ACTIVITY_TYPE_LEN:
        warnings.append(f"Вид тренування не може перевищувати {MAX_ACTIVITY_TYPE_LEN} символів.")

    if raw_duration < MIN_DURATION_MINUTES or raw_duration > MAX_DURATION_MINUTES:
        warnings.append(
            f"Тривалість має бути цілим числом від {MIN_DURATION_MINUTES} до {MAX_DURATION_MINUTES} хв."
        )

    if len(cleaned_notes) > MAX_NOTES_LEN:
        warnings.append(f"Нотатки не можуть перевищувати {MAX_NOTES_LEN} символів.")

    suggestion = WorkoutSuggestion(
        type=cleaned_type[:MAX_ACTIVITY_TYPE_LEN],
        durationMinutes=raw_duration if 0 <= raw_duration <= MAX_DURATION_MINUTES else 0,
        notes=cleaned_notes[:MAX_NOTES_LEN],
    )
    return suggestion, warnings


class AiService:
    def __init__(
        self,
        chat_client: OllamaChatClient | None = None,
        prompt_path: Path = DEFAULT_PROMPT_PATH,
    ):
        if chat_client is None:
            endpoint = os.getenv("OLLAMA_ENDPOINT", DEFAULT_ENDPOINT)
            model = os.getenv("OLLAMA_CHAT_MODEL") or os.getenv("OLLAMA_MODEL", DEFAULT_MODEL)
            timeout_seconds = int(os.getenv("OLLAMA_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)))
            chat_client = OllamaChatClient(
                endpoint=endpoint,
                model=model,
                timeout_seconds=timeout_seconds,
            )
        self._chat = chat_client
        self._prompt_path = prompt_path

    def _load_prompt(self) -> str:
        return self._prompt_path.read_text(encoding="utf-8").strip()

    def parse_workout(self, description: str) -> tuple[WorkoutSuggestion, list[str]]:
        raw_json = self._chat.chat(
            instructions=self._load_prompt(),
            user_text=description,
            temperature=0.2,
            response_schema=WORKOUT_SCHEMA,
        )
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise AiInvalidResponseError("Модель повернула невалідний JSON.") from exc
        return validate_suggestion(parsed)
