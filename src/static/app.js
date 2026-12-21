const healthStatus = document.querySelector("#health-status");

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

checkHealth();
