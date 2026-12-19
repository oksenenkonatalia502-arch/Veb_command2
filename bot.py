import asyncio
import logging
import os
import random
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
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", "8080"))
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
                referred_by INTEGER
            )
        """)
        await db.commit()


async def is_subscribed(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception:
        return False


def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Участвовать в розыгрыше", callback_data="join_giveaway")],
        [InlineKeyboardButton(text="📊 Мои шансы и рефералы", callback_data="my_stats")],
        [InlineKeyboardButton(text="📢 Подписаться на канал", url=CHANNEL_URL)],
        [InlineKeyboardButton(text="🤖 Техподдержка (ИИ)", callback_data="support_info")],
    ])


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
                "INSERT INTO users (user_id, username, tickets, joined, referred_by) VALUES (?, ?, 1, 0, ?)",
                (user_id, username, valid_ref),
            )
            if valid_ref:
                await db.execute(
                    "UPDATE users SET tickets = tickets + 1 WHERE user_id = ?",
                    (valid_ref,),
                )
            await db.commit()

    text = (
        f"Привет, <b>{message.from_user.first_name}</b>! 👋\n\n"
        "Добро пожаловать в <b>PulseDrop Bot</b>.\n"
        "• Подпишись на канал и нажми «Участвовать»\n"
        "• Приглашай друзей — каждый друг даёт <b>+1 билет</b> к шансу на победу!"
    )
    await message.answer(text, reply_markup=main_menu(), parse_mode="HTML")


@dp.callback_query(F.data == "join_giveaway")
async def join_giveaway(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if not await is_subscribed(user_id):
        await callback.answer(
            "Сначала подпишись на канал! (Если уже подписан — проверь, добавлен ли бот в админы)",
            show_alert=True,
        )
        return

    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE users SET joined = 1 WHERE user_id = ?", (user_id,))
        await db.commit()

    await callback.answer("Ты в деле! Твои билеты участвуют в розыгрыше 🎉", show_alert=True)


@dp.callback_query(F.data == "my_stats")
async def my_stats(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT tickets, joined FROM users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        cur_total = await db.execute("SELECT SUM(tickets), COUNT(*) FROM users WHERE joined = 1")
        total_tickets, total_users = await cur_total.fetchone()

    tickets = row[0] if row else 1
    joined = row[1] if row else 0
    total_tickets = total_tickets or 0
    chance = (tickets / total_tickets * 100) if (joined and total_tickets > 0) else 0.0

    bot_info = await bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start={user_id}"

    status_text = "✅ Участвуешь" if joined else "❌ Не подтверждено"
    text = (
        f"📊 <b>Твоя статистика</b>\n\n"
        f"Статус: {status_text}\n"
        f"Твои билеты: <b>{tickets}</b>\n"
        f"Всего участников: <b>{total_users}</b>\n"
        f"Твой шанс на победу: <b>{chance:.2f}%</b>\n\n"
        f"🔗 Твоя реф-ссылка (+1 билет за друга):\n<code>{ref_link}</code>"
    )
    await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "support_info")
async def support_info(callback: types.CallbackQuery):
    await callback.message.answer(
        "Напиши свой вопрос командой:\n<code>/ask твой вопрос</code>",
        parse_mode="HTML",
    )
    await callback.answer()


@dp.message(Command("ask"))
async def cmd_ask(message: types.Message):
    question = message.text.replace("/ask", "", 1).strip()
    if not question:
        await message.answer("Напиши вопрос после команды, например:\n<code>/ask Как участвовать?</code>", parse_mode="HTML")
        return

    if not client:
        await message.answer("🤖 Поддержка: подпишись на канал, нажми «Участвовать» и зови друзей за +1 билет.")
        return

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash-lite",
            contents=f"Ты вежливая и краткая техподдержка Telegram-бота розыгрышей PulseDrop. Ответь на русском: {question}",
        )
        await message.answer(response.text)
    except Exception as e:
        logging.error(e)
        await message.answer("Сейчас ИИ-поддержка немного перегружена, попробуй через минуту.")


@dp.message(Command("draw"))
async def cmd_draw(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return

    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT user_id, username, tickets FROM users WHERE joined = 1")
        rows = await cur.fetchall()

    if not rows:
        await message.answer("Пока нет подтверждённых участников.")
        return

    pool = []
    for uid, uname, t in rows:
        pool.extend([(uid, uname)] * t)

    winner_id, winner_name = random.choice(pool)
    await message.answer(
        f"🎉 <b>Победитель:</b> @{winner_name} (ID: <code>{winner_id}</code>)\n"
        f"Всего билетов в барабане: {len(pool)}",
        parse_mode="HTML",
    )


# Лёгкий веб-сервер, чтобы Render видел открытый порт и не ронял бота
async def health_check(request):
    return web.Response(text="PulseDrop Bot is running!")


async def start_web_server():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logging.info(f"Health server started on port {PORT}")


async def main():
    await init_db()
    await start_web_server()
    logging.info("Бот запущен...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
