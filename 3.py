import logging
import random
import sqlite3
import asyncio
from contextlib import contextmanager

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

# ---------- НАСТРОЙКИ ----------
BOT_TOKEN = "8291094837:AAEKvSOBHpUmCJcROLqBLm7ZaSRlRhfekfs"          # заменить на реальный
ADMIN_ID = 899943376                   # заменить на ID администратора
DB_FILE = "phoenix_bot.db"
# --------------------------------

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# ---------- РАБОТА С БАЗОЙ ----------
class DB:
    """Контекстный менеджер для работы с SQLite."""
    def __init__(self):
        self.conn = sqlite3.connect(DB_FILE)
        self.cur = self.conn.cursor()
        self.cur.execute("PRAGMA journal_mode=WAL")
    def commit(self):
        self.conn.commit()
    def close(self):
        self.conn.close()
    def __enter__(self):
        return self
    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self.commit()
        self.close()

def init_db():
    with DB() as db:
        db.cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                balance INTEGER DEFAULT 0,
                referrer_id INTEGER,
                banned INTEGER DEFAULT 0,
                muted INTEGER DEFAULT 0,
                captcha_passed INTEGER DEFAULT 0
            )
        """)
        db.cur.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                task_id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT,
                reward INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.cur.execute("""
            CREATE TABLE IF NOT EXISTS completed_tasks (
                user_id INTEGER,
                task_id INTEGER,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, task_id)
            )
        """)
        db.cur.execute("""
            CREATE TABLE IF NOT EXISTS pending_withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                amount INTEGER,
                nickname TEXT,
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.commit()

def add_user(user_id, username, first_name, referrer_id=None):
    with DB() as db:
        db.cur.execute(
            "INSERT OR IGNORE INTO users (user_id, username, first_name, balance, referrer_id) VALUES (?,?,?,0,?)",
            (user_id, username, first_name, referrer_id)
        )
        db.commit()

def user_exists(user_id):
    with DB() as db:
        db.cur.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,))
        return db.cur.fetchone() is not None

def set_captcha_passed(user_id):
    with DB() as db:
        db.cur.execute("UPDATE users SET captcha_passed=1 WHERE user_id=?", (user_id,))
        db.commit()

def get_user(user_id):
    with DB() as db:
        db.cur.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        return db.cur.fetchone()

def add_balance(user_id, amount):
    with DB() as db:
        db.cur.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (amount, user_id))
        db.commit()

def is_banned(user_id):
    row = get_user(user_id)
    return row and row[5] == 1

def ban_user(user_id):
    with DB() as db:
        db.cur.execute("UPDATE users SET banned=1 WHERE user_id=?", (user_id,))
        db.commit()

def unban_user(user_id):
    with DB() as db:
        db.cur.execute("UPDATE users SET banned=0 WHERE user_id=?", (user_id,))
        db.commit()

def mute_user(user_id):
    with DB() as db:
        db.cur.execute("UPDATE users SET muted=1 WHERE user_id=?", (user_id,))
        db.commit()

def unmute_user(user_id):
    with DB() as db:
        db.cur.execute("UPDATE users SET muted=0 WHERE user_id=?", (user_id,))
        db.commit()

def get_all_users():
    with DB() as db:
        db.cur.execute("SELECT user_id FROM users WHERE banned=0")
        return db.cur.fetchall()

def add_task(text, reward):
    with DB() as db:
        db.cur.execute("INSERT INTO tasks (text, reward) VALUES (?,?)", (text, reward))
        db.commit()

def delete_task(task_id):
    with DB() as db:
        db.cur.execute("DELETE FROM tasks WHERE task_id=?", (task_id,))
        db.commit()

def get_tasks():
    with DB() as db:
        db.cur.execute("SELECT task_id, text, reward FROM tasks ORDER BY task_id")
        return db.cur.fetchall()

def is_task_completed(user_id, task_id):
    with DB() as db:
        db.cur.execute("SELECT 1 FROM completed_tasks WHERE user_id=? AND task_id=?", (user_id, task_id))
        return db.cur.fetchone() is not None

def complete_task(user_id, task_id, reward):
    with DB() as db:
        db.cur.execute("INSERT OR IGNORE INTO completed_tasks (user_id, task_id) VALUES (?,?)", (user_id, task_id))
        db.cur.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (reward, user_id))
        db.commit()

def get_completed_tasks_count(user_id):
    with DB() as db:
        db.cur.execute("SELECT COUNT(*) FROM completed_tasks WHERE user_id=?", (user_id,))
        return db.cur.fetchone()[0]

def get_users_count():
    with DB() as db:
        db.cur.execute("SELECT COUNT(*) FROM users")
        return db.cur.fetchone()[0]

def get_total_completions():
    with DB() as db:
        db.cur.execute("SELECT COUNT(*) FROM completed_tasks")
        return db.cur.fetchone()[0]

def create_withdrawal(user_id, amount, nickname):
    with DB() as db:
        db.cur.execute("INSERT INTO pending_withdrawals (user_id, amount, nickname) VALUES (?,?,?)", (user_id, amount, nickname))
        db.cur.execute("UPDATE users SET balance = balance - ? WHERE user_id=?", (amount, user_id))
        db.commit()

def get_pending_withdrawals():
    with DB() as db:
        db.cur.execute("SELECT id, user_id, amount, nickname, status FROM pending_withdrawals WHERE status='pending'")
        return db.cur.fetchall()

def approve_withdrawal(w_id):
    with DB() as db:
        db.cur.execute("UPDATE pending_withdrawals SET status='approved' WHERE id=?", (w_id,))
        db.commit()

def reject_withdrawal(w_id):
    with DB() as db:
        db.cur.execute("SELECT user_id, amount FROM pending_withdrawals WHERE id=?", (w_id,))
        row = db.cur.fetchone()
        if row:
            db.cur.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (row[1], row[0]))
        db.cur.execute("UPDATE pending_withdrawals SET status='rejected' WHERE id=?", (w_id,))
        db.commit()

# ---------- КЛАВИАТУРЫ ----------
def main_menu_keyboard():
    return ReplyKeyboardMarkup([
        [KeyboardButton("📋 Задания"), KeyboardButton("👤 Профиль")],
        [KeyboardButton("💸 Вывод"), KeyboardButton("🔗 Реф программа")]
    ], resize_keyboard=True)

def admin_panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Создать задание", callback_data="admin_new_task")],
        [InlineKeyboardButton("📋 Список заданий", callback_data="admin_list_tasks")],
        [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton("📢 Рассылка", callback_data="admin_broadcast")],
        [InlineKeyboardButton("👥 Пользователи", callback_data="admin_users")],
        [InlineKeyboardButton("💸 Заявки на вывод", callback_data="admin_withdrawals")],
        [InlineKeyboardButton("❌ Закрыть", callback_data="admin_close")]
    ])

# ---------- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ----------
async def send_captcha(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int):
    a = random.randint(1, 10)
    b = random.randint(1, 10)
    op = random.choice(['+', '-'])
    if op == '+':
        answer = a + b
        text = f"{a} + {b}"
    else:
        if a < b:
            a, b = b, a
        answer = a - b
        text = f"{a} - {b}"
    context.user_data['state'] = 'captcha'
    context.user_data['captcha_answer'] = str(answer)
    await update.message.reply_text(f"🔐 Подтвердите, что вы не бот. Решите пример:\n{text} = ?")

async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🏠 Главное меню:", reply_markup=main_menu_keyboard())

async def show_tasks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tasks = get_tasks()
    if not tasks:
        await update.message.reply_text("Заданий пока нет.")
        return
    user_id = update.effective_user.id
    for task in tasks:
        task_id, text, reward = task
        completed = is_task_completed(user_id, task_id)
        if completed:
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Выполнено", callback_data="none")]])
        else:
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("Выполнить", callback_data=f"task_{task_id}")]])
        await update.message.reply_text(
            f"{text}\n\n💰 Награда: {reward} монет",
            parse_mode='HTML',
            reply_markup=keyboard
        )

async def show_profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_data = get_user(user.id)
    if not user_data:
        await update.message.reply_text("Пользователь не найден. Нажмите /start")
        return
    balance = user_data[3]
    bot_username = (await context.bot.get_me()).username
    ref_link = f"https://t.me/{bot_username}?start=ref{user.id}"
    completed_count = get_completed_tasks_count(user.id)
    text = (f"👤 Профиль\n"
            f"ID: {user.id}\n"
            f"Баланс: {balance} монет\n"
            f"Выполнено заданий: {completed_count}\n"
            f"Реферальная ссылка:\n{ref_link}")
    await update.message.reply_text(text, disable_web_page_preview=True)

async def show_referral(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    bot_username = (await context.bot.get_me()).username
    ref_link = f"https://t.me/{bot_username}?start=ref{user.id}"
    with DB() as db:
        db.cur.execute("SELECT COUNT(*) FROM users WHERE referrer_id=?", (user.id,))
        count = db.cur.fetchone()[0]
    text = f"🔗 Ваша реферальная ссылка:\n{ref_link}\nПриглашено: {count}\nЗа каждого приглашенного — 20000 монет."
    await update.message.reply_text(text, disable_web_page_preview=True)

# ---------- ОБРАБОТЧИКИ КОМАНД ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    args = context.args
    referrer_id = None

    if args and args[0].startswith('ref'):
        try:
            referrer_id = int(args[0][3:])
        except:
            pass

    # Регистрируем или получаем пользователя
    if not user_exists(user.id):
        add_user(user.id, user.username, user.first_name, referrer_id)
        if referrer_id and referrer_id != user.id:
            # Начисляем рефереру, если он существует и не забанен
            ref_user = get_user(referrer_id)
            if ref_user and ref_user[5] == 0:  # не забанен
                add_balance(referrer_id, 20000)
                try:
                    await context.bot.send_message(
                        chat_id=referrer_id,
                        text="🎉 По вашей реферальной ссылке зарегистрировался новый пользователь! Вам начислено 20000 монет."
                    )
                except Exception as e:
                    logger.warning(f"Не удалось уведомить реферера {referrer_id}: {e}")

    user_data = get_user(user.id)
    banned = user_data[5]
    if banned:
        await update.message.reply_text("⛔ Вы забанены и не можете использовать бота.")
        return

    # Админ сразу получает доступ без капчи
    if user.id == ADMIN_ID:
        set_captcha_passed(user.id)
        await show_main_menu(update, context)
        return

    captcha_passed = user_data[7]
    if not captcha_passed:
        await send_captcha(update, context, user.id)
    else:
        await show_main_menu(update, context)

async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("⛔ Нет доступа.")
        return
    await update.message.reply_text("🔧 Админ-панель:", reply_markup=admin_panel_keyboard())

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop('state', None)
    context.user_data.pop('captcha_answer', None)
    context.user_data.pop('task_text', None)
    context.user_data.pop('withdraw_nickname', None)
    await update.message.reply_text("❌ Действие отменено.")
    await show_main_menu(update, context)

# ---------- ОБРАБОТЧИК ТЕКСТОВЫХ СООБЩЕНИЙ ----------
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return

    # Получаем данные пользователя из БД
    user_data = get_user(user.id)
    if user_data is None:
        await start(update, context)
        return

    banned, muted, captcha_passed = user_data[5], user_data[6], user_data[7]

    if banned:
        await update.message.reply_text("⛔ Вы забанены.")
        return
    if muted:
        await update.message.reply_text("🔇 Вы замучены и не можете отправлять сообщения.")
        return

    state = context.user_data.get('state')

    # Капча
    if not captcha_passed or state == 'captcha':
        await handle_captcha(update, context)
        return

    # Обработка состояний
    if state == 'withdraw_nickname':
        context.user_data['withdraw_nickname'] = update.message.text.strip()
        context.user_data['state'] = 'withdraw_amount'
        await update.message.reply_text("💰 Введите сумму для вывода:")
        return

    if state == 'withdraw_amount':
        try:
            amount = int(update.message.text)
        except ValueError:
            await update.message.reply_text("❌ Введите целое число.")
            return
        if amount <= 0:
            await update.message.reply_text("Сумма должна быть положительной.")
            return
        user_id = user.id
        bal = get_user(user_id)[3]
        if amount > bal:
            await update.message.reply_text("❌ Недостаточно монет на балансе.")
            context.user_data.pop('state', None)
            return
        nickname = context.user_data.get('withdraw_nickname', '')
        create_withdrawal(user_id, amount, nickname)
        await update.message.reply_text(f"✅ Заявка на вывод {amount} монет создана. Ожидайте обработки.")
        await context.bot.send_message(
            ADMIN_ID,
            f"📤 Новая заявка на вывод:\nПользователь: @{user.username} ({user_id})\nНик: {nickname}\nСумма: {amount} монет"
        )
        context.user_data.pop('state', None)
        context.user_data.pop('withdraw_nickname', None)
        await show_main_menu(update, context)
        return

    if state == 'admin_task_text':
        # Админ вводит текст задания (HTML)
        context.user_data['task_text'] = update.message.text_html if update.message.text_html else update.message.text
        context.user_data['state'] = 'admin_task_reward'
        await update.message.reply_text("Введите награду (целое число):")
        return

    if state == 'admin_task_reward':
        try:
            reward = int(update.message.text)
        except ValueError:
            await update.message.reply_text("Введите целое число.")
            return
        text = context.user_data['task_text']
        add_task(text, reward)
        await update.message.reply_text("✅ Задание создано!")
        context.user_data.pop('state', None)
        context.user_data.pop('task_text', None)
        await show_main_menu(update, context)
        return

    if state == 'admin_ban_id':
        try:
            target_id = int(update.message.text)
        except ValueError:
            await update.message.reply_text("ID должен быть числом.")
            return
        ban_user(target_id)
        await update.message.reply_text(f"🔨 Пользователь {target_id} забанен.")
        context.user_data.pop('state', None)
        return

    if state == 'admin_unban_id':
        try:
            target_id = int(update.message.text)
        except ValueError:
            await update.message.reply_text("ID должен быть числом.")
            return
        unban_user(target_id)
        await update.message.reply_text(f"🔓 Пользователь {target_id} разбанен.")
        context.user_data.pop('state', None)
        return

    if state == 'admin_mute_id':
        try:
            target_id = int(update.message.text)
        except ValueError:
            await update.message.reply_text("ID должен быть числом.")
            return
        mute_user(target_id)
        await update.message.reply_text(f"🔇 Пользователь {target_id} замучен.")
        context.user_data.pop('state', None)
        return

    if state == 'admin_unmute_id':
        try:
            target_id = int(update.message.text)
        except ValueError:
            await update.message.reply_text("ID должен быть числом.")
            return
        unmute_user(target_id)
        await update.message.reply_text(f"🔊 Пользователь {target_id} размучен.")
        context.user_data.pop('state', None)
        return

    if state == 'broadcast_message':
        text = update.message.text_html if update.message.text_html else update.message.text
        users = get_all_users()
        success = 0
        await update.message.reply_text("📢 Рассылка начата...")
        for u in users:
            uid = u[0]
            try:
                await context.bot.send_message(chat_id=uid, text=text, parse_mode='HTML')
                success += 1
            except Exception as e:
                logger.warning(f"Ошибка отправки пользователю {uid}: {e}")
            await asyncio.sleep(0.05)  # ограничение по частоте
        await update.message.reply_text(f"✅ Рассылка завершена. Отправлено: {success}/{len(users)}")
        context.user_data.pop('state', None)
        return

    # Главное меню (кнопки)
    text = update.message.text
    if text == "📋 Задания":
        await show_tasks(update, context)
    elif text == "👤 Профиль":
        await show_profile(update, context)
    elif text == "💸 Вывод":
        context.user_data['state'] = 'withdraw_nickname'
        await update.message.reply_text("💸 Введите ваш ник на сервере Phoenix-pe.ru:")
    elif text == "🔗 Реф программа":
        await show_referral(update, context)
    else:
        await update.message.reply_text("Используйте кнопки меню.")

async def handle_captcha(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    answer = context.user_data.get('captcha_answer')
    if not answer:
        await send_captcha(update, context, user.id)
        return
    if update.message.text.strip() == answer:
        set_captcha_passed(user.id)
        context.user_data.pop('state', None)
        context.user_data.pop('captcha_answer', None)
        await update.message.reply_text("✅ Капча пройдена!")
        await show_main_menu(update, context)
    else:
        await update.message.reply_text("❌ Неверно, попробуйте ещё раз.")
        await send_captcha(update, context, user.id)

# ---------- ОБРАБОТЧИК КОЛБЭКОВ ----------
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    user = query.from_user

    # Проверка регистрации и ограничений
    user_data = get_user(user.id)
    if user_data is None:
        await query.answer("Сначала нажмите /start", show_alert=True)
        return

    banned, muted, captcha_passed = user_data[5], user_data[6], user_data[7]
    if user.id != ADMIN_ID:
        if banned:
            await query.answer("Вы забанены.", show_alert=True)
            return
        if muted:
            await query.answer("Вы замучены.", show_alert=True)
            return
        if not captcha_passed:
            await query.answer("Сначала пройдите капчу.", show_alert=True)
            return

    await query.answer()

    # Выполнение задания
    if data.startswith("task_"):
        task_id = int(data.split("_")[1])
        if is_task_completed(user.id, task_id):
            await query.answer("Вы уже выполнили это задание.")
            return
        task = None
        with DB() as db:
            db.cur.execute("SELECT reward FROM tasks WHERE task_id=?", (task_id,))
            task = db.cur.fetchone()
        if not task:
            await query.answer("Задание не найдено.")
            return
        reward = task[0]
        complete_task(user.id, task_id, reward)
        await query.edit_message_reply_markup(
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Выполнено", callback_data="none")]])
        )
        await query.message.reply_text(f"🎉 Задание выполнено! Вы получили {reward} монет.")
        return

    # Админ-панель (только для ADMIN_ID)
    if user.id != ADMIN_ID:
        await query.answer("Нет доступа.")
        return

    if data == "admin_new_task":
        context.user_data['state'] = 'admin_task_text'
        await query.edit_message_text("Введите текст задания (можно с HTML-форматированием):")
    elif data == "admin_list_tasks":
        tasks = get_tasks()
        if not tasks:
            await query.edit_message_text("Заданий нет.")
            return
        keyboard = [
            [InlineKeyboardButton(f"🗑 Удалить задание {t[0]}", callback_data=f"delete_task_{t[0]}")]
            for t in tasks
        ]
        keyboard.append([InlineKeyboardButton("« Назад", callback_data="admin_back")])
        await query.edit_message_text("📋 Список заданий:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif data.startswith("delete_task_"):
        task_id = int(data.split("_")[2])
        delete_task(task_id)
        await query.answer("Задание удалено.")
        # обновим список
        await admin_cmd(update, context)  # перерисуем админ-меню (через callback)
        await query.edit_message_text("🔧 Админ-панель:", reply_markup=admin_panel_keyboard())
    elif data == "admin_stats":
        users_count = get_users_count()
        tasks_count = len(get_tasks())
        completions = get_total_completions()
        await query.edit_message_text(
            f"📊 Статистика:\n👥 Пользователей: {users_count}\n📋 Заданий: {tasks_count}\n✅ Выполнений: {completions}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Назад", callback_data="admin_back")]])
        )
    elif data == "admin_broadcast":
        context.user_data['state'] = 'broadcast_message'
        await query.edit_message_text("Введите текст рассылки (HTML):")
    elif data == "admin_users":
        keyboard = [
            [InlineKeyboardButton("🔨 Забанить", callback_data="admin_ban")],
            [InlineKeyboardButton("🔓 Разбанить", callback_data="admin_unban")],
            [InlineKeyboardButton("🔇 Замутить", callback_data="admin_mute")],
            [InlineKeyboardButton("🔊 Размутить", callback_data="admin_unmute")],
            [InlineKeyboardButton("« Назад", callback_data="admin_back")]
        ]
        await query.edit_message_text("👥 Управление пользователями:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif data in ("admin_ban", "admin_unban", "admin_mute", "admin_unmute"):
        action = data
        context.user_data['state'] = action + "_id"
        await query.edit_message_text("Введите ID пользователя:")
    elif data == "admin_withdrawals":
        withdrawals = get_pending_withdrawals()
        if not withdrawals:
            await query.edit_message_text("Нет заявок на вывод.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Назад", callback_data="admin_back")]]))
            return
        keyboard = []
        for w in withdrawals:
            w_id, uid, amount, nickname, _ = w
            keyboard.append([
                InlineKeyboardButton(f"{nickname} - {amount} 💎", callback_data=f"approve_withdraw_{w_id}"),
                InlineKeyboardButton("❌", callback_data=f"reject_withdraw_{w_id}")
            ])
        keyboard.append([InlineKeyboardButton("« Назад", callback_data="admin_back")])
        await query.edit_message_text("Заявки на вывод:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif data.startswith("approve_withdraw_"):
        w_id = int(data.split("_")[2])
        approve_withdrawal(w_id)
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text("✅ Вывод подтверждён.")
    elif data.startswith("reject_withdraw_"):
        w_id = int(data.split("_")[2])
        reject_withdrawal(w_id)
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text("❌ Вывод отклонён, средства возвращены.")
    elif data == "admin_back":
        await query.edit_message_text("🔧 Админ-панель:", reply_markup=admin_panel_keyboard())
    elif data == "admin_close":
        try:
            await query.message.delete()
        except:
            pass
    elif data == "none":
        pass

# ---------- ЗАПУСК ----------
def main():
    init_db()
    application = Application.builder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("admin", admin_cmd))
    application.add_handler(CommandHandler("cancel", cancel))
    application.add_handler(CallbackQueryHandler(callback_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))

    logger.info("Бот запущен...")
    application.run_polling()

if __name__ == "__main__":
    main()