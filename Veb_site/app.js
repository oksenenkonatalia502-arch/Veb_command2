const API_BASE = (window.PULSEDROP_API_BASE || "").replace(/\/+$/, "");

async function loadOverview() {
  const statsEl = document.getElementById("stats");
  const drawsEl = document.getElementById("draws");

  try {
    const [statsRes, drawsRes] = await Promise.all([
      fetch(`${API_BASE}/api/stats`),
      fetch(`${API_BASE}/api/draws`),
    ]);
    const stats = await statsRes.json();
    const drawsData = await drawsRes.json();

    statsEl.textContent = `API онлайн · Дропов в базе: ${stats.draws_count ?? 0}`;
    drawsEl.innerHTML = "";
    for (const item of drawsData.draws || []) {
      const li = document.createElement("li");
      li.textContent = `${item.title} — ${item.prize}`;
      drawsEl.appendChild(li);
    }
  } catch {
    statsEl.textContent = "API недоступен или просыпается.";
  }
}

document.getElementById("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("question");
  const answerEl = document.getElementById("answer");
  const question = input.value.trim();
  if (!question) return;

  answerEl.textContent = "Думаю...";
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 15000);

  try {
    const res = await fetch(`${API_BASE}/api/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
      signal: ctrl.signal,
    });
    const data = await res.json();
    answerEl.textContent = res.ok ? (data.answer || "Пустой ответ.") : (data.error || "Ошибка запроса.");
  } catch {
    answerEl.textContent = "Таймаут или ошибка сети.";
  } finally {
    clearTimeout(timer);
  }
});

loadOverview();
