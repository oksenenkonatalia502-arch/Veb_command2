import json
import logging
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

from aiohttp import web

logging.basicConfig(level=logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("DB_PATH", BASE_DIR / "pulsedrop.db"))
PORT = int(os.getenv("PORT", "8080"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS draws (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                prize TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        count = conn.execute("SELECT COUNT(*) FROM draws").fetchone()[0]
        if count == 0:
            conn.executemany(
                "INSERT INTO draws (title, prize) VALUES (?, ?)",
                [
                    ("Drop #1", "VIP Pass"),
                    ("Drop #2", "Telegram Stars"),
                ],
            )
        conn.commit()


@web.middleware
async def cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)

    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


async def index_handler(request: web.Request) -> web.StreamResponse:
    html_path = BASE_DIR / "index.html"
    if not html_path.exists():
        return web.Response(status=404, text="index.html not found")
    return web.FileResponse(html_path)


async def health_handler(request: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def api_stats(request: web.Request) -> web.Response:
    with sqlite3.connect(DB_PATH) as conn:
        draws_count = conn.execute("SELECT COUNT(*) FROM draws").fetchone()[0]
    return web.json_response({"ok": True, "draws_count": draws_count, "online": True})


async def api_draws(request: web.Request) -> web.Response:
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, title, prize, created_at FROM draws ORDER BY id DESC LIMIT 20"
        ).fetchall()
    items = [
        {"id": r[0], "title": r[1], "prize": r[2], "created_at": r[3]}
        for r in rows
    ]
    return web.json_response({"ok": True, "draws": items})


def call_gemini(question: str) -> str:
    if not GEMINI_API_KEY:
        return "GEMINI_API_KEY не задан на сервере."

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    )
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            "Ты помощник проекта PulseDrop. Отвечай кратко и по делу.\n"
                            f"Вопрос: {question}"
                        )
                    }
                ]
            }
        ]
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        logging.warning("Gemini HTTP error: %s", e.code)
        return f"Ошибка Gemini API (HTTP {e.code})."
    except Exception as e:
        logging.warning("Gemini request failed: %s", e)
        return "Не удалось получить ответ от Gemini."

    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") if candidates else []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    return text or "Пустой ответ от модели."


async def api_ask(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    question = str(body.get("question", "")).strip()[:500]
    if not question:
        return web.json_response({"ok": False, "error": "Question is required"}, status=400)

    answer = call_gemini(question)
    return web.json_response({"ok": True, "answer": answer})


def create_app() -> web.Application:
    init_db()
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/", index_handler)
    app.router.add_get("/health", health_handler)
    app.router.add_get("/api/stats", api_stats)
    app.router.add_get("/api/draws", api_draws)
    app.router.add_post("/api/ask", api_ask)
    app.router.add_static("/", path=BASE_DIR, show_index=False)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
