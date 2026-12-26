from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

try:
    from agent_tools import TOOL_SCHEMAS, AgentTools
    from ai_service import (
        DEFAULT_ENDPOINT,
        DEFAULT_MODEL,
        DEFAULT_TIMEOUT_SECONDS,
        AiInvalidResponseError,
        AiTimeoutError,
        AiUnavailableError,
    )
except ImportError:
    from src.agent_tools import TOOL_SCHEMAS, AgentTools
    from src.ai_service import (
        DEFAULT_ENDPOINT,
        DEFAULT_MODEL,
        DEFAULT_TIMEOUT_SECONDS,
        AiInvalidResponseError,
        AiTimeoutError,
        AiUnavailableError,
    )

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_AGENT_PROMPT_PATH = BASE_DIR / "prompts" / "ai3-system.txt"
MAX_ITERATIONS = 5


@dataclass
class AgentResult:
    answer: str
    actions: list[str]


class AgentService:
    def __init__(
        self,
        endpoint: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        prompt_path: Path = DEFAULT_AGENT_PROMPT_PATH,
        max_iterations: int = MAX_ITERATIONS,
        chat_fn: Callable[[list[dict]], dict] | None = None,
    ) -> None:
        self.endpoint = (endpoint or os.getenv("OLLAMA_ENDPOINT", DEFAULT_ENDPOINT)).rstrip("/")
        self.model = model or os.getenv("OLLAMA_CHAT_MODEL") or os.getenv("OLLAMA_MODEL", DEFAULT_MODEL)
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else int(os.getenv("OLLAMA_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)))
        )
        self._prompt_path = prompt_path
        self.max_iterations = max_iterations
        self._chat_fn = chat_fn or self._call_chat

    def _call_chat(self, messages: list[dict]) -> dict:
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": TOOL_SCHEMAS,
            "stream": False,
            "options": {"temperature": 0.2},
        }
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
            raise AiUnavailableError("AI-агент тимчасово недоступний, спробуйте пізніше.") from exc
        except TimeoutError as exc:
            raise AiTimeoutError("Агент не встиг відповісти. Спробуйте ще раз.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise AiTimeoutError("Агент не встиг відповісти. Спробуйте ще раз.") from exc
            raise AiUnavailableError("AI-агент тимчасово недоступний, спробуйте пізніше.") from exc
        except json.JSONDecodeError as exc:
            raise AiInvalidResponseError("Отримано некоректну відповідь від Ollama.") from exc

        message = body.get("message")
        if not isinstance(message, dict):
            raise AiInvalidResponseError("Модель повернула некоректне повідомлення.")
        return message

    def _load_instructions(self, instructions: str | None) -> str:
        if instructions is not None:
            return instructions
        try:
            return self._prompt_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise AiUnavailableError("Системний промпт AI-агента не знайдено.") from exc

    def run(
        self,
        user_text: str,
        tools: AgentTools,
        instructions: str | None = None,
    ) -> AgentResult:
        system_prompt = self._load_instructions(instructions)
        messages: list[dict] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ]

        for _ in range(self.max_iterations):
            message = self._chat_fn(messages)
            if not isinstance(message, dict):
                raise AiInvalidResponseError("Отримано некоректне повідомлення від Ollama.")

            tool_calls = message.get("tool_calls") or []
            if not isinstance(tool_calls, list):
                raise AiInvalidResponseError("Некоректний формат tool_calls від моделі.")

            if not tool_calls:
                content = message.get("content")
                if not isinstance(content, str) or not content.strip():
                    raise AiInvalidResponseError("Модель повернула порожню відповідь.")
                return AgentResult(answer=content.strip(), actions=list(tools.actions))

            messages.append(
                {
                    "role": "assistant",
                    "content": message.get("content") or "",
                    "tool_calls": tool_calls,
                }
            )
            for call in tool_calls:
                func = call.get("function") if isinstance(call, dict) else None
                if not isinstance(func, dict):
                    tools.actions.append("invalid_tool_call -> Error: malformed request")
                    messages.append({"role": "tool", "content": "Error: malformed tool call format."})
                    continue

                tool_name = str(func.get("name") or "")
                raw_args = func.get("arguments", {})
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        parsed_args = None
                else:
                    parsed_args = raw_args

                result_text = tools.execute(tool_name, parsed_args)
                messages.append(
                    {
                        "role": "tool",
                        "tool_name": tool_name,
                        "content": result_text,
                    }
                )

        return AgentResult(
            answer=(
                f"Агент досяг ліміту кроків ({self.max_iterations}) "
                "і не встиг завершити відповідь. Спробуйте уточнити запит."
            ),
            actions=list(tools.actions),
        )
