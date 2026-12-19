import asyncio
import logging
import os
import aiosqlite
from aiohttp import web
from google import genai

DB_NAME = os.getenv("DB_NAME", "pulsedrop.db")
VERIFY_MODE = os.getenv("VERIFY_MODE", "soft").lower()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
PORT = int(os.getenv("PORT", "8080"))

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


async def ask_gemini(question: str) -> str:
    if not client:
        return (
            "Подпишись на канал, нажми «Участвовать», забирай /bonus раз в 24 часа "
            "и зови друзей по реф-ссылке."
        )
    res = await asyncio.to_thread(
        client.models.generate_content,
        model="gemini-2.5-flash-lite",
        contents=(
            "Ты краткая техподдержка PulseDrop. Ответь на русском (до 4 предложений).\n"
            f"Вопрос: {question}"
        ),
    )
    return (res.text or "Пустой ответ.").strip()


@web.middleware
async def cors_middleware(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


async def health(request):
    return web.Response(text="PulseDrop backend OK")


async def stats(request):
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN joined = 1 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN joined = 1 THEN tickets ELSE 0 END), 0)
            FROM users
            """
        )
        total_users, active_participants, total_tickets = await cur.fetchone()
        cur_draws = await db.execute("SELECT COUNT(*) FROM draws")
        draws_count = (await cur_draws.fetchone())[0]
    return web.json_response({
        "total_users": total_users,
        "active_participants": active_participants,
        "total_tickets": total_tickets,
        "draws_count": draws_count,
        "verify_mode": VERIFY_MODE,
    })


async def draws(request):
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT id, winner_name, winner_tickets, total_tickets, created_at "
            "FROM draws ORDER BY id DESC LIMIT 10"
        )
        rows = await cur.fetchall()
    return web.json_response({
        "draws": [
            {
                "id": r[0],
                "winner": r[1],
                "winner_tickets": r[2],
                "total_tickets": r[3],
                "chance_pct": round((r[2] / r[3] * 100) if r[3] else 0, 2),
                "created_at": r[4],
            }
            for r in rows
        ]
    })


async def ask(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    q = (payload.get("question") or "").strip()
    if not q:
        return web.json_response({"error": "Question required"}, status=400)
    try:
        return web.json_response({"answer": await ask_gemini(q[:500])})
    except Exception as exc:
        logging.error("Ask error: %s", exc)
        return web.json_response({"error": "AI unavailable"}, status=503)


def create_app() -> web.Application:
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/", health)
    app.router.add_get("/api/stats", stats)
    app.router.add_get("/api/draws", draws)
    app.router.add_post("/api/ask", ask)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
