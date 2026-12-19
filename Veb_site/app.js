const GEMINI_API_KEY = window.PULSEDROP_GEMINI_KEY || "";
const GEMINI_MODEL = "gemini-2.5-flash";

async function askGemini(question) {
  if (!GEMINI_API_KEY) {
    throw new Error("Не задан API-ключ Gemini");
  }

  const url =
    `https://generativelanguage.googleapis.com/v1beta/models/` +
    `${GEMINI_MODEL}:generateContent`;

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 15000);

  try {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY,
      },
      body: JSON.stringify({
        contents: [
          {
            parts: [{ text: question.slice(0, 500) }],
          },
        ],
      }),
      signal: ctrl.signal,
    });

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error?.message || `HTTP ${res.status}`);
    }

    const parts = data.candidates?.[0]?.content?.parts || [];
    const text = parts.map((p) => p.text || "").join("").trim();
    return text || "Пустой ответ от модели.";
  } finally {
    clearTimeout(timer);
  }
}

document.getElementById("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("question");
  const answerEl = document.getElementById("answer");
  const question = input.value.trim();
  if (!question) return;

  answerEl.textContent = "Думаю...";
  try {
    answerEl.textContent = await askGemini(question);
  } catch (err) {
    answerEl.textContent = `Ошибка: ${err.message}`;
  }
});
