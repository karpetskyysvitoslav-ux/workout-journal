const healthStatus = document.querySelector("#health-status");
const aiDescriptionInput = document.querySelector("#ai-description");
const aiFillButton = document.querySelector("#ai-fill-button");
const aiStatus = document.querySelector("#ai-status");
const workoutForm = document.querySelector("#workout-form");
const workoutIdInput = document.querySelector("#workout-id");
const dateInput = document.querySelector("#date");
const activityTypeInput = document.querySelector("#activity-type");
const durationInput = document.querySelector("#duration");
const notesInput = document.querySelector("#notes");
const formTitle = document.querySelector("#form-title");
const formError = document.querySelector("#form-error");
const saveButton = document.querySelector("#save-button");
const cancelButton = document.querySelector("#cancel-button");
const ragDbStatus = document.querySelector("#rag-db-status");
const ragQuestionInput = document.querySelector("#rag-question");
const ragAskButton = document.querySelector("#rag-ask-button");
const ragReindexButton = document.querySelector("#rag-reindex-button");
const ragStatus = document.querySelector("#rag-status");
const ragResult = document.querySelector("#rag-result");
const ragAnswer = document.querySelector("#rag-answer");
const ragSourcesWrap = document.querySelector("#rag-sources-wrap");
const ragSourcesList = document.querySelector("#rag-sources");
const agentInput = document.querySelector("#agent-input");
const agentRunButton = document.querySelector("#agent-run-button");
const agentLoading = document.querySelector("#agent-loading");
const agentStatus = document.querySelector("#agent-status");
const agentResult = document.querySelector("#agent-result");
const agentAnswer = document.querySelector("#agent-answer");
const agentActionsWrap = document.querySelector("#agent-actions-wrap");
const agentActionsList = document.querySelector("#agent-actions");
const workoutsList = document.querySelector("#workouts-list");
const listStatus = document.querySelector("#list-status");

function getTodayDateString() {
  return new Date().toISOString().slice(0, 10);
}

function setAiStatus(message, type = "") {
  aiStatus.textContent = message;
  aiStatus.className = type ? `ai-status is-${type}` : "ai-status";
}

function setStatus(element, message, type = "") {
  element.textContent = message;
  element.className = type ? `ai-status is-${type}` : "ai-status";
}

async function checkHealth() {
  try {
    const response = await fetch("/api/health");

    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }

    const data = await response.json();
    healthStatus.textContent =
      data.status === "ok" ? "Зв'язок з сервером встановлено" : "Сервер повернув невідомий статус";
  } catch (error) {
    healthStatus.textContent = "Не вдалося перевірити зв'язок із сервером";
  }
}

async function checkRagStatus() {
  try {
    const response = await fetch("/api/ai/rag-status");
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }

    if (data && data.available) {
      const indexed = Number(data.indexed_records);
      const total = Number(data.workouts_count);
      if (indexed === total) {
        setStatus(
          ragDbStatus,
          `Індекс RAG: ${indexed} / ${total} записів (ragdb підключено)`,
          "success"
        );
      } else {
        setStatus(
          ragDbStatus,
          `Індекс RAG: ${indexed} / ${total} записів — натисніть «Переіндексувати».`,
          "warning"
        );
      }
    } else {
      const detail = (data && data.error) || `HTTP ${response.status}`;
      setStatus(ragDbStatus, `База векторів недоступна: ${detail}`, "error");
    }
  } catch (error) {
    setStatus(ragDbStatus, "Не вдалося перевірити стан бази векторів RAG.", "error");
  }
}

function resetForm() {
  workoutForm.reset();
  workoutIdInput.value = "";
  aiDescriptionInput.value = "";
  setAiStatus("");
  formTitle.textContent = "Додати тренування";
  saveButton.textContent = "Зберегти";
  cancelButton.hidden = true;
  formError.textContent = "";
  dateInput.value = getTodayDateString();
}

async function readApiError(response) {
  try {
    const data = await response.json();
    return data.error || `Помилка HTTP ${response.status}`;
  } catch (error) {
    return `Помилка HTTP ${response.status}`;
  }
}

function formatAiHttpError(status, payload, fallback) {
  if (status === 503) {
    return "АІ-функція тимчасово недоступна, решта застосунку працює";
  }
  if (status === 429) {
    return "Забагато запитів, спробуйте за хвилину";
  }
  return (payload && payload.error) || fallback;
}

async function handleAiFill() {
  const description = aiDescriptionInput.value.trim();
  if (!description) {
    setAiStatus("Введіть опис тренування.", "error");
    aiDescriptionInput.focus();
    return;
  }

  const originalLabel = aiFillButton.textContent;
  aiFillButton.disabled = true;
  aiFillButton.textContent = "Обробка...";
  aiDescriptionInput.disabled = true;
  formError.textContent = "";
  setAiStatus("AI аналізує опис тренування...", "loading");

  try {
    const response = await fetch("/api/ai/workout-assist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ description }),
    });

    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }

    if (payload && payload.data && (response.ok || response.status === 422)) {
      const suggestion = payload.data;
      if (!dateInput.value) {
        dateInput.value = getTodayDateString();
      }
      if (response.ok) {
        activityTypeInput.value = suggestion.type || "";
        durationInput.value = suggestion.durationMinutes > 0 ? String(suggestion.durationMinutes) : "";
        notesInput.value = suggestion.notes || "";
      } else {
        if (suggestion.type) {
          activityTypeInput.value = suggestion.type;
        }
        if (suggestion.durationMinutes > 0) {
          durationInput.value = String(suggestion.durationMinutes);
        }
        if (suggestion.notes) {
          notesInput.value = suggestion.notes;
        }
      }
    }

    if (response.ok) {
      setAiStatus("Поля заповнено. Перевірте дані та натисніть «Зберегти».", "success");
    } else if (response.status === 422) {
      setAiStatus(
        (payload && payload.error) || "Не всі дані вдалося розпізнати. Перевірте та заповніть поля вручну.",
        "warning"
      );
    } else {
      const message = formatAiHttpError(
      response.status,
      payload,
      `Помилка AI-сервісу (HTTP ${response.status}). Спробуйте пізніше або заповніть форму вручну.`
    );
      setAiStatus(message, "error");
    }
  } catch (error) {
    setAiStatus("Не вдалося зв'язатися із сервером. Заповніть форму вручну.", "error");
  } finally {
    aiFillButton.disabled = false;
    aiFillButton.textContent = originalLabel;
    aiDescriptionInput.disabled = false;
  }
}

async function handleRagAsk() {
  const question = ragQuestionInput.value.trim();
  if (!question) {
    setStatus(ragStatus, "Введіть запитання про тренування.", "error");
    ragQuestionInput.focus();
    return;
  }

  const originalLabel = ragAskButton.textContent;
  ragAskButton.disabled = true;
  ragReindexButton.disabled = true;
  ragQuestionInput.disabled = true;
  ragAskButton.textContent = "Пошук...";
  ragResult.hidden = true;
  ragSourcesList.replaceChildren();
  setStatus(ragStatus, "Пошук релевантних записів і формування відповіді...", "loading");

  try {
    const response = await fetch("/api/ai/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });

    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }

    if (!response.ok) {
      const message = formatAiHttpError(
      response.status,
      payload,
      `Помилка RAG-сервісу (HTTP ${response.status}).`
    );
      setStatus(ragStatus, message, "error");
      return;
    }

    ragAnswer.textContent = (payload && payload.answer) || "";
    const sources = (payload && Array.isArray(payload.sources)) ? payload.sources : [];

    ragSourcesList.replaceChildren();
    if (sources.length > 0) {
      for (const src of sources) {
        const item = document.createElement("li");
        item.className = "rag-source-item";

        const meta = document.createElement("strong");
        const score = Number(src.score).toFixed(3);
        meta.textContent = `#${src.record_id} (схожість ${score}): `;

        const content = document.createElement("span");
        content.textContent = src.content || "";

        item.append(meta, content);
        ragSourcesList.append(item);
      }
      ragSourcesWrap.hidden = false;
    } else {
      ragSourcesWrap.hidden = true;
    }

    ragResult.hidden = false;
    setStatus(
      ragStatus,
      sources.length > 0
        ? `Готово. Знайдено джерел: ${sources.length}.`
        : "У базі векторів ще немає записів.",
      sources.length > 0 ? "success" : "warning"
    );
  } catch (error) {
    setStatus(ragStatus, "Не вдалося зв'язатися із сервером.", "error");
  } finally {
    ragAskButton.disabled = false;
    ragReindexButton.disabled = false;
    ragQuestionInput.disabled = false;
    ragAskButton.textContent = originalLabel;
  }
}

async function handleRagReindex() {
  const originalLabel = ragReindexButton.textContent;
  ragReindexButton.disabled = true;
  ragAskButton.disabled = true;
  ragReindexButton.textContent = "Індексація...";
  setStatus(ragStatus, "Оновлення векторного індексу в ragdb...", "loading");

  try {
    const response = await fetch("/api/ai/reindex", { method: "POST" });
    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }

    if (!response.ok) {
      const message = formatAiHttpError(
      response.status,
      payload,
      `Помилка переіндексації (HTTP ${response.status}).`
    );
      setStatus(ragStatus, message, "error");
      return;
    }

    const indexed = payload ? payload.indexed : 0;
    const deletedStale = payload ? payload.deleted_stale : 0;
    setStatus(
      ragStatus,
      `Переіндексовано записів: ${indexed} (видалено застарілих: ${deletedStale}).`,
      "success"
    );
    await checkRagStatus();
  } catch (error) {
    setStatus(ragStatus, "Не вдалося зв'язатися із сервером.", "error");
  } finally {
    ragReindexButton.disabled = false;
    ragAskButton.disabled = false;
    ragReindexButton.textContent = originalLabel;
  }
}

async function handleAgentRun() {
  const text = agentInput.value.trim();
  if (!text) {
    setStatus(agentStatus, "Введіть запит для AI-агента.", "error");
    agentInput.focus();
    return;
  }

  const originalLabel = agentRunButton.textContent;
  agentRunButton.disabled = true;
  agentInput.disabled = true;
  agentRunButton.textContent = "Виконання...";
  agentLoading.hidden = false;
  agentResult.hidden = true;
  agentActionsWrap.hidden = true;
  agentActionsList.replaceChildren();
  setStatus(agentStatus, "");

  try {
    const response = await fetch("/api/ai/agent", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });

    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }

    if (!response.ok) {
      const message = formatAiHttpError(
      response.status,
      payload,
      `Помилка AI-агента (HTTP ${response.status}).`
    );
      setStatus(agentStatus, message, "error");
      return;
    }

    agentAnswer.textContent = (payload && payload.answer) || "";
    const actions = (payload && Array.isArray(payload.actions)) ? payload.actions : [];

    agentActionsList.replaceChildren();
    if (actions.length > 0) {
      for (const action of actions) {
        const item = document.createElement("li");
        item.className = "rag-source-item";
        item.textContent = String(action);
        agentActionsList.append(item);
      }
    } else {
      const item = document.createElement("li");
      item.className = "rag-source-item";
      item.textContent = "Інструменти не викликалися (нічого не змінено).";
      agentActionsList.append(item);
    }

    agentActionsWrap.hidden = false;
    agentResult.hidden = false;
    setStatus(
      agentStatus,
      actions.length > 0
        ? `Готово. Виконано кроків/дій: ${actions.length}.`
        : "Готово. Дані не змінювалися.",
      "success"
    );

    await loadWorkouts();
    await checkRagStatus();
  } catch (error) {
    setStatus(agentStatus, "Не вдалося зв'язатися із сервером.", "error");
  } finally {
    agentRunButton.disabled = false;
    agentInput.disabled = false;
    agentRunButton.textContent = originalLabel;
    agentLoading.hidden = true;
  }
}

async function loadWorkouts() {
  listStatus.textContent = "Завантаження...";
  workoutsList.replaceChildren();

  try {
    const response = await fetch("/api/workouts");
    if (!response.ok) {
      throw new Error(await readApiError(response));
    }

    const workouts = await response.json();
    if (workouts.length === 0) {
      listStatus.textContent = "Тренувань ще немає";
      return;
    }

    listStatus.textContent = "";
    for (const workout of workouts) {
      const article = document.createElement("article");
      article.className = "workout-card";

      const summary = document.createElement("div");
      summary.className = "workout-summary";

      const details = document.createElement("details");
      const summaryElement = document.createElement("summary");
      summaryElement.textContent = `${workout.date} — ${workout.activity_type}, ${workout.duration_minutes} хв`;

      const notes = document.createElement("p");
      notes.className = "workout-notes";
      notes.textContent = workout.notes || "Нотаток немає";
      details.append(summaryElement, notes);
      summary.append(details);

      const actions = document.createElement("div");
      actions.className = "workout-actions";

      const editButton = document.createElement("button");
      editButton.type = "button";
      editButton.textContent = "Редагувати";
      editButton.addEventListener("click", () => startEditing(workout));

      const deleteButton = document.createElement("button");
      deleteButton.type = "button";
      deleteButton.className = "danger-button";
      deleteButton.textContent = "Видалити";
      deleteButton.addEventListener("click", () => deleteWorkout(workout.id));

      actions.append(editButton, deleteButton);
      article.append(summary, actions);
      workoutsList.append(article);
    }
  } catch (error) {
    listStatus.textContent = error.message;
  }
}

function startEditing(workout) {
  workoutIdInput.value = String(workout.id);
  dateInput.value = workout.date;
  activityTypeInput.value = workout.activity_type;
  durationInput.value = String(workout.duration_minutes);
  notesInput.value = workout.notes || "";
  setAiStatus("");
  formTitle.textContent = "Редагувати тренування";
  saveButton.textContent = "Зберегти зміни";
  cancelButton.hidden = false;
  formError.textContent = "";
  workoutForm.scrollIntoView({ behavior: "smooth" });
}

async function deleteWorkout(workoutId) {
  if (!window.confirm("Видалити це тренування?")) {
    return;
  }

  try {
    const response = await fetch(`/api/workouts/${workoutId}`, { method: "DELETE" });
    if (!response.ok) {
      throw new Error(await readApiError(response));
    }
    if (String(workoutId) === workoutIdInput.value) {
      resetForm();
    }
    await loadWorkouts();
    await checkRagStatus();
  } catch (error) {
    listStatus.textContent = error.message;
  }
}

workoutForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  formError.textContent = "";

  const durationValue = durationInput.value.trim();
  const duration = Number(durationValue);
  if (
    durationValue === "" ||
    !Number.isInteger(duration) ||
    duration < 1 ||
    duration > 300
  ) {
    formError.textContent = "Тривалість має бути цілим числом від 1 до 300 хвилин";
    return;
  }

  const workout = {
    date: dateInput.value,
    activity_type: activityTypeInput.value.trim(),
    duration_minutes: duration,
    notes: notesInput.value,
  };

  const workoutId = workoutIdInput.value;
  const method = workoutId ? "PUT" : "POST";
  const url = workoutId ? `/api/workouts/${workoutId}` : "/api/workouts";

  try {
    const response = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(workout),
    });
    if (!response.ok) {
      throw new Error(await readApiError(response));
    }

    resetForm();
    await loadWorkouts();
    await checkRagStatus();
  } catch (error) {
    formError.textContent = error.message;
  }
});

aiFillButton.addEventListener("click", handleAiFill);
ragAskButton.addEventListener("click", handleRagAsk);
ragReindexButton.addEventListener("click", handleRagReindex);
agentRunButton.addEventListener("click", handleAgentRun);
cancelButton.addEventListener("click", resetForm);

checkHealth();
checkRagStatus();
resetForm();
loadWorkouts();
