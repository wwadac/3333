
import html
import logging
import os
import random
import sqlite3
import time
from datetime import datetime
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import Forbidden, RetryAfter, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

BOT_TOKEN = "8291094837:AAEKvSOBHpUmCJcROLqBLm7ZaSRlRhfekfs"
ADMIN_IDS = {899943376}
DB_PATH = "phoenix_pe_bot.sqlite3"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)

log = logging.getLogger("phoenix-bot")


def now_ts() -> int:
    return int(time.time())


def fmt_ts(ts: Optional[int]) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M")


def esc(s: Optional[str]) -> str:
    return html.escape(s or "")


def make_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def db_exec(query: str, params: tuple = ()) -> None:
    with make_conn() as conn:
        conn.execute(query, params)
        conn.commit()


def db_fetchone(query: str, params: tuple = ()):
    with make_conn() as conn:
        cur = conn.execute(query, params)
        return cur.fetchone()


def db_fetchall(query: str, params: tuple = ()):
    with make_conn() as conn:
        cur = conn.execute(query, params)
        return cur.fetchall()


def init_db():
    with make_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                coins INTEGER NOT NULL DEFAULT 0,
                referrals INTEGER NOT NULL DEFAULT 0,
                referred_by INTEGER,
                banned INTEGER NOT NULL DEFAULT 0,
                mute_until INTEGER NOT NULL DEFAULT 0,
                verified INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                last_seen INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                goal TEXT NOT NULL,
                reward INTEGER NOT NULL,
                content_html TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS completions (
                user_id INTEGER NOT NULL,
                task_id INTEGER NOT NULL,
                completed_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, task_id)
            );

            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                details TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL,
                updated_at INTEGER
            );
            """
        )
        conn.commit()


def ensure_user(user_id: int, username: str = "", full_name: str = ""):
    row = db_fetchone("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
    if row is None:
        db_exec(
            """
            INSERT INTO users(user_id, username, full_name, coins, referrals, referred_by, banned, mute_until, verified, created_at, last_seen)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            (user_id, username, full_name, 0, 0, None, 0, 0, 0, now_ts(), now_ts()),
        )
    else:
        db_exec(
            "UPDATE users SET username = ?, full_name = ?, last_seen = ? WHERE user_id = ?",
            (username, full_name, now_ts(), user_id),
        )


def get_user(user_id: int):
    return db_fetchone("SELECT * FROM users WHERE user_id = ?", (user_id,))


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def is_banned(user_id: int) -> bool:
    row = get_user(user_id)
    return bool(row and row["banned"])


def mute_until(user_id: int) -> int:
    row = get_user(user_id)
    return int(row["mute_until"] if row else 0)


def is_muted(user_id: int) -> bool:
    return mute_until(user_id) > now_ts()


def user_balance(user_id: int) -> int:
    row = get_user(user_id)
    return int(row["coins"] if row else 0)


def add_coins(user_id: int, amount: int):
    db_exec("UPDATE users SET coins = coins + ? WHERE user_id = ?", (amount, user_id))


def set_verified(user_id: int, verified: int = 1):
    db_exec("UPDATE users SET verified = ? WHERE user_id = ?", (verified, user_id))


def set_referred_by(user_id: int, referrer_id: int):
    db_exec("UPDATE users SET referred_by = ? WHERE user_id = ?", (referrer_id, user_id))


def inc_referrals(user_id: int, amount: int = 1):
    db_exec("UPDATE users SET referrals = referrals + ? WHERE user_id = ?", (amount, user_id))


def task_exists(task_id: int) -> bool:
    return db_fetchone("SELECT id FROM tasks WHERE id = ?", (task_id,)) is not None


def get_task(task_id: int):
    return db_fetchone("SELECT * FROM tasks WHERE id = ?", (task_id,))


def get_active_tasks():
    return db_fetchall("SELECT * FROM tasks WHERE active = 1 ORDER BY id DESC")


def completed_task(user_id: int, task_id: int) -> bool:
    return db_fetchone("SELECT 1 FROM completions WHERE user_id = ? AND task_id = ?", (user_id, task_id)) is not None


def mark_completed(user_id: int, task_id: int):
    db_exec(
        "INSERT OR REPLACE INTO completions(user_id, task_id, completed_at) VALUES(?,?,?)",
        (user_id, task_id, now_ts()),
    )


def tasks_done_count(user_id: int) -> int:
    row = db_fetchone("SELECT COUNT(*) AS c FROM completions WHERE user_id = ?", (user_id,))
    return int(row["c"]) if row else 0


def total_users_count() -> int:
    row = db_fetchone("SELECT COUNT(*) AS c FROM users")
    return int(row["c"]) if row else 0


def verified_users_count() -> int:
    row = db_fetchone("SELECT COUNT(*) AS c FROM users WHERE verified = 1")
    return int(row["c"]) if row else 0


def banned_users_count() -> int:
    row = db_fetchone("SELECT COUNT(*) AS c FROM users WHERE banned = 1")
    return int(row["c"]) if row else 0


def total_tasks_count() -> int:
    row = db_fetchone("SELECT COUNT(*) AS c FROM tasks")
    return int(row["c"]) if row else 0


def total_active_tasks_count() -> int:
    row = db_fetchone("SELECT COUNT(*) AS c FROM tasks WHERE active = 1")
    return int(row["c"]) if row else 0


def total_coins_in_system() -> int:
    row = db_fetchone("SELECT COALESCE(SUM(coins), 0) AS s FROM users")
    return int(row["s"]) if row else 0


def create_task(title: str, goal: str, reward: int, content_html: str):
    db_exec(
        """
        INSERT INTO tasks(title, goal, reward, content_html, active, created_at)
        VALUES(?,?,?,?,1,?)
        """,
        (title, goal, reward, content_html, now_ts()),
    )


def delete_task(task_id: int):
    db_exec("DELETE FROM tasks WHERE id = ?", (task_id,))
    db_exec("DELETE FROM completions WHERE task_id = ?", (task_id,))


def add_withdrawal(user_id: int, amount: int, details: str):
    db_exec(
        "INSERT INTO withdrawals(user_id, amount, details, status, created_at) VALUES(?,?,?,?,?)",
        (user_id, amount, details, "pending", now_ts()),
    )


def get_pending_withdrawals():
    return db_fetchall(
        """
        SELECT w.*, u.username, u.full_name, u.coins
        FROM withdrawals w
        JOIN users u ON u.user_id = w.user_id
        WHERE w.status = 'pending'
        ORDER BY w.id ASC
        """
    )


def get_withdrawal(wid: int):
    return db_fetchone(
        """
        SELECT w.*, u.username, u.full_name, u.coins
        FROM withdrawals w
        JOIN users u ON u.user_id = w.user_id
        WHERE w.id = ?
        """,
        (wid,),
    )


def set_withdrawal_status(wid: int, status: str):
    db_exec("UPDATE withdrawals SET status = ?, updated_at = ? WHERE id = ?", (status, now_ts(), wid))


def generate_captcha():
    a = random.randint(1, 9)
    b = random.randint(1, 9)
    op = random.choice(["+", "-", "*"])
    if op == "+":
        ans = a + b
    elif op == "-":
        ans = a - b
    else:
        ans = a * b
    return f"{a} {op} {b}", ans


def main_keyboard(admin: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("📌 Задания", callback_data="menu_tasks"),
            InlineKeyboardButton("👤 Профиль", callback_data="menu_profile"),
        ],
        [
            InlineKeyboardButton("💸 Вывод", callback_data="menu_withdraw"),
            InlineKeyboardButton("🤝 Реф программа", callback_data="menu_ref"),
        ],
    ]
    if admin:
        rows.append([InlineKeyboardButton("🛠 Админ панель", callback_data="admin_panel")])
    return InlineKeyboardMarkup(rows)


def back_to_menu_kb(admin: bool = False) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("⬅️ Назад", callback_data="menu_home")]]
    if admin:
        rows[0].append(InlineKeyboardButton("🛠 Админ", callback_data="admin_panel"))
    return InlineKeyboardMarkup(rows)


def admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("➕ Создать задание", callback_data="admin_create_task"),
                InlineKeyboardButton("🗑 Задания", callback_data="admin_tasks"),
            ],
            [
                InlineKeyboardButton("📊 Статистика", callback_data="admin_stats"),
                InlineKeyboardButton("📢 Рассылка", callback_data="admin_broadcast"),
            ],
            [
                InlineKeyboardButton("🔨 Бан", callback_data="admin_ban"),
                InlineKeyboardButton("🔇 Мут", callback_data="admin_mute"),
            ],
            [
                InlineKeyboardButton("💰 Выводы", callback_data="admin_withdrawals"),
                InlineKeyboardButton("⬅️ В меню", callback_data="menu_home"),
            ],
        ]
    )


def task_list_kb(admin: bool = False) -> InlineKeyboardMarkup:
    rows = []
    for task in get_active_tasks():
        rows.append([InlineKeyboardButton(f"#{task['id']} | {task['title'][:24]}", callback_data=f"task_{task['id']}")])
    rows.append([InlineKeyboardButton("⬅️ В меню", callback_data="menu_home")])
    if admin:
        rows.append([InlineKeyboardButton("🛠 Админ", callback_data="admin_panel")])
    return InlineKeyboardMarkup(rows)


def format_task_card(task, user_id: int) -> str:
    done = completed_task(user_id, task["id"])
    status = "✅ Выполнено" if done else "🟢 Доступно"
    return (
        f"📌 <b>Задание #{task['id']}</b>\n\n"
        f"{task['content_html']}\n\n"
        f"🎯 <b>Цель:</b> {esc(task['goal'])}\n"
        f"🎁 <b>Награда:</b> {task['reward']} монет\n"
        f"📎 <b>Статус:</b> {status}"
    )


def user_menu_text(user_id: int) -> str:
    row = get_user(user_id)
    coins = int(row["coins"]) if row else 0
    refs = int(row["referrals"]) if row else 0
    done = tasks_done_count(user_id)
    verified = "Да" if row and row["verified"] else "Нет"
    ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}" if BOT_USERNAME else f"https://t.me/YourBot?start=ref_{user_id}"
    return (
        f"🏠 <b>Главное меню</b>\n\n"
        f"💰 <b>Монеты:</b> {coins}\n"
        f"✅ <b>Выполнено заданий:</b> {done}\n"
        f"👥 <b>Рефералов:</b> {refs}\n"
        f"🛡 <b>Верификация:</b> {verified}\n\n"
        f"Здесь ты выполняешь задания, копишь монеты и выводишь их.\n"
        f"Твоя ссылка для рефералов уже готова во вкладке реф-программы."
    )


def profile_text(user_id: int) -> str:
    row = get_user(user_id)
    if not row:
        return "Профиль не найден."
    referred_by = row["referred_by"]
    return (
        f"👤 <b>Профиль</b>\n\n"
        f"ID: <code>{row['user_id']}</code>\n"
        f"Ник: @{esc(row['username']) if row['username'] else '—'}\n"
        f"Имя: {esc(row['full_name']) if row['full_name'] else '—'}\n"
        f"💰 Монеты: <b>{row['coins']}</b>\n"
        f"✅ Заданий выполнено: <b>{tasks_done_count(user_id)}</b>\n"
        f"👥 Рефералов: <b>{row['referrals']}</b>\n"
        f"🔗 Кто пригласил: <code>{referred_by if referred_by else '—'}</code>\n"
        f"⏱ Регистрация: <code>{fmt_ts(row['created_at'])}</code>\n"
    )


def ref_text(user_id: int) -> str:
    refs = get_user(user_id)["referrals"] if get_user(user_id) else 0
    link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"
    return (
        f"🤝 <b>Реф программа</b>\n\n"
        f"Твоя ссылка:\n<code>{link}</code>\n\n"
        f"За каждого нового игрока по твоей ссылке ты получаешь <b>20 000 монет</b>.\n"
        f"Один и тот же человек может быть засчитан только 1 раз.\n\n"
        f"Текущих приглашений: <b>{refs}</b>"
    )


def withdraw_text(user_id: int) -> str:
    row = get_user(user_id)
    coins = row["coins"] if row else 0
    return (
        f"💸 <b>Вывод</b>\n\n"
        f"Баланс: <b>{coins}</b> монет\n"
        f"Минимальный вывод: <b>5000</b> монет\n\n"
        f"Нажми кнопку ниже и отправь сумму + реквизиты."
    )


def admin_panel_text() -> str:
    return (
        f"🛠 <b>Админ панель</b>\n\n"
        f"Пользователей: <b>{total_users_count()}</b>\n"
        f"Верифицировано: <b>{verified_users_count()}</b>\n"
        f"Забанено: <b>{banned_users_count()}</b>\n"
        f"Заданий: <b>{total_tasks_count()}</b>\n"
        f"Активных заданий: <b>{total_active_tasks_count()}</b>\n"
        f"Монет в системе: <b>{total_coins_in_system()}</b>"
    )


def can_use_bot(user_id: int) -> bool:
    return not is_banned(user_id)


def register_referral(new_user_id: int, referrer_id: Optional[int]):
    if not referrer_id:
        return
    if referrer_id == new_user_id:
        return
    referrer = get_user(referrer_id)
    if not referrer:
        return
    current = get_user(new_user_id)
    if current and current["referred_by"]:
        return
    if current and current["verified"] == 1:
        return
    set_referred_by(new_user_id, referrer_id)
    inc_referrals(referrer_id, 1)
    add_coins(referrer_id, 20000)


async def safe_edit(query, text: str, keyboard=None):
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard, disable_web_page_preview=True)
    except TelegramError:
        await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard, disable_web_page_preview=True)


async def show_home(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.username or "", user.full_name or "")
    row = get_user(user.id)
    if not can_use_bot(user.id):
        text = "⛔️ Твой аккаунт заблокирован."
        if update.callback_query:
            await safe_edit(update.callback_query, text)
        else:
            await update.effective_message.reply_text(text)
        return

    if update.callback_query:
        await safe_edit(update.callback_query, user_menu_text(user.id), main_keyboard(admin=is_admin(user.id)))
    else:
        await update.effective_message.reply_text(user_menu_text(user.id), parse_mode=ParseMode.HTML, reply_markup=main_keyboard(admin=is_admin(user.id)), disable_web_page_preview=True)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.username or "", user.full_name or "")
    if is_banned(user.id):
        await update.message.reply_text("⛔️ Твой аккаунт заблокирован.")
        return

    args = context.args or []
    referrer_id = None
    if args:
        payload = args[0]
        if payload.startswith("ref_") and payload[4:].isdigit():
            referrer_id = int(payload[4:])
        elif payload.isdigit():
            referrer_id = int(payload)

    if get_user(user.id)["verified"] == 1:
        await update.message.reply_text(user_menu_text(user.id), parse_mode=ParseMode.HTML, reply_markup=main_keyboard(admin=is_admin(user.id)), disable_web_page_preview=True)
        return

    context.user_data["captcha_answer"] = None
    context.user_data["pending_referrer"] = referrer_id
    q, ans = generate_captcha()
    context.user_data["captcha_answer"] = ans
    context.user_data["state"] = "captcha"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Новый пример", callback_data="captcha_refresh")]])
    await update.message.reply_text(
        f"🧩 <b>Проверка</b>\n\nРеши пример: <b>{q}</b>\n\nОтправь ответ сообщением.",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


async def admin_only(update: Update):
    user = update.effective_user
    if not is_admin(user.id):
        if update.callback_query:
            await update.callback_query.answer("Нет доступа.", show_alert=True)
        else:
            await update.effective_message.reply_text("Нет доступа.")
        return False
    return True


async def handle_captcha_refresh(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    if not user:
        return
    if is_banned(user.id):
        await query.answer("Аккаунт заблокирован.", show_alert=True)
        return
    q, ans = generate_captcha()
    context.user_data["captcha_answer"] = ans
    context.user_data["state"] = "captcha"
    await safe_edit(
        query,
        f"🧩 <b>Проверка</b>\n\nРеши пример: <b>{q}</b>\n\nОтправь ответ сообщением.",
        InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Новый пример", callback_data="captcha_refresh")]]),
    )


def finish_registration(user_id: int, username: str, full_name: str, referrer_id: Optional[int]):
    ensure_user(user_id, username, full_name)
    if get_user(user_id)["verified"] == 0:
        if referrer_id:
            register_referral(user_id, referrer_id)
        set_verified(user_id, 1)
    db_exec("UPDATE users SET last_seen = ? WHERE user_id = ?", (now_ts(), user_id))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    ensure_user(user.id, user.username or "", user.full_name or "")

    if is_banned(user.id):
        return

    state = context.user_data.get("state")
    text = (update.message.text or "").strip()

    if state == "captcha":
        answer = context.user_data.get("captcha_answer")
        if text and answer is not None and text.replace(" ", "") == str(answer):
            referrer_id = context.user_data.get("pending_referrer")
            finish_registration(user.id, user.username or "", user.full_name or "", referrer_id)
            context.user_data.pop("state", None)
            context.user_data.pop("captcha_answer", None)
            context.user_data.pop("pending_referrer", None)
            await update.message.reply_text("✅ Капча пройдена.", reply_markup=main_keyboard(admin=is_admin(user.id)))
            await update.message.reply_text(user_menu_text(user.id), parse_mode=ParseMode.HTML, reply_markup=main_keyboard(admin=is_admin(user.id)), disable_web_page_preview=True)
        else:
            q, ans = generate_captcha()
            context.user_data["captcha_answer"] = ans
            await update.message.reply_text(
                f"❌ Неверно.\n\nНовый пример: <b>{q}</b>",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Новый пример", callback_data="captcha_refresh")]]),
            )
        return

    if is_muted(user.id) and not is_admin(user.id):
        return

    if state == "task_text":
        draft = context.user_data.get("task_draft", {})
        draft["content_html"] = update.message.text_html
        draft["title"] = (update.message.text or "").splitlines()[0].strip()[:80] or "Без названия"
        context.user_data["task_draft"] = draft
        context.user_data["state"] = "task_reward_after_text"
        await update.message.reply_text("Теперь отправь награду числом (например: 5000).")
        return

    if state == "task_reward_after_text":
        if not text.isdigit():
            await update.message.reply_text("Нужна только цифра.")
            return
        draft = context.user_data.get("task_draft", {})
        draft["reward"] = int(text)
        draft.setdefault("goal", "—")
        create_task(draft["title"], draft["goal"], draft["reward"], draft["content_html"])
        context.user_data.pop("state", None)
        context.user_data.pop("task_draft", None)
        await update.message.reply_text("✅ Задание создано.", reply_markup=admin_keyboard())
        return

    if state == "task_title":
        draft = context.user_data.get("task_draft", {})
        draft["title"] = text
        context.user_data["task_draft"] = draft
        context.user_data["state"] = "task_goal"
        await update.message.reply_text("Отправь цель задания.")
        return

    if state == "task_goal":
        draft = context.user_data.get("task_draft", {})
        draft["goal"] = update.message.text_html
        context.user_data["task_draft"] = draft
        context.user_data["state"] = "task_reward"
        await update.message.reply_text("Отправь награду числом.")
        return

    if state == "task_reward":
        if not text.isdigit():
            await update.message.reply_text("Нужна только цифра.")
            return
        draft = context.user_data.get("task_draft", {})
        draft["reward"] = int(text)
        html_card = (
            f"<b>{esc(draft.get('title', 'Без названия'))}</b>\n\n"
            f"{draft.get('goal', '—')}\n\n"
            f"<b>Награда:</b> {draft['reward']} монет"
        )
        create_task(draft.get("title", "Без названия"), draft.get("goal", "—"), draft["reward"], html_card)
        context.user_data.pop("state", None)
        context.user_data.pop("task_draft", None)
        await update.message.reply_text("✅ Задание создано.", reply_markup=admin_keyboard())
        return

    if state == "broadcast_wait":
        context.user_data["broadcast_source"] = {
            "chat_id": update.effective_chat.id,
            "message_id": update.message.message_id,
        }
        context.user_data["state"] = "broadcast_confirm"
        kb = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("✅ Разослать", callback_data="broadcast_confirm"),
                InlineKeyboardButton("❌ Отмена", callback_data="broadcast_cancel"),
            ]]
        )
        await update.message.reply_text("Подтверди рассылку кнопкой ниже.", reply_markup=kb)
        return

    if state == "ban_user":
        if not text.isdigit():
            await update.message.reply_text("Нужен числовой ID.")
            return
        context.user_data["ban_target"] = int(text)
        kb = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("🔨 Бан", callback_data="ban_do"),
                InlineKeyboardButton("❌ Отмена", callback_data="ban_cancel"),
            ]]
        )
        await update.message.reply_text(f"Подтвердить бан пользователя <code>{text}</code>?", parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    if state == "mute_user":
        parts = text.split()
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
            await update.message.reply_text("Формат: <code>ID минуты</code>", parse_mode=ParseMode.HTML)
            return
        context.user_data["mute_target"] = int(parts[0])
        context.user_data["mute_minutes"] = int(parts[1])
        kb = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("🔇 Мут", callback_data="mute_do"),
                InlineKeyboardButton("❌ Отмена", callback_data="mute_cancel"),
            ]]
        )
        await update.message.reply_text(
            f"Подтвердить мут пользователя <code>{parts[0]}</code> на <b>{parts[1]}</b> минут?",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
        return

    if state == "withdraw_amount":
        if not text.isdigit():
            await update.message.reply_text("Нужна только цифра.")
            return
        amount = int(text)
        if amount < 5000:
            await update.message.reply_text("Минимум 5000 монет.")
            return
        if amount > user_balance(user.id):
            await update.message.reply_text("Недостаточно монет.")
            return
        context.user_data["withdraw_amount"] = amount
        context.user_data["state"] = "withdraw_details"
        await update.message.reply_text("Теперь отправь реквизиты / куда вывести.")
        return

    if state == "withdraw_details":
        amount = context.user_data.get("withdraw_amount")
        details = update.message.text_html
        if amount is None:
            context.user_data.pop("state", None)
            return
        add_withdrawal(user.id, amount, details)
        context.user_data.pop("state", None)
        context.user_data.pop("withdraw_amount", None)
        await update.message.reply_text("✅ Заявка на вывод отправлена администратору.")
        return

    # обычный текст без состояния игнорируем


async def handle_any_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # route non-text inputs for broadcast if needed
    user = update.effective_user
    if not user:
        return
    ensure_user(user.id, user.username or "", user.full_name or "")
    if is_banned(user.id):
        return

    state = context.user_data.get("state")
    if state in {"broadcast_wait"}:
        context.user_data["broadcast_source"] = {
            "chat_id": update.effective_chat.id,
            "message_id": update.effective_message.message_id,
        }
        context.user_data["state"] = "broadcast_confirm"
        kb = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("✅ Разослать", callback_data="broadcast_confirm"),
                InlineKeyboardButton("❌ Отмена", callback_data="broadcast_cancel"),
            ]]
        )
        await update.effective_message.reply_text("Подтверди рассылку кнопкой ниже.", reply_markup=kb)
        return


async def command_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("/start — вход в бота")


async def open_tasks(update: Update, context: ContextTypes.DEFAULT_TYPE, query=None):
    user = update.effective_user
    if is_muted(user.id) and not is_admin(user.id):
        txt = "🔇 Ты временно ограничен."
    else:
        tasks = get_active_tasks()
        if not tasks:
            txt = "📌 Пока заданий нет."
        else:
            txt = f"📌 <b>Задания</b>\n\nДоступно: <b>{len(tasks)}</b>"
    if query:
        await safe_edit(query, txt, task_list_kb(admin=is_admin(user.id)))
    else:
        await update.effective_message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=task_list_kb(admin=is_admin(user.id)))


async def open_profile(update: Update, context: ContextTypes.DEFAULT_TYPE, query=None):
    user = update.effective_user
    txt = profile_text(user.id)
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⬅️ В меню", callback_data="menu_home")],
        ]
    )
    if query:
        await safe_edit(query, txt, kb)
    else:
        await update.effective_message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=kb)


async def open_ref(update: Update, context: ContextTypes.DEFAULT_TYPE, query=None):
    user = update.effective_user
    txt = ref_text(user.id)
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⬅️ В меню", callback_data="menu_home"),
            ]
        ]
    )
    if query:
        await safe_edit(query, txt, kb)
    else:
        await update.effective_message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)


async def open_withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE, query=None):
    user = update.effective_user
    txt = withdraw_text(user.id)
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("💸 Создать заявку", callback_data="withdraw_start")],
            [InlineKeyboardButton("⬅️ В меню", callback_data="menu_home")],
        ]
    )
    if query:
        await safe_edit(query, txt, kb)
    else:
        await update.effective_message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=kb)


async def open_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, query=None):
    if not await admin_only(update):
        return
    txt = admin_panel_text()
    if query:
        await safe_edit(query, txt, admin_keyboard())
    else:
        await update.effective_message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())


async def show_task(update: Update, context: ContextTypes.DEFAULT_TYPE, task_id: int):
    query = update.callback_query
    user = update.effective_user
    task = get_task(task_id)
    if not task or task["active"] != 1:
        await query.answer("Задание не найдено.", show_alert=True)
        return
    done = completed_task(user.id, task_id)
    kb_rows = []
    if not done:
        kb_rows.append([InlineKeyboardButton("✅ Выполнить и получить монеты", callback_data=f"task_take_{task_id}")])
    kb_rows.append([InlineKeyboardButton("⬅️ К списку", callback_data="menu_tasks")])
    if is_admin(user.id):
        kb_rows.append([InlineKeyboardButton("🗑 Удалить", callback_data=f"admin_task_del_{task_id}")])
    await safe_edit(query, format_task_card(task, user.id), InlineKeyboardMarkup(kb_rows))


async def complete_task(update: Update, context: ContextTypes.DEFAULT_TYPE, task_id: int):
    query = update.callback_query
    user = update.effective_user
    task = get_task(task_id)
    if not task or task["active"] != 1:
        await query.answer("Задание не найдено.", show_alert=True)
        return
    if completed_task(user.id, task_id):
        await query.answer("Уже выполнено.", show_alert=True)
        return
    mark_completed(user.id, task_id)
    add_coins(user.id, int(task["reward"]))
    await query.answer(f"+{task['reward']} монет", show_alert=True)
    await show_task(update, context, task_id)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    if not user:
        return
    ensure_user(user.id, user.username or "", user.full_name or "")

    data = query.data or ""
    await query.answer()

    if data == "captcha_refresh":
        await handle_captcha_refresh(update, context)
        return

    if data == "menu_home":
        await show_home(update, context)
        return
    if data == "menu_tasks":
        await open_tasks(update, context, query)
        return
    if data == "menu_profile":
        await open_profile(update, context, query)
        return
    if data == "menu_ref":
        await open_ref(update, context, query)
        return
    if data == "menu_withdraw":
        await open_withdraw(update, context, query)
        return
    if data == "admin_panel":
        await open_admin(update, context, query)
        return

    if is_banned(user.id) and not is_admin(user.id):
        await query.answer("Аккаунт заблокирован.", show_alert=True)
        return

    if data.startswith("task_") and data[5:].isdigit():
        if is_muted(user.id) and not is_admin(user.id):
            await query.answer("Ты временно ограничен.", show_alert=True)
            return
        await show_task(update, context, int(data[5:]))
        return

    if data.startswith("task_take_") and data[10:].isdigit():
        if is_muted(user.id) and not is_admin(user.id):
            await query.answer("Ты временно ограничен.", show_alert=True)
            return
        await complete_task(update, context, int(data[10:]))
        return

    if data == "withdraw_start":
        if is_muted(user.id) and not is_admin(user.id):
            await query.answer("Ты временно ограничен.", show_alert=True)
            return
        context.user_data["state"] = "withdraw_amount"
        await query.message.reply_text("Отправь сумму вывода числом.")
        return

    if data == "admin_create_task":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        kb = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("Один текст", callback_data="task_mode_text"),
                InlineKeyboardButton("По полям", callback_data="task_mode_form"),
            ]]
        )
        await safe_edit(query, "Выбери способ создания задания.", kb)
        return

    if data == "task_mode_text":
        context.user_data["state"] = "task_text"
        context.user_data["task_draft"] = {}
        await query.message.reply_text("Отправь одно сообщение с заданием. Форматирование сохранится. Потом я попрошу награду.")
        return

    if data == "task_mode_form":
        context.user_data["state"] = "task_title"
        context.user_data["task_draft"] = {}
        await query.message.reply_text("Отправь заголовок задания.")
        return

    if data == "admin_tasks":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        tasks = get_active_tasks()
        if not tasks:
            await safe_edit(query, "Заданий пока нет.", admin_keyboard())
            return
        rows = []
        for t in tasks:
            rows.append(
                [
                    InlineKeyboardButton(f"#{t['id']} | {t['title'][:24]}", callback_data=f"task_{t['id']}"),
                    InlineKeyboardButton("🗑", callback_data=f"admin_task_del_{t['id']}"),
                ]
            )
        rows.append([InlineKeyboardButton("⬅️ Админ", callback_data="admin_panel")])
        await safe_edit(query, "📌 <b>Активные задания</b>", InlineKeyboardMarkup(rows))
        return

    if data.startswith("admin_task_del_") and data[15:].isdigit():
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        task_id = int(data[15:])
        delete_task(task_id)
        await query.answer("Задание удалено.", show_alert=True)
        await open_admin(update, context, query)
        return

    if data == "admin_stats":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        await open_admin(update, context, query)
        return

    if data == "admin_broadcast":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        context.user_data["state"] = "broadcast_wait"
        await query.message.reply_text("Отправь сообщение, которое нужно разослать. Оно сохранит форматирование/медиа.")
        return

    if data == "broadcast_confirm":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        src = context.user_data.get("broadcast_source")
        if not src:
            await query.answer("Источник не найден.", show_alert=True)
            return
        targets = db_fetchall("SELECT user_id FROM users WHERE banned = 0 AND verified = 1")
        ok = 0
        bad = 0
        for r in targets:
            uid = int(r["user_id"])
            try:
                await context.bot.copy_message(
                    chat_id=uid,
                    from_chat_id=src["chat_id"],
                    message_id=src["message_id"],
                )
                ok += 1
            except (Forbidden, TelegramError, RetryAfter):
                bad += 1
        context.user_data.pop("state", None)
        context.user_data.pop("broadcast_source", None)
        await query.message.reply_text(f"✅ Рассылка завершена.\nУспешно: {ok}\nОшибок: {bad}")
        return

    if data == "broadcast_cancel":
        context.user_data.pop("state", None)
        context.user_data.pop("broadcast_source", None)
        await query.message.reply_text("Рассылка отменена.")
        return

    if data == "admin_ban":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        context.user_data["state"] = "ban_user"
        await query.message.reply_text("Отправь Telegram ID пользователя для бана.")
        return

    if data == "ban_do":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        target = context.user_data.get("ban_target")
        if not target:
            await query.answer("Пользователь не найден.", show_alert=True)
            return
        db_exec("UPDATE users SET banned = 1 WHERE user_id = ?", (target,))
        context.user_data.pop("state", None)
        context.user_data.pop("ban_target", None)
        await query.message.reply_text(f"✅ Пользователь <code>{target}</code> забанен.", parse_mode=ParseMode.HTML)
        return

    if data == "ban_cancel":
        context.user_data.pop("state", None)
        context.user_data.pop("ban_target", None)
        await query.message.reply_text("Бан отменён.")
        return

    if data == "admin_mute":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        context.user_data["state"] = "mute_user"
        await query.message.reply_text("Отправь: <code>ID минуты</code>\nПример: <code>123456789 60</code>", parse_mode=ParseMode.HTML)
        return

    if data == "mute_do":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        target = context.user_data.get("mute_target")
        minutes = context.user_data.get("mute_minutes")
        if not target or not minutes:
            await query.answer("Данные не найдены.", show_alert=True)
            return
        until = now_ts() + int(minutes) * 60
        db_exec("UPDATE users SET mute_until = ? WHERE user_id = ?", (until, target))
        context.user_data.pop("state", None)
        context.user_data.pop("mute_target", None)
        context.user_data.pop("mute_minutes", None)
        await query.message.reply_text(f"✅ Пользователь <code>{target}</code> получил мут на {minutes} минут.", parse_mode=ParseMode.HTML)
        return

    if data == "mute_cancel":
        context.user_data.pop("state", None)
        context.user_data.pop("mute_target", None)
        context.user_data.pop("mute_minutes", None)
        await query.message.reply_text("Мут отменён.")
        return

    if data == "admin_withdrawals":
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        rows = get_pending_withdrawals()
        if not rows:
            await safe_edit(query, "Пока нет заявок на вывод.", admin_keyboard())
            return
        text = "💰 <b>Заявки на вывод</b>\n\n"
        kb_rows = []
        for r in rows[:20]:
            text += (
                f"#{r['id']} | <code>{r['user_id']}</code> | <b>{r['amount']}</b> монет\n"
                f"Реквизиты: {r['details']}\n"
                f"Баланс: {r['coins']}\n\n"
            )
            kb_rows.append([
                InlineKeyboardButton(f"✅ #{r['id']}", callback_data=f"wd_ok_{r['id']}"),
                InlineKeyboardButton(f"❌ #{r['id']}", callback_data=f"wd_no_{r['id']}"),
            ])
        kb_rows.append([InlineKeyboardButton("⬅️ Админ", callback_data="admin_panel")])
        await safe_edit(query, text, InlineKeyboardMarkup(kb_rows))
        return

    if data.startswith("wd_ok_") and data[6:].isdigit():
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        wid = int(data[6:])
        row = get_withdrawal(wid)
        if not row:
            await query.answer("Не найдено.", show_alert=True)
            return
        if row["status"] != "pending":
            await query.answer("Уже обработано.", show_alert=True)
            return
        if user_balance(int(row["user_id"])) < int(row["amount"]):
            await query.answer("Недостаточно баланса у пользователя.", show_alert=True)
            return
        db_exec("UPDATE users SET coins = coins - ? WHERE user_id = ?", (int(row["amount"]), int(row["user_id"])))
        set_withdrawal_status(wid, "approved")
        await query.answer("Одобрено.", show_alert=True)
        await query.message.reply_text(f"✅ Заявка #{wid} одобрена.")
        return

    if data.startswith("wd_no_") and data[6:].isdigit():
        if not is_admin(user.id):
            await query.answer("Нет доступа.", show_alert=True)
            return
        wid = int(data[6:])
        row = get_withdrawal(wid)
        if not row:
            await query.answer("Не найдено.", show_alert=True)
            return
        set_withdrawal_status(wid, "denied")
        await query.answer("Отклонено.", show_alert=True)
        await query.message.reply_text(f"❌ Заявка #{wid} отклонена.")
        return

    if data == "admin_panel" and is_admin(user.id):
        await open_admin(update, context, query)
        return

    await query.answer()


BOT_USERNAME = ""


async def post_init(app: Application):
    global BOT_USERNAME
    me = await app.bot.get_me()
    BOT_USERNAME = me.username or ""
    log.info("Bot username: %s", BOT_USERNAME)


def build_app() -> Application:
    if BOT_TOKEN == "PUT_YOUR_BOT_TOKEN_HERE":
        raise RuntimeError("Set BOT_TOKEN environment variable.")
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", command_help))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text), group=1)
    return app


def main():
    init_db()
    app = build_app()
    log.info("Starting bot...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
