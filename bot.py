import asyncio
import json
import logging
import os
import random
import time
import aiosqlite
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart, Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from google import genai

# ================= НАСТРОЙКИ ИЗ RENDER ENV =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHANNEL_ID = os.getenv("CHANNEL_ID", "@твой_канал")
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/твой_канал")
VERIFY_MODE = os.getenv("VERIFY_MODE", "soft").lower()  # strict | soft | manual
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", "8080"))
BONUS_COOLDOWN_SEC = 24 * 3600
# ===========================================================

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
DB_NAME = "pulsedrop.db"


async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                tickets INTEGER DEFAULT 1,
                joined INTEGER DEFAULT 0,
                referred_by INTEGER,
                referral_rewarded INTEGER DEFAULT 0,
                last_bonus_at INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS promocodes (
                code TEXT PRIMARY KEY,
                bonus_tickets INTEGER NOT NULL,
                max_uses INTEGER NOT NULL,
                uses_count INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS promo_uses (
                code TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (code, user_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS draws (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                winner_id INTEGER NOT NULL,
                winner_name TEXT NOT NULL,
                winner_tickets INTEGER NOT NULL,
                total_tickets INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)
        await db.commit()


async def is_subscribed(user_id: int) -> tuple[bool, str]:
    if VERIFY_MODE in ("soft", "manual"):
        return True, "ok"
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
        if member.status in ("member", "administrator", "creator"):
            return True, "ok"
        return False, "not_member"
    except Exception as exc:
        logging.warning("Subscription check failed: %s", exc)
        return False, "api_error"


def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Участвовать в розыгрыше", callback_data="join_giveaway")],
        [
            InlineKeyboardButton(text="📊 Шансы и рефы", callback_data="my_stats"),
            InlineKeyboardButton(text="🎰 Ежедневный бонус", callback_data="daily_bonus"),
        ],
        [InlineKeyboardButton(text="📢 Подписаться на канал", url=CHANNEL_URL)],
        [InlineKeyboardButton(text="🤖 Техподдержка (ИИ)", callback_data="support_info")],
    ])


async def ask_gemini(question: str) -> str:
    if not client:
        return (
            "Подпишись на канал, нажми «Участвовать», забирай бонус раз в 24 часа "
            "и зови друзей — билет за реферала засчитывается после подтверждения участия."
        )
    response = await asyncio.to_thread(
        client.models.generate_content,
        model="gemini-2.5-flash-lite",
        contents=(
            "Ты краткая и дружелюбная техподдержка Telegram-бота розыгрышей PulseDrop. "
            "Отвечай по делу на русском языке (до 4 предложений).\n"
            f"Вопрос пользователя: {question}"
        ),
    )
    return (response.text or "Пустой ответ от модели.").strip()


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_id = message.from_user.id
    username = message.from_user.username or message.from_user.first_name
    args = message.text.split()
    ref_id = int(args[1]) if len(args) > 1 and args[1].isdigit() else None

    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        exists = await cur.fetchone()
        if not exists:
            valid_ref = ref_id if (ref_id and ref_id != user_id) else None
            await db.execute(
                """
                INSERT INTO users (user_id, username, tickets, joined, referred_by, referral_rewarded)
                VALUES (?, ?, 1, 0, ?, 0)
                """,
                (user_id, username, valid_ref),
            )
            await db.commit()

    text = (
        f"Привет, <b>{message.from_user.first_name}</b>! 👋\n\n"
        "Ядро <b>PulseDrop Bot</b> готово:\n"
        "• Жми «Участвовать» (реферальный +1 билет начисляется после подтверждения)\n"
        "• Забирай <code>/bonus</code> раз в сутки и активируй <code>/promo КОД</code>\n"
        "• Спрашивай ИИ через <code>/ask вопрос</code>"
    )
    await message.answer(text, reply_markup=main_menu(), parse_mode="HTML")


@dp.callback_query(F.data == "join_giveaway")
async def join_giveaway(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    ok, reason = await is_subscribed(user_id)
    if not ok:
        msg = (
            "Сначала подпишись на канал и повтори попытку."
            if reason == "not_member"
            else "Не удалось проверить подписку (проверь права бота в канале или VERIFY_MODE=soft)."
        )
        await callback.answer(msg, show_alert=True)
        return

    rewarded_ref = None
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT referred_by, referral_rewarded FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = await cur.fetchone()
        await db.execute("UPDATE users SET joined = 1 WHERE user_id = ?", (user_id,))

        if row and row[0] and row[1] == 0:
            ref_id = row[0]
            await db.execute(
                "UPDATE users SET tickets = tickets + 1 WHERE user_id = ?",
                (ref_id,),
            )
            await db.execute(
                "UPDATE users SET referral_rewarded = 1 WHERE user_id = ?",
                (user_id,),
            )
            rewarded_ref = ref_id
        await db.commit()

    if rewarded_ref:
        try:
            await bot.send_message(
                rewarded_ref,
                "🎟 Твой реферал подтвердил участие — тебе начислен <b>+1 билет</b>!",
                parse_mode="HTML",
            )
        except Exception:
            pass

    await callback.answer("Участие подтверждено! Билеты в пуле 🎉", show_alert=True)


@dp.callback_query(F.data == "daily_bonus")
async def cb_daily_bonus(callback: types.CallbackQuery):
    now = int(time.time())
    user_id = callback.from_user.id
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT last_bonus_at FROM users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if not row:
            await callback.answer("Сначала напиши /start", show_alert=True)
            return
        last_bonus = row[0] or 0
        rem = BONUS_COOLDOWN_SEC - (now - last_bonus)
        if rem > 0:
            hours = rem // 3600
            mins = (rem % 3600) // 60
            await callback.answer(f"Бонус будет доступен через {hours}ч {mins}м", show_alert=True)
            return
        await db.execute(
            "UPDATE users SET tickets = tickets + 1, last_bonus_at = ? WHERE user_id = ?",
            (now, user_id),
        )
        await db.commit()
    await callback.answer("Ежедневный бонус получен: +1 билет! 🎰", show_alert=True)


@dp.message(Command("bonus"))
async def cmd_bonus(message: types.Message):
    now = int(time.time())
    user_id = message.from_user.id
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT last_bonus_at FROM users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if not row:
            await message.answer("Сначала нажми /start.")
            return
        rem = BONUS_COOLDOWN_SEC - (now - (row[0] or 0))
        if rem > 0:
            hours = rem // 3600
            mins = (rem % 3600) // 60
            await message.answer(f"⏳ Следующий бонус через <b>{hours}ч {mins}м</b>.", parse_mode="HTML")
            return
        await db.execute(
            "UPDATE users SET tickets = tickets + 1, last_bonus_at = ? WHERE user_id = ?",
            (now, user_id),
        )
        await db.commit()
    await message.answer("🎰 Ты забрал ежедневный бонус: <b>+1 билет</b>!", parse_mode="HTML")


@dp.message(Command("addpromo"))
async def cmd_addpromo(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = message.text.split()
    if len(parts) < 4:
        await message.answer("Формат: <code>/addpromo КОД билеты лимит</code>", parse_mode="HTML")
        return
    code = parts[1].upper()
    tickets = int(parts[2])
    max_uses = int(parts[3])
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT INTO promocodes (code, bonus_tickets, max_uses, uses_count)
            VALUES (?, ?, ?, 0)
            ON CONFLICT(code) DO UPDATE SET bonus_tickets = excluded.bonus_tickets, max_uses = excluded.max_uses
            """,
            (code, tickets, max_uses),
        )
        await db.commit()
    await message.answer(f"✅ Промокод <code>{code}</code> сохранён (+{tickets} билетов, лимит {max_uses}).", parse_mode="HTML")


@dp.message(Command("promo"))
async def cmd_promo(message: types.Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("Формат: <code>/promo КОД</code>", parse_mode="HTML")
        return
    code = parts[1].upper()
    user_id = message.from_user.id

    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT bonus_tickets, max_uses, uses_count FROM promocodes WHERE code = ?",
            (code,),
        )
        promo = await cur.fetchone()
        if not promo:
            await message.answer("❌ Промокод не найден.")
            return
        bonus_tickets, max_uses, uses_count = promo
        if uses_count >= max_uses:
            await message.answer("❌ Лимит активаций промокода исчерпан.")
            return
        cur_used = await db.execute(
            "SELECT 1 FROM promo_uses WHERE code = ? AND user_id = ?",
            (code, user_id),
        )
        if await cur_used.fetchone():
            await message.answer("⚠️ Ты уже активировал этот промокод.")
            return
        await db.execute("INSERT INTO promo_uses (code, user_id) VALUES (?, ?)", (code, user_id))
        await db.execute("UPDATE promocodes SET uses_count = uses_count + 1 WHERE code = ?", (code,))
        await db.execute("UPDATE users SET tickets = tickets + ? WHERE user_id = ?", (bonus_tickets, user_id))
        await db.commit()

    await message.answer(f"🎟 Промокод <code>{code}</code> активирован: <b>+{bonus_tickets} билетов</b>!", parse_mode="HTML")


@dp.callback_query(F.data == "my_stats")
async def my_stats(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT tickets, joined FROM users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        cur_total = await db.execute("SELECT COALESCE(SUM(tickets), 0), COUNT(*) FROM users WHERE joined = 1")
        total_tickets, total_users = await cur_total.fetchone()

    tickets = row[0] if row else 1
    joined = row[1] if row else 0
    chance = (tickets / total_tickets * 100) if (joined and total_tickets > 0) else 0.0
    bot_info = await bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start={user_id}"
    status_text = "✅ Подтверждено" if joined else "❌ Не подтверждено"

    text = (
        f"📊 <b>Статистика</b>\n\n"
        f"Статус: {status_text}\n"
        f"Билетов: <b>{tickets}</b>\n"
        f"Участников в пуле: <b>{total_users}</b>\n"
        f"Шанс на победу: <b>{chance:.2f}%</b>\n\n"
        f"Реф-ссылка:\n<code>{ref_link}</code>"
    )
    await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "support_info")
async def support_info(callback: types.CallbackQuery):
    await callback.message.answer("Напиши вопрос: <code>/ask ваш вопрос</code>", parse_mode="HTML")
    await callback.answer()


@dp.message(Command("ask"))
async def cmd_ask(message: types.Message):
    question = message.text.replace("/ask", "", 1).strip()
    if not question:
        await message.answer("Формат: <code>/ask Как повысить шансы?</code>", parse_mode="HTML")
        return
    try:
        answer = await ask_gemini(question)
        await message.answer(f"🤖 {answer}")
    except Exception as exc:
        logging.error("Gemini error: %s", exc)
        await message.answer("ИИ-поддержка временно недоступна, попробуй позже.")


@dp.message(Command("draw"))
async def cmd_draw(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return

    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT user_id, COALESCE(username, 'user'), tickets FROM users WHERE joined = 1 AND tickets > 0"
        )
        rows = await cur.fetchall()
        if not rows:
            await message.answer("Нет подтверждённых участников.")
            return

        user_ids = [r[0] for r in rows]
        usernames = [r[1] for r in rows]
        weights = [r[2] for r in rows]
        total_tickets = sum(weights)

        idx = random.choices(range(len(rows)), weights=weights, k=1)[0]
        winner_id = user_ids[idx]
        winner_name = usernames[idx]
        winner_tickets = weights[idx]
        now = int(time.time())

        await db.execute(
            """
            INSERT INTO draws (winner_id, winner_name, winner_tickets, total_tickets, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (winner_id, winner_name, winner_tickets, total_tickets, now),
        )
        await db.commit()

    chance = winner_tickets / total_tickets * 100
    await message.answer(
        f"🎉 <b>Победитель:</b> @{winner_name} (<code>{winner_id}</code>)\n"
        f"Билетов у победителя: {winner_tickets} из {total_tickets} ({chance:.2f}%)",
        parse_mode="HTML",
    )


@dp.message(Command("history"))
async def cmd_history(message: types.Message):
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT id, winner_name, winner_tickets, total_tickets FROM draws ORDER BY id DESC LIMIT 5"
        )
        rows = await cur.fetchall()
    if not rows:
        await message.answer("История розыгрышей пока пуста.")
        return
    lines = ["🏆 <b>Последние розыгрыши:</b>"]
    for draw_id, w_name, w_t, tot_t in rows:
        pct = (w_t / tot_t * 100) if tot_t else 0
        lines.append(f"#{draw_id} — @{w_name} ({pct:.2f}%)")
    await message.answer("\n".join(lines), parse_mode="HTML")


# ================= HTTP API ДЛЯ САЙТА И RENDER =================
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


async def health_check(request):
    return web.Response(text="PulseDrop Bot is running!")


async def api_stats(request):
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


async def api_draws(request):
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT id, winner_name, winner_tickets, total_tickets, created_at FROM draws ORDER BY id DESC LIMIT 10"
        )
        rows = await cur.fetchall()
    data = [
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
    return web.json_response({"draws": data})


async def api_ask(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    question = (payload.get("question") or "").strip()
    if not question:
        return web.json_response({"error": "Question is required"}, status=400)
    try:
        answer = await ask_gemini(question[:500])
        return web.json_response({"answer": answer})
    except Exception as exc:
        logging.error("API ask error: %s", exc)
        return web.json_response({"error": "AI unavailable"}, status=503)


async def start_web_server():
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/", health_check)
    app.router.add_get("/api/stats", api_stats)
    app.router.add_get("/api/draws", api_draws)
    app.router.add_post("/api/ask", api_ask)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logging.info("Health & API server started on port %s", PORT)


async def main():
    await init_db()
    await start_web_server()
    logging.info("Бот запущен (VERIFY_MODE=%s)...", VERIFY_MODE)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
