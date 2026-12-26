from dataclasses import dataclass
import json
import logging
import time
import math
import os
from pathlib import Path
import urllib.error
import urllib.request

try:
    from ai_resilience import OllamaCallError, post_ollama_json
    from ai_service import (
        AiInvalidResponseError,
        AiTimeoutError,
        AiUnavailableError,
        DEFAULT_ENDPOINT,
        DEFAULT_MODEL,
        DEFAULT_TIMEOUT_SECONDS,
        OllamaChatClient,
    )
except ImportError:
    from src.ai_resilience import OllamaCallError, post_ollama_json
    from src.ai_service import (
        AiInvalidResponseError,
        AiTimeoutError,
        AiUnavailableError,
        DEFAULT_ENDPOINT,
        DEFAULT_MODEL,
        DEFAULT_TIMEOUT_SECONDS,
        OllamaChatClient,
    )

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_RAG_PROMPT_PATH = BASE_DIR / "prompts" / "ai2-rag-system.txt"
DEFAULT_EMBEDDING_MODEL = "embeddinggemma"
DEFAULT_EMBEDDING_DIM = 768
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 60
DEFAULT_TOP_K = 5
DB_CONNECT_TIMEOUT_SECONDS = 5


@dataclass
class RagSource:
    record_id: int
    content: str
    score: float


@dataclass
class RagAnswer:
    answer: str
    sources: list[RagSource]


def format_workout_content(workout: dict) -> str:
    notes = (workout.get("notes") or "").strip()
    parts = [
        f"Дата: {workout['date']}",
        f"Вид тренування: {workout['activity_type']}",
        f"Тривалість: {workout['duration_minutes']} хв",
    ]
    if notes:
        parts.append(f"Нотатки: {notes}")
    return "; ".join(parts)


def format_pgvector(vector: list[float]) -> str:
    return "[" + ",".join(f"{float(value):.8f}" for value in vector) + "]"


try:
    from ai_resilience import wrap_untrusted_xml
except ImportError:
    from src.ai_resilience import wrap_untrusted_xml

logger = logging.getLogger("fitlog.ai")


class OllamaEmbedClient:
    def __init__(
        self,
        endpoint: str,
        model: str,
        expected_dim: int = DEFAULT_EMBEDDING_DIM,
        timeout_seconds: int = DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
    ):
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.expected_dim = expected_dim
        self.timeout_seconds = timeout_seconds

    def embed(self, text: str) -> list[float]:
        payload = {
            "model": self.model,
            "input": text,
        }
        started = time.monotonic()
        try:
            body = post_ollama_json(
                f"{self.endpoint}/api/embed",
                payload,
                attempt_timeout=self.timeout_seconds,
                feature="ai-embed",
            )
        except OllamaCallError as exc:
            logger.info(
                "ai_call feature=ai-embed elapsed_ms=%d input_tokens=n/a output_tokens=n/a status=error",
                int((time.monotonic() - started) * 1000),
            )
            if exc.kind == "timeout":
                raise AiTimeoutError("Модель ембедингів не встигла відповісти.") from exc
            if exc.kind == "invalid_json":
                raise AiInvalidResponseError(
                    "Отримано некоректну відповідь від Ollama під час генерації ембедингу."
                ) from exc
            if exc.kind == "not_found":
                raise AiUnavailableError(
                    f"Модель ембедингів '{self.model}' не знайдена в Ollama."
                ) from exc
            raise AiUnavailableError(
                "АІ-функція тимчасово недоступна, решта застосунку працює."
            ) from exc

        in_tok = body.get("prompt_eval_count")
        in_val = in_tok if isinstance(in_tok, int) and not isinstance(in_tok, bool) else "n/a"
        logger.info(
            "ai_call feature=ai-embed elapsed_ms=%d input_tokens=%s output_tokens=n/a status=ok",
            int((time.monotonic() - started) * 1000),
            in_val,
        )
        embeddings = body.get("embeddings")
        if not isinstance(embeddings, list) or not embeddings:
            raise AiInvalidResponseError("Модель ембедингів не повернула вектор.")

        raw_vec = embeddings[0]
        if not isinstance(raw_vec, list) or len(raw_vec) != self.expected_dim:
            actual_len = len(raw_vec) if isinstance(raw_vec, list) else "невідомо"
            raise AiInvalidResponseError(
                f"Очікувався вектор довжиною {self.expected_dim}, отримано {actual_len}."
            )

        vector: list[float] = []
        for value in raw_vec:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise AiInvalidResponseError("Вектор ембедингу містить нечислове значення.")
            number = float(value)
            if not math.isfinite(number):
                raise AiInvalidResponseError("Вектор ембедингу містить некоректне число.")
            vector.append(number)
        return vector


class PgVectorStore:
    def __init__(self, database_url: str, connect_timeout: int = DB_CONNECT_TIMEOUT_SECONDS):
        self.database_url = database_url.strip()
        self.connect_timeout = connect_timeout

    def _import_psycopg(self):
        try:
            import psycopg
        except ImportError as exc:
            raise AiUnavailableError("Бібліотека psycopg не встановлена.") from exc
        return psycopg

    def _connect(self):
        if not self.database_url:
            raise AiUnavailableError(
                "Не задано RAG_DATABASE_URL у файлі .env або змінних середовища."
            )
        psycopg = self._import_psycopg()
        try:
            return psycopg.connect(
                self.database_url,
                connect_timeout=self.connect_timeout,
            )
        except psycopg.Error as exc:
            raise AiUnavailableError(
                "База векторів PostgreSQL/pgvector недоступна. Перевірте, що контейнер ragdb запущено."
            ) from exc

    def upsert(self, record_id: int, content: str, embedding: list[float]) -> None:
        psycopg = self._import_psycopg()
        vec_literal = format_pgvector(embedding)
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO record_embeddings (record_id, content, embedding)
                    VALUES (%s, %s, %s::vector)
                    ON CONFLICT (record_id)
                    DO UPDATE SET content = EXCLUDED.content, embedding = EXCLUDED.embedding
                    """,
                    (record_id, content, vec_literal),
                )
        except psycopg.Error as exc:
            raise AiUnavailableError(f"Помилка збереження вектора в ragdb: {exc}") from exc

    def delete(self, record_id: int) -> None:
        psycopg = self._import_psycopg()
        try:
            with self._connect() as conn:
                conn.execute(
                    "DELETE FROM record_embeddings WHERE record_id = %s",
                    (record_id,),
                )
        except psycopg.Error as exc:
            raise AiUnavailableError(f"Помилка видалення вектора з ragdb: {exc}") from exc

    def delete_not_in(self, valid_ids: list[int]) -> int:
        psycopg = self._import_psycopg()
        try:
            with self._connect() as conn:
                if not valid_ids:
                    cur = conn.execute("DELETE FROM record_embeddings")
                else:
                    cur = conn.execute(
                        "DELETE FROM record_embeddings WHERE NOT (record_id = ANY(%s::int[]))",
                        (valid_ids,),
                    )
                return cur.rowcount
        except psycopg.Error as exc:
            raise AiUnavailableError(f"Помилка очищення застарілих векторів у ragdb: {exc}") from exc

    def search(self, query_embedding: list[float], limit: int = DEFAULT_TOP_K) -> list[RagSource]:
        psycopg = self._import_psycopg()
        vec_literal = format_pgvector(query_embedding)
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT record_id, content, 1 - (embedding <=> %s::vector) AS score
                    FROM record_embeddings
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (vec_literal, vec_literal, limit),
                ).fetchall()
        except psycopg.Error as exc:
            raise AiUnavailableError(f"Помилка векторного пошуку в ragdb: {exc}") from exc

        return [
            RagSource(
                record_id=int(row[0]),
                content=str(row[1]),
                score=round(float(row[2]), 4),
            )
            for row in rows
        ]

    def count(self) -> int:
        psycopg = self._import_psycopg()
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) FROM record_embeddings").fetchone()
                return int(row[0]) if row else 0
        except psycopg.Error as exc:
            raise AiUnavailableError(f"Помилка перевірки ragdb: {exc}") from exc


class RagService:
    def __init__(
        self,
        embed_client: OllamaEmbedClient | None = None,
        chat_client: OllamaChatClient | None = None,
        vector_store: PgVectorStore | None = None,
        prompt_path: Path = DEFAULT_RAG_PROMPT_PATH,
    ):
        endpoint = os.getenv("OLLAMA_ENDPOINT", DEFAULT_ENDPOINT)
        if embed_client is None:
            embed_model = os.getenv("OLLAMA_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
            embed_timeout = int(
                os.getenv("OLLAMA_EMBEDDING_TIMEOUT", str(DEFAULT_EMBEDDING_TIMEOUT_SECONDS))
            )
            embed_client = OllamaEmbedClient(
                endpoint=endpoint,
                model=embed_model,
                expected_dim=DEFAULT_EMBEDDING_DIM,
                timeout_seconds=embed_timeout,
            )
        if chat_client is None:
            chat_model = os.getenv("OLLAMA_CHAT_MODEL") or os.getenv("OLLAMA_MODEL", DEFAULT_MODEL)
            chat_timeout = int(os.getenv("OLLAMA_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)))
            chat_client = OllamaChatClient(
                endpoint=endpoint,
                model=chat_model,
                timeout_seconds=chat_timeout,
            )
        if vector_store is None:
            database_url = os.getenv("RAG_DATABASE_URL", "")
            vector_store = PgVectorStore(database_url=database_url)

        self._embedder = embed_client
        self._chat = chat_client
        self._store = vector_store
        self._prompt_path = prompt_path

    def _load_prompt(self) -> str:
        return self._prompt_path.read_text(encoding="utf-8").strip()

    def index_workout(self, workout: dict) -> None:
        content = format_workout_content(workout)
        embedding = self._embedder.embed(content)
        self._store.upsert(int(workout["id"]), content, embedding)

    def delete_workout(self, workout_id: int) -> None:
        self._store.delete(int(workout_id))

    def reindex_all(self, workouts: list[dict]) -> dict:
        valid_ids: list[int] = []
        for workout in workouts:
            self.index_workout(workout)
            valid_ids.append(int(workout["id"]))
        deleted_stale = self._store.delete_not_in(valid_ids)
        return {
            "indexed": len(valid_ids),
            "deleted_stale": deleted_stale,
        }

    def status(self) -> dict:
        try:
            count = self._store.count()
            return {"available": True, "indexed_records": count}
        except AiUnavailableError as exc:
            return {"available": False, "indexed_records": 0, "error": str(exc)}

    def answer_question(self, question: str, top_k: int = DEFAULT_TOP_K) -> RagAnswer:
        query_embedding = self._embedder.embed(question)
        sources = self._store.search(query_embedding, limit=top_k)
        if not sources:
            return RagAnswer(
                answer=(
                    "У журналі тренувань ще немає проіндексованих записів для відповіді на це запитання. "
                    "Додайте тренування або запустіть переіндексацію."
                ),
                sources=[],
            )

        context_lines = [
            f"[Запис #{src.record_id}, схожість={src.score:.3f}] {src.content}"
            for src in sources
        ]
        user_prompt = (
            "Контекст із журналу тренувань:\n"
            + wrap_untrusted_xml("context", "\n".join(context_lines))
            + "\n\nЗапитання користувача:\n"
            + wrap_untrusted_xml("question", question)
        )
        chat_kwargs = {
            "instructions": self._load_prompt(),
            "user_text": user_prompt,
            "temperature": 0.1,
        }
        if isinstance(self._chat, OllamaChatClient):
            chat_kwargs["feature"] = "ai-2"
        answer = self._chat.chat(**chat_kwargs)
        return RagAnswer(answer=answer.strip(), sources=sources)
