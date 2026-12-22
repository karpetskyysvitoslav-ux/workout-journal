const healthStatus = document.querySelector("#health-status");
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
const workoutsList = document.querySelector("#workouts-list");
const listStatus = document.querySelector("#list-status");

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

function resetForm() {
  workoutForm.reset();
  workoutIdInput.value = "";
  formTitle.textContent = "Додати тренування";
  saveButton.textContent = "Зберегти";
  cancelButton.hidden = true;
  formError.textContent = "";
  dateInput.value = new Date().toISOString().slice(0, 10);
}

async function readApiError(response) {
  try {
    const data = await response.json();
    return data.error || `Помилка HTTP ${response.status}`;
  } catch (error) {
    return `Помилка HTTP ${response.status}`;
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
  } catch (error) {
    formError.textContent = error.message;
  }
});

cancelButton.addEventListener("click", resetForm);

checkHealth();
resetForm();
loadWorkouts();
