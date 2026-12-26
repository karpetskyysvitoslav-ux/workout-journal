from collections import deque
from dataclasses import dataclass
import http.client
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request

logger = logging.getLogger("fitlog.ai")

DEFAULT_ATTEMPT_TIMEOUT_SECONDS = 90.0
DEFAULT_TOTAL_TIMEOUT_SECONDS = 240.0
DEFAULT_SAMPLING_DURATION_SECONDS = 180.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BACKOFF_SECONDS = 1.0
DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_BREAK_DURATION_SECONDS = 30.0

RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


class OllamaCallError(Exception):
    def __init__(self, kind: str, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind  # "not_found" | "unavailable" | "timeout" | "invalid_json" | "circuit_open"
        self.status_code = status_code


@dataclass(frozen=True)
class ResilienceConfig:
    attempt_timeout_seconds: float = DEFAULT_ATTEMPT_TIMEOUT_SECONDS
    total_timeout_seconds: float = DEFAULT_TOTAL_TIMEOUT_SECONDS
    sampling_duration_seconds: float = DEFAULT_SAMPLING_DURATION_SECONDS
    max_retries: int = DEFAULT_MAX_RETRIES
    retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS
    failure_threshold: int = DEFAULT_FAILURE_THRESHOLD
    break_duration_seconds: float = DEFAULT_BREAK_DURATION_SECONDS

    def __post_init__(self) -> None:
        if self.sampling_duration_seconds < 2 * self.attempt_timeout_seconds:
            raise ValueError(
                "sampling_duration_seconds must be at least 2x attempt_timeout_seconds"
            )


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        sampling_duration_seconds: float = DEFAULT_SAMPLING_DURATION_SECONDS,
        break_duration_seconds: float = DEFAULT_BREAK_DURATION_SECONDS,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.sampling_duration_seconds = sampling_duration_seconds
        self.break_duration_seconds = break_duration_seconds
        self._lock = threading.Lock()
        self._failures: deque[float] = deque()
        self._open_until: float = 0.0
        self._half_open_in_flight = False

    def allow_request(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            if self._open_until > 0.0:
                if current < self._open_until:
                    return False
                # Cooldown ended: allow exactly one probe request.
                if self._half_open_in_flight:
                    return False
                self._half_open_in_flight = True
                return True
            return True

    def record_success(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until = 0.0
            self._half_open_in_flight = False

    def record_failure(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            if self._half_open_in_flight:
                self._half_open_in_flight = False
                self._open_until = current + self.break_duration_seconds
                return True

            cutoff = current - self.sampling_duration_seconds
            while self._failures and self._failures[0] < cutoff:
                self._failures.popleft()

            self._failures.append(current)
            if len(self._failures) >= self.failure_threshold:
                self._failures.clear()
                self._open_until = current + self.break_duration_seconds
                return True
            return False

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until = 0.0
            self._half_open_in_flight = False


def load_default_config() -> ResilienceConfig:
    attempt = float(os.getenv("OLLAMA_ATTEMPT_TIMEOUT", str(DEFAULT_ATTEMPT_TIMEOUT_SECONDS)))
    total = float(os.getenv("OLLAMA_TOTAL_TIMEOUT", str(DEFAULT_TOTAL_TIMEOUT_SECONDS)))
    sampling = float(
        os.getenv(
            "OLLAMA_BREAKER_WINDOW",
            str(max(DEFAULT_SAMPLING_DURATION_SECONDS, 2 * attempt)),
        )
    )
    max_retries = int(os.getenv("OLLAMA_MAX_RETRIES", str(DEFAULT_MAX_RETRIES)))
    return ResilienceConfig(
        attempt_timeout_seconds=attempt,
        total_timeout_seconds=max(total, attempt),
        sampling_duration_seconds=sampling,
        max_retries=max(0, max_retries),
    )


DEFAULT_RESILIENCE_CONFIG = load_default_config()
OLLAMA_CIRCUIT_BREAKER = CircuitBreaker(
    failure_threshold=DEFAULT_RESILIENCE_CONFIG.failure_threshold,
    sampling_duration_seconds=DEFAULT_RESILIENCE_CONFIG.sampling_duration_seconds,
    break_duration_seconds=DEFAULT_RESILIENCE_CONFIG.break_duration_seconds,
)


def post_ollama_json(
    url: str,
    payload: dict,
    *,
    attempt_timeout: float | None = None,
    total_timeout: float | None = None,
    max_retries: int | None = None,
    backoff_base: float | None = None,
    breaker: CircuitBreaker | None = None,
    feature: str = "ai",
) -> dict:
    active_breaker = OLLAMA_CIRCUIT_BREAKER if breaker is None else breaker
    per_attempt = (
        DEFAULT_RESILIENCE_CONFIG.attempt_timeout_seconds
        if attempt_timeout is None
        else float(attempt_timeout)
    )
    overall_limit = (
        max(DEFAULT_RESILIENCE_CONFIG.total_timeout_seconds, per_attempt)
        if total_timeout is None
        else float(total_timeout)
    )
    retries = (
        DEFAULT_RESILIENCE_CONFIG.max_retries if max_retries is None else max(0, max_retries)
    )
    base_delay = (
        DEFAULT_RESILIENCE_CONFIG.retry_backoff_seconds
        if backoff_base is None
        else float(backoff_base)
    )

    if not active_breaker.allow_request():
        logger.warning("ollama_circuit_short_circuit feature=%s", feature)
        raise OllamaCallError(
            "circuit_open",
            "АІ-функція тимчасово недоступна, решта застосунку працює.",
        )

    encoded = json.dumps(payload).encode("utf-8")
    started = time.monotonic()
    deadline = started + overall_limit
    total_attempts = 1 + retries
    last_error: OllamaCallError | None = None

    for attempt in range(1, total_attempts + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            last_error = OllamaCallError("timeout", "Total request timeout exceeded.")
            break

        timeout_now = min(per_attempt, remaining)
        req = urllib.request.Request(
            url,
            data=encoded,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        retryable = False

        try:
            with urllib.request.urlopen(req, timeout=timeout_now) as resp:
                raw = resp.read().decode("utf-8")
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise OllamaCallError("invalid_json", "Ollama response is not a JSON object.")
            active_breaker.record_success()
            return body
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            if exc.code == 404 or "not found" in detail.lower():
                active_breaker.record_success()
                logger.error(
                    "ollama_call_failed feature=%s kind=not_found status=%s attempts=%d elapsed_ms=%d",
                    feature,
                    exc.code,
                    attempt,
                    int((time.monotonic() - started) * 1000),
                )
                raise OllamaCallError(
                    "not_found",
                    "Requested model was not found in Ollama.",
                    status_code=exc.code,
                ) from exc

            if exc.code in RETRYABLE_HTTP_CODES:
                last_error = OllamaCallError(
                    "unavailable",
                    f"Ollama returned HTTP {exc.code}.",
                    status_code=exc.code,
                )
                retryable = True
            else:
                active_breaker.record_success()
                logger.error(
                    "ollama_call_failed feature=%s kind=http_error status=%s attempts=%d elapsed_ms=%d",
                    feature,
                    exc.code,
                    attempt,
                    int((time.monotonic() - started) * 1000),
                )
                raise OllamaCallError(
                    "unavailable",
                    f"Ollama returned HTTP {exc.code}.",
                    status_code=exc.code,
                ) from exc
        except TimeoutError as exc:
            last_error = OllamaCallError("timeout", "Ollama request timed out.")
            retryable = True
            last_exc: Exception | None = exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                last_error = OllamaCallError("timeout", "Ollama request timed out.")
            else:
                last_error = OllamaCallError("unavailable", "Ollama connection failed.")
            retryable = True
            last_exc = exc
        except (OSError, http.client.HTTPException) as exc:
            last_error = OllamaCallError("unavailable", "Ollama connection failed.")
            retryable = True
            last_exc = exc
        except json.JSONDecodeError as exc:
            active_breaker.record_success()
            logger.error(
                "ollama_call_failed feature=%s kind=invalid_json attempts=%d elapsed_ms=%d",
                feature,
                attempt,
                int((time.monotonic() - started) * 1000),
            )
            raise OllamaCallError("invalid_json", "Invalid JSON from Ollama.") from exc

        if not retryable or attempt >= total_attempts:
            break

        delay = base_delay * (2 ** (attempt - 1))
        remaining_after = deadline - time.monotonic()
        if remaining_after <= 0:
            last_error = OllamaCallError("timeout", "Total request timeout exceeded.")
            break
        sleep_s = min(delay, remaining_after)
        logger.warning(
            "ollama_retry feature=%s attempt=%d/%d kind=%s status=%s delay_s=%.1f",
            feature,
            attempt,
            total_attempts,
            last_error.kind,
            last_error.status_code,
            sleep_s,
        )
        time.sleep(sleep_s)

    if last_error is None:
        last_error = OllamaCallError("unavailable", "Ollama request failed.")

    opened = active_breaker.record_failure()
    if opened:
        logger.warning(
            "ollama_circuit_open feature=%s threshold=%d window_s=%.0f cooldown_s=%.0f",
            feature,
            active_breaker.failure_threshold,
            active_breaker.sampling_duration_seconds,
            active_breaker.break_duration_seconds,
        )

    logger.error(
        "ollama_call_failed feature=%s kind=%s status=%s attempts=%d elapsed_ms=%d",
        feature,
        last_error.kind,
        last_error.status_code,
        attempt,
        int((time.monotonic() - started) * 1000),
    )
    raise last_error


class FixedWindowRateLimiter:
    def __init__(self, limit: int = 10, window_seconds: float = 60.0) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._window_start = 0.0
        self._count = 0

    def allow(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            if current - self._window_start >= self.window_seconds:
                self._window_start = current
                self._count = 0
            if self._count >= self.limit:
                return False
            self._count += 1
            return True

    def reset(self) -> None:
        with self._lock:
            self._window_start = 0.0
            self._count = 0


def wrap_untrusted_xml(tag: str, text: str) -> str:
    safe_text = (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f"<{tag}>\n{safe_text}\n</{tag}>"
