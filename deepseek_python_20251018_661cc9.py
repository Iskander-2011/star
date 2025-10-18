import os
import logging
import sqlite3
import random
import asyncio
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, filters,
    CallbackContext, CallbackQueryHandler, ConversationHandler
)

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Токен бота из переменных окружения Railway
BOT_TOKEN = os.environ.get('BOT_TOKEN')

# Проверка токена
if not BOT_TOKEN:
    logger.error("❌ BOT_TOKEN не установлен! Добавьте его в переменные окружения Railway.")
    exit(1)

# Уровни прав
ROLES = {
    1: "👤 Пользователь",
    2: "🛡️ Мл. Администратор", 
    3: "⚡ Ст. Администратор",
    4: "🌟 ЗГА",
    5: "👑 Главный Администратор"
}

# Состояния для ConversationHandler
GUESS_NUMBER = 1

# ========== БАЗОВЫЕ ФУНКЦИИ ==========

def init_db():
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    # Таблица пользователей
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            nickname TEXT,
            balance INTEGER DEFAULT 100,
            reputation INTEGER DEFAULT 0,
            role INTEGER DEFAULT 1,
            warns INTEGER DEFAULT 0,
            muted_until DATETIME NULL,
            last_bonus DATETIME NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Таблица почасового бонуса
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS hourly_bonus (
            user_id INTEGER PRIMARY KEY,
            last_hourly DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
    ''')
    
    # Таблица дуэлей
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS duels (
            duel_id INTEGER PRIMARY KEY AUTOINCREMENT,
            challenger_id INTEGER,
            target_id INTEGER,
            bet_amount INTEGER,
            status TEXT DEFAULT 'pending',
            winner_id INTEGER NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (challenger_id) REFERENCES users (user_id),
            FOREIGN KEY (target_id) REFERENCES users (user_id)
        )
    ''')
    
    # Таблица статистики дуэлей
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS duel_stats (
            user_id INTEGER PRIMARY KEY,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            total_earned INTEGER DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
    ''')
    
    # Таблица магазина
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS shop_items (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            price INTEGER,
            description TEXT
        )
    ''')
    
    # Добавляем базовые товары
    cursor.execute('''
        INSERT OR IGNORE INTO shop_items (name, price, description) VALUES
        ('🎨 Цветной ник', 500, 'Ваш ник будет выделяться цветом'),
        ('🌟 Премиум статус', 1000, 'Особый статус в профиле'),
        ('🎁 Тайный сундук', 300, 'Случайный бонус от 100 до 1000 монет'),
        ('🛡️ Защита от варнов', 800, 'Один варн будет автоматически снят')
    ''')
    
    conn.commit()
    conn.close()
    logger.info("✅ База данных инициализирована")

def get_user_info(user_id):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    cursor.execute(
        '''SELECT username, first_name, nickname, balance, role, reputation, warns
           FROM users WHERE user_id = ?''',
        (user_id,)
    )
    result = cursor.fetchone()
    conn.close()
    
    if result:
        return {
            'username': result[0],
            'first_name': result[1],
            'nickname': result[2],
            'balance': result[3],
            'role': result[4],
            'reputation': result[5],
            'warns': result[6]
        }
    return None

def update_user_balance(user_id, amount):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute(
        'UPDATE users SET balance = balance + ? WHERE user_id = ?',
        (amount, user_id)
    )
    conn.commit()
    conn.close()

def get_duel_stats(user_id):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    cursor.execute(
        '''SELECT wins, losses, total_earned FROM duel_stats WHERE user_id = ?''',
        (user_id,)
    )
    result = cursor.fetchone()
    
    if not result:
        cursor.execute('INSERT INTO duel_stats (user_id) VALUES (?)', (user_id,))
        conn.commit()
        return {'wins': 0, 'losses': 0, 'total_earned': 0}
    
    conn.close()
    return {'wins': result[0], 'losses': result[1], 'total_earned': result[2]}

def update_duel_stats(user_id, won=False, earned=0):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    if won:
        cursor.execute(
            'UPDATE duel_stats SET wins = wins + 1, total_earned = total_earned + ? WHERE user_id = ?',
            (earned, user_id)
        )
    else:
        cursor.execute(
            'UPDATE duel_stats SET losses = losses + 1 WHERE user_id = ?',
            (user_id,)
        )
    
    conn.commit()
    conn.close()

async def check_hourly_bonus(user_id: int):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT last_hourly FROM hourly_bonus WHERE user_id = ?', (user_id,))
    result = cursor.fetchone()
    
    now = datetime.now()
    
    if result:
        last_bonus = datetime.fromisoformat(result[0])
        time_diff = now - last_bonus
        
        if time_diff.total_seconds() >= 3600:
            cursor.execute('UPDATE users SET balance = balance + 10 WHERE user_id = ?', (user_id,))
            cursor.execute('UPDATE hourly_bonus SET last_hourly = ? WHERE user_id = ?', (now.isoformat(), user_id))
            conn.commit()
            conn.close()
            return True, 10
        else:
            conn.close()
            remaining = 3600 - time_diff.total_seconds()
            return False, remaining
    else:
        cursor.execute('INSERT INTO hourly_bonus (user_id, last_hourly) VALUES (?, ?)', (user_id, now.isoformat()))
        cursor.execute('UPDATE users SET balance = balance + 10 WHERE user_id = ?', (user_id,))
        conn.commit()
        conn.close()
        return True, 10

def require_role(min_role_level):
    def decorator(func):
        async def wrapper(update: Update, context: CallbackContext):
            user_id = update.effective_user.id
            user_info = get_user_info(user_id)
            
            if user_info and user_info['role'] >= min_role_level:
                return await func(update, context)
            else:
                role_name = ROLES.get(min_role_level, "Неизвестно")
                await update.message.reply_text(f"❌ Недостаточно прав! Требуется: {role_name}")
                return
        return wrapper
    return decorator

# ========== ОСНОВНЫЕ КОМАНДЫ ==========

async def start(update: Update, context: CallbackContext):
    user = update.effective_user
    user_id = user.id
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO users (user_id, username, first_name) VALUES (?, ?, ?)', 
                   (user_id, user.username, user.first_name))
    cursor.execute('INSERT OR IGNORE INTO hourly_bonus (user_id) VALUES (?)', (user_id,))
    cursor.execute('INSERT OR IGNORE INTO duel_stats (user_id) VALUES (?)', (user_id,))
    conn.commit()
    conn.close()
    
    await update.message.reply_text(
        f"👋 Привет, {user.first_name}!\n"
        "Используй /help для списка команд\n"
        "💫 Каждый час ты получаешь 10 монет!\n"
        "⚔️ Используй /duel для вызова на дуэль!"
    )

async def help_command(update: Update, context: CallbackContext):
    help_text = """
⭐️ **ОСНОВНЫЕ КОМАНДЫ:**
/start - Начало работы
/help - Список команд
/stats - Ваша статистика
/id - Информация о пользователе
/balance - Баланс монет
/bonus - Ежедневный бонус (100 монет)
/transfer @user сумма - Передать монетки
/rep @user +/- - Репутация пользователя
/shop - Магазин
/top - Топ пользователей

⚔️ **СИСТЕМА ДУЭЛЕЙ:**
/duel @user ставка - Вызвать на дуэль
/duelstats - Статистика дуэлей
/dueltop - Топ дуэлянтов

🎮 **ИГРЫ:**
/rps - Камень-ножницы-бумага
/guess - Угадать число

🛡️ **МОДЕРАЦИЯ:**
/warn - Выдать предупреждение
/mute - Заглушить пользователя
/kick - Исключить пользователя
/ban - Заблокировать пользователя
/staff - Список администраторов
/setaccess @user уровень - Назначить права

💫 **СИСТЕМА БОНУСОВ:**
- 10 монет каждый час
- 100 монет ежедневно (/bonus)

👑 **УРОВНИ ПРАВ:**
1 - 👤 Пользователь
2 - 🛡️ Мл. Администратор
3 - ⚡ Ст. Администратор  
4 - 🌟 ЗГА
5 - 👑 Главный Администратор
    """
    await update.message.reply_text(help_text)

async def stats(update: Update, context: CallbackContext):
    user = update.effective_user
    user_id = user.id
    
    bonus_given, bonus_info = await check_hourly_bonus(user_id)
    user_info = get_user_info(user_id)
    duel_stats = get_duel_stats(user_id)
    
    if not user_info:
        await update.message.reply_text("❌ Пользователь не найден!")
        return
    
    nickname = user_info['nickname'] or user_info['first_name']
    username = f"@{user_info['username']}" if user_info['username'] else "Не установлен"
    balance = user_info['balance']
    role_level = user_info['role']
    role_name = ROLES.get(role_level, "Неизвестно")
    reputation = user_info['reputation']
    warns = user_info['warns']
    
    total_duels = duel_stats['wins'] + duel_stats['losses']
    win_rate = (duel_stats['wins'] / total_duels * 100) if total_duels > 0 else 0
    
    bonus_message = f"\n🎁 Получен почасовой бонус: +{bonus_info} монет!" if bonus_given else f"\n⏳ До следующего бонуса: {int(bonus_info // 60)} минут"
    
    stats_text = (
        f"📊 **СТАТИСТИКА**\n"
        f"👤 Имя: {nickname}\n"
        f"🔹 Юзернейм: {username}\n"
        f"💰 Баланс: {balance} монет\n"
        f"🎯 Уровень прав: {role_level} ({role_name})\n"
        f"⭐ Репутация: {reputation}\n"
        f"⚠️ Предупреждения: {warns}/3\n"
        f"⚔️ Дуэли: {duel_stats['wins']}🏆/{duel_stats['losses']}💀 ({win_rate:.1f}%)"
        f"{bonus_message}"
    )
    
    await update.message.reply_text(stats_text)

async def user_id(update: Update, context: CallbackContext):
    user = update.effective_user
    chat = update.effective_chat
    
    await update.message.reply_text(
        f"👤 **ИНФОРМАЦИЯ:**\n"
        f"ID пользователя: `{user.id}`\n"
        f"ID чата: `{chat.id}`\n"
        f"Имя: {user.first_name}\n"
        f"Юзернейм: @{user.username}" if user.username else "Юзернейм: не установлен"
    )

async def balance(update: Update, context: CallbackContext):
    user_id = update.effective_user.id
    await check_hourly_bonus(user_id)
    
    user_info = get_user_info(user_id)
    if user_info:
        await update.message.reply_text(f"💰 Ваш баланс: {user_info['balance']} монет")
    else:
        await update.message.reply_text("❌ Пользователь не найден!")

async def bonus(update: Update, context: CallbackContext):
    user_id = update.effective_user.id
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT last_bonus FROM users WHERE user_id = ?', (user_id,))
    result = cursor.fetchone()
    
    now = datetime.now()
    bonus_given = False
    
    if result and result[0]:
        last_bonus = datetime.fromisoformat(result[0])
        if (now - last_bonus).total_seconds() >= 86400:
            cursor.execute('UPDATE users SET balance = balance + 100, last_bonus = ? WHERE user_id = ?', (now.isoformat(), user_id))
            bonus_given = True
    else:
        cursor.execute('UPDATE users SET balance = balance + 100, last_bonus = ? WHERE user_id = ?', (now.isoformat(), user_id))
        bonus_given = True
    
    conn.commit()
    conn.close()
    
    if bonus_given:
        await update.message.reply_text("🎁 Вы получили ежедневный бонус: 100 монет!")
    else:
        await update.message.reply_text("❌ Вы уже получали бонус сегодня. Приходите завтра!")

# ========== КОМАНДЫ С @USERNAME ==========

def parse_username_argument(args):
    if not args or not args[0].startswith('@'):
        return None, "❌ Укажите пользователя через @username"
    return args[0][1:], None

async def find_user_by_username(username):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT user_id, first_name, nickname FROM users WHERE username = ?', (username,))
    result = cursor.fetchone()
    conn.close()
    
    if not result:
        return None, "❌ Пользователь не найден"
    
    user_id, first_name, nickname = result
    return {'user_id': user_id, 'name': nickname or first_name, 'username': username}, None

async def transfer(update: Update, context: CallbackContext):
    if len(context.args) < 2:
        await update.message.reply_text("Использование: /transfer @username сумма\nПример: /transfer @username 50")
        return
    
    username, error = parse_username_argument(context.args)
    if error:
        await update.message.reply_text(error)
        return
    
    try:
        amount = int(context.args[1])
    except ValueError:
        await update.message.reply_text("❌ Сумма должна быть числом!")
        return
    
    if amount <= 0:
        await update.message.reply_text("❌ Сумма должна быть положительной!")
        return
    
    sender_id = update.effective_user.id
    sender_info = get_user_info(sender_id)
    
    if not sender_info or sender_info['balance'] < amount:
        await update.message.reply_text("❌ Недостаточно монет для перевода!")
        return
    
    receiver_data, error = await find_user_by_username(username)
    if error:
        await update.message.reply_text(error)
        return
    
    if sender_id == receiver_data['user_id']:
        await update.message.reply_text("❌ Нельзя переводить монеты самому себе!")
        return
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET balance = balance - ? WHERE user_id = ?', (amount, sender_id))
    cursor.execute('UPDATE users SET balance = balance + ? WHERE user_id = ?', (amount, receiver_data['user_id']))
    conn.commit()
    conn.close()
    
    sender_name = sender_info['nickname'] or sender_info['first_name']
    await update.message.reply_text(f"✅ {sender_name} перевел {amount} монет пользователю {receiver_data['name']}")

async def duel_command(update: Update, context: CallbackContext):
    if len(context.args) < 2:
        await update.message.reply_text("Использование: /duel @username ставка\nПример: /duel @username 50")
        return
    
    challenger_id = update.effective_user.id
    challenger_info = get_user_info(challenger_id)
    
    username, error = parse_username_argument(context.args)
    if error:
        await update.message.reply_text(error)
        return
    
    try:
        bet_amount = int(context.args[1])
    except ValueError:
        await update.message.reply_text("❌ Ставка должна быть числом!")
        return
    
    if bet_amount <= 0:
        await update.message.reply_text("❌ Ставка должна быть положительной!")
        return
    
    if challenger_info['balance'] < bet_amount:
        await update.message.reply_text("❌ Недостаточно монет для ставки!")
        return
    
    target_data, error = await find_user_by_username(username)
    if error:
        await update.message.reply_text(error)
        return
    
    if challenger_id == target_data['user_id']:
        await update.message.reply_text("❌ Нельзя вызвать самого себя на дуэль!")
        return
    
    target_info = get_user_info(target_data['user_id'])
    if target_info['balance'] < bet_amount:
        await update.message.reply_text("❌ У соперника недостаточно монет!")
        return
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('INSERT INTO duels (challenger_id, target_id, bet_amount) VALUES (?, ?, ?)', 
                   (challenger_id, target_data['user_id'], bet_amount))
    duel_id = cursor.lastrowid
    conn.commit()
    conn.close()
    
    challenger_name = challenger_info['nickname'] or challenger_info['first_name']
    
    keyboard = [[
        InlineKeyboardButton("✅ Принять", callback_data=f"duel_accept_{duel_id}"),
        InlineKeyboardButton("❌ Отклонить", callback_data=f"duel_decline_{duel_id}")
    ]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        f"⚔️ {challenger_name} вызывает {target_data['name']} на дуэль!\n💰 Ставка: {bet_amount} монет",
        reply_markup=reply_markup
    )

async def duel_accept_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    await query.answer()
    
    duel_id = int(query.data.split('_')[2])
    user_id = query.from_user.id
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT challenger_id, target_id, bet_amount FROM duels WHERE duel_id = ? AND status = "pending"', (duel_id,))
    result = cursor.fetchone()
    
    if not result:
        await query.edit_message_text("❌ Дуэль не найдена!")
        conn.close()
        return
    
    challenger_id, target_id, bet_amount = result
    
    if user_id != target_id:
        await query.answer("Этот вызов не для тебя!", show_alert=True)
        conn.close()
        return
    
    cursor.execute('SELECT balance FROM users WHERE user_id IN (?, ?)', (challenger_id, target_id))
    balances = cursor.fetchall()
    
    if balances[0][0] < bet_amount or balances[1][0] < bet_amount:
        await query.edit_message_text("❌ Недостаточно монет!")
        cursor.execute('UPDATE duels SET status = "cancelled" WHERE duel_id = ?', (duel_id,))
        conn.commit()
        conn.close()
        return
    
    cursor.execute('UPDATE users SET balance = balance - ? WHERE user_id IN (?, ?)', (bet_amount, challenger_id, target_id))
    
    winner_id = random.choice([challenger_id, target_id])
    win_amount = int(bet_amount * 2 * 0.9)
    cursor.execute('UPDATE users SET balance = balance + ? WHERE user_id = ?', (win_amount, winner_id))
    
    update_duel_stats(winner_id, won=True, earned=win_amount - bet_amount)
    update_duel_stats(challenger_id if winner_id == target_id else target_id, won=False)
    
    cursor.execute('UPDATE duels SET status = "completed", winner_id = ? WHERE duel_id = ?', (winner_id, duel_id))
    conn.commit()
    
    challenger_info = get_user_info(challenger_id)
    target_info = get_user_info(target_id)
    challenger_name = challenger_info['nickname'] or challenger_info['first_name']
    target_name = target_info['nickname'] or target_info['first_name']
    winner_name = challenger_name if winner_id == challenger_id else target_name
    
    conn.close()
    
    await query.edit_message_text(
        f"⚔️ **ДУЭЛЬ!** {challenger_name} vs {target_name}\n"
        f"💰 Ставка: {bet_amount} монет\n"
        f"🏆 Победитель: {winner_name}\n"
        f"🎁 Выигрыш: {win_amount} монет"
    )

async def duel_decline_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    await query.answer()
    
    duel_id = int(query.data.split('_')[2])
    user_id = query.from_user.id
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT target_id FROM duels WHERE duel_id = ? AND status = "pending"', (duel_id,))
    result = cursor.fetchone()
    
    if not result or user_id != result[0]:
        await query.answer("Ошибка!", show_alert=True)
        conn.close()
        return
    
    cursor.execute('UPDATE duels SET status = "declined" WHERE duel_id = ?', (duel_id,))
    conn.commit()
    conn.close()
    
    await query.edit_message_text("❌ Вызов отклонен")

async def duel_stats(update: Update, context: CallbackContext):
    user_id = update.effective_user.id
    user_info = get_user_info(user_id)
    stats = get_duel_stats(user_id)
    
    nickname = user_info['nickname'] or user_info['first_name']
    total_duels = stats['wins'] + stats['losses']
    win_rate = (stats['wins'] / total_duels * 100) if total_duels > 0 else 0
    
    await update.message.reply_text(
        f"⚔️ **СТАТИСТИКА ДУЭЛЕЙ**\n"
        f"👤 {nickname}\n"
        f"🏆 Побед: {stats['wins']}\n"
        f"💀 Поражений: {stats['losses']}\n"
        f"📊 Всего: {total_duels}\n"
        f"📈 Winrate: {win_rate:.1f}%\n"
        f"💰 Заработано: {stats['total_earned']} монет"
    )

async def duel_top(update: Update, context: CallbackContext):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('''
        SELECT u.first_name, u.nickname, ds.wins, ds.losses 
        FROM duel_stats ds
        JOIN users u ON ds.user_id = u.user_id
        WHERE ds.wins + ds.losses > 0
        ORDER BY ds.wins DESC
        LIMIT 10
    ''')
    top_duelers = cursor.fetchall()
    conn.close()
    
    if not top_duelers:
        await update.message.reply_text("🏆 Пока нет участников дуэлей!")
        return
    
    top_text = "🏆 **ТОП ДУЭЛЯНТОВ**\n\n"
    for i, (first_name, nickname, wins, losses) in enumerate(top_duelers, 1):
        name = nickname or first_name
        total = wins + losses
        win_rate = (wins / total * 100) if total > 0 else 0
        top_text += f"{i}. {name} - {wins} побед ({win_rate:.1f}%)\n"
    
    await update.message.reply_text(top_text)

# ========== МАГАЗИН И ИГРЫ ==========

async def shop(update: Update, context: CallbackContext):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM shop_items')
    items = cursor.fetchall()
    conn.close()
    
    shop_text = "🛒 **МАГАЗИН**\n\n"
    keyboard = []
    
    for item in items:
        item_id, name, price, description = item
        shop_text += f"{name} - {price} монет\n{description}\n\n"
        keyboard.append([InlineKeyboardButton(f"Купить {name}", callback_data=f"buy_{item_id}")])
    
    await update.message.reply_text(shop_text, reply_markup=InlineKeyboardMarkup(keyboard))

async def shop_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    await query.answer()
    
    item_id = int(query.data.split('_')[1])
    user_id = query.from_user.id
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM shop_items WHERE item_id = ?', (item_id,))
    item = cursor.fetchone()
    
    if not item:
        await query.edit_message_text("❌ Товар не найден!")
        conn.close()
        return
    
    item_id, name, price, description = item
    cursor.execute('SELECT balance FROM users WHERE user_id = ?', (user_id,))
    user_balance = cursor.fetchone()[0]
    
    if user_balance < price:
        await query.edit_message_text("❌ Недостаточно монет!")
        conn.close()
        return
    
    if name == "🎁 Тайный сундук":
        bonus = random.randint(100, 1000)
        cursor.execute('UPDATE users SET balance = balance + ? WHERE user_id = ?', (bonus - price, user_id))
        await query.edit_message_text(f"🎉 Вы получили {bonus} монет!")
    elif name == "🛡️ Защита от варнов":
        cursor.execute('UPDATE users SET balance = balance - ?, warns = GREATEST(0, warns - 1) WHERE user_id = ?', (price, user_id))
        await query.edit_message_text("🛡️ Один варн снят!")
    else:
        cursor.execute('UPDATE users SET balance = balance - ? WHERE user_id = ?', (price, user_id))
        await query.edit_message_text(f"✅ Куплено: {name}")
    
    conn.commit()
    conn.close()

async def rps_game(update: Update, context: CallbackContext):
    keyboard = [
        [InlineKeyboardButton("🪨 Камень", callback_data="rps_rock"),
         InlineKeyboardButton("📄 Бумага", callback_data="rps_paper"),
         InlineKeyboardButton("✂️ Ножницы", callback_data="rps_scissors")]
    ]
    await update.message.reply_text("Выберите ход:", reply_markup=InlineKeyboardMarkup(keyboard))

async def rps_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    await query.answer()
    
    user_choice = query.data.split('_')[1]
    bot_choice = random.choice(['rock', 'paper', 'scissors'])
    
    choices = {'rock': '🪨 Камень', 'paper': '📄 Бумага', 'scissors': '✂️ Ножницы'}
    win_conditions = {'rock': 'scissors', 'paper': 'rock', 'scissors': 'paper'}
    
    if user_choice == bot_choice:
        result = "🤝 Ничья!"
        reward = 0
    elif win_conditions[user_choice] == bot_choice:
        result = "🎉 Вы победили!"
        reward = random.randint(10, 30)
        update_user_balance(query.from_user.id, reward)
    else:
        result = "😔 Вы проиграли!"
        reward = 0
    
    result_text = f"{choices[user_choice]} vs {choices[bot_choice]}\n{result}"
    if reward > 0:
        result_text += f"\n🎁 +{reward} монет!"
    
    await query.edit_message_text(result_text)

async def guess_number(update: Update, context: CallbackContext):
    context.user_data['secret_number'] = random.randint(1, 10)
    context.user_data['guess_attempts'] = 3
    await update.message.reply_text("🎯 Угадай число от 1 до 10! У тебя 3 попытки.")
    return GUESS_NUMBER

async def handle_guess(update: Update, context: CallbackContext):
    try:
        user_guess = int(update.message.text)
    except ValueError:
        await update.message.reply_text("❌ Введите число!")
        return GUESS_NUMBER
    
    secret_number = context.user_data['secret_number']
    attempts = context.user_data['guess_attempts'] - 1
    context.user_data['guess_attempts'] = attempts
    
    if user_guess == secret_number:
        reward = random.randint(20, 50)
        update_user_balance(update.effective_user.id, reward)
        await update.message.reply_text(f"🎉 Правильно! Вы получаете {reward} монет!")
        return ConversationHandler.END
    elif attempts > 0:
        hint = "больше" if user_guess < secret_number else "меньше"
        await update.message.reply_text(f"❌ Не угадали! Число {hint}. Осталось попыток: {attempts}")
        return GUESS_NUMBER
    else:
        await update.message.reply_text(f"😔 Попытки кончились! Число было: {secret_number}")
        return ConversationHandler.END

# ========== МОДЕРАЦИЯ ==========

@require_role(2)
async def warn_user(update: Update, context: CallbackContext):
    if not context.args or not update.message.reply_to_message:
        await update.message.reply_text("Использование: Ответьте на сообщение с /warn [причина]")
        return
    
    target_user = update.message.reply_to_message.from_user
    reason = ' '.join(context.args)
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET warns = warns + 1 WHERE user_id = ?', (target_user.id,))
    cursor.execute('SELECT warns FROM users WHERE user_id = ?', (target_user.id,))
    warns_count = cursor.fetchone()[0]
    conn.commit()
    conn.close()
    
    await update.message.reply_text(f"⚠️ {target_user.first_name} получил предупреждение ({warns_count}/3)\nПричина: {reason}")

@require_role(2)
async def mute_user(update: Update, context: CallbackContext):
    if not context.args or not update.message.reply_to_message:
        await update.message.reply_text("Использование: Ответьте на сообщение с /mute [время в минутах]")
        return
    
    try:
        minutes = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ Укажите время числом!")
        return
    
    target_user = update.message.reply_to_message.from_user
    mute_until = datetime.now() + timedelta(minutes=minutes)
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET muted_until = ? WHERE user_id = ?', (mute_until.isoformat(), target_user.id))
    conn.commit()
    conn.close()
    
    await update.message.reply_text(f"🔇 {target_user.first_name} заглушен на {minutes} минут")

@require_role(3)
async def unmute_user(update: Update, context: CallbackContext):
    if not update.message.reply_to_message:
        await update.message.reply_text("Использование: Ответьте на сообщение с /unmute")
        return
    
    target_user = update.message.reply_to_message.from_user
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET muted_until = NULL WHERE user_id = ?', (target_user.id,))
    conn.commit()
    conn.close()
    
    await update.message.reply_text(f"🔊 {target_user.first_name} разглушен")

@require_role(2)
async def kick_user(update: Update, context: CallbackContext):
    if not update.message.reply_to_message:
        await update.message.reply_text("Использование: Ответьте на сообщение с /kick")
        return
    
    target_user = update.message.reply_to_message.from_user
    chat_id = update.effective_chat.id
    
    try:
        await context.bot.ban_chat_member(chat_id, target_user.id)
        await asyncio.sleep(1)
        await context.bot.unban_chat_member(chat_id, target_user.id)
        await update.message.reply_text(f"👢 {target_user.first_name} исключен")
    except Exception as e:
        await update.message.reply_text("❌ Ошибка при исключении")

@require_role(4)
async def ban_user(update: Update, context: CallbackContext):
    if not context.args or not update.message.reply_to_message:
        await update.message.reply_text("Использование: Ответьте на сообщение с /ban [причина]")
        return
    
    target_user = update.message.reply_to_message.from_user
    reason = ' '.join(context.args)
    chat_id = update.effective_chat.id
    
    try:
        await context.bot.ban_chat_member(chat_id, target_user.id)
        await update.message.reply_text(f"🚫 {target_user.first_name} заблокирован\nПричина: {reason}")
    except Exception as e:
        await update.message.reply_text("❌ Ошибка при блокировке")

async def staff(update: Update, context: CallbackContext):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT first_name, nickname, role FROM users WHERE role >= 2 ORDER BY role DESC')
    staff_members = cursor.fetchall()
    conn.close()
    
    if not staff_members:
        await update.message.reply_text("🛡️ Администраторы не назначены")
        return
    
    staff_text = "🛡️ **АДМИНИСТРАЦИЯ**\n\n"
    for first_name, nickname, role in staff_members:
        name = nickname or first_name
        staff_text += f"• {name} - {ROLES[role]}\n"
    
    await update.message.reply_text(staff_text)

@require_role(3)
async def set_access(update: Update, context: CallbackContext):
    if len(context.args) < 2:
        await update.message.reply_text("Использование: /setaccess @username уровень")
        return
    
    username, error = parse_username_argument(context.args)
    if error:
        await update.message.reply_text(error)
        return
    
    try:
        new_role = int(context.args[1])
    except ValueError:
        await update.message.reply_text("❌ Уровень должен быть числом от 1 до 5")
        return
    
    if new_role < 1 or new_role > 5:
        await update.message.reply_text("❌ Уровень должен быть от 1 до 5")
        return
    
    admin_id = update.effective_user.id
    admin_info = get_user_info(admin_id)
    
    if admin_info['role'] <= new_role:
        await update.message.reply_text("❌ Нельзя назначить уровень выше или равный своему")
        return
    
    target_data, error = await find_user_by_username(username)
    if error:
        await update.message.reply_text(error)
        return
    
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET role = ? WHERE user_id = ?', (new_role, target_data['user_id']))
    conn.commit()
    conn.close()
    
    await update.message.reply_text(f"✅ {target_data['name']} теперь {ROLES[new_role]}")

# ========== СИСТЕМНЫЕ ФУНКЦИИ ==========

async def hourly_bonus_job(context: CallbackContext):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT user_id FROM users')
    users = cursor.fetchall()
    
    now = datetime.now()
    for user_tuple in users:
        user_id = user_tuple[0]
        cursor.execute('SELECT last_hourly FROM hourly_bonus WHERE user_id = ?', (user_id,))
        result = cursor.fetchone()
        
        if result:
            last_bonus = datetime.fromisoformat(result[0])
            if (now - last_bonus).total_seconds() >= 3600:
                cursor.execute('UPDATE users SET balance = balance + 10 WHERE user_id = ?', (user_id,))
                cursor.execute('UPDATE hourly_bonus SET last_hourly = ? WHERE user_id = ?', (now.isoformat(), user_id))
    
    conn.commit()
    conn.close()

async def error_handler(update: Update, context: CallbackContext):
    logger.error("Exception:", exc_info=context.error)

# ========== ЗАПУСК БОТА ==========

def main():
    # Инициализация базы данных
    init_db()
    
    # Создание Application
    application = Application.builder().token(BOT_TOKEN).build()
    
    # Основные команды
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("stats", stats))
    application.add_handler(CommandHandler("id", user_id))
    application.add_handler(CommandHandler("balance", balance))
    application.add_handler(CommandHandler("bonus", bonus))
    application.add_handler(CommandHandler("transfer", transfer))
    application.add_handler(CommandHandler("duelstats", duel_stats))
    application.add_handler(CommandHandler("dueltop", duel_top))
    application.add_handler(CommandHandler("staff", staff))
    application.add_handler(CommandHandler("shop", shop))
    application.add_handler(CommandHandler("top", top))
    
    # Дуэли
    application.add_handler(CommandHandler("duel", duel_command))
    application.add_handler(CallbackQueryHandler(duel_accept_handler, pattern="^duel_accept_"))
    application.add_handler(CallbackQueryHandler(duel_decline_handler, pattern="^duel_decline_"))
    
    # Магазин
    application.add_handler(CallbackQueryHandler(shop_handler, pattern="^buy_"))
    
    # Игры
    application.add_handler(CommandHandler("rps", rps_game))
    application.add_handler(CallbackQueryHandler(rps_handler, pattern="^rps_"))
    
    guess_conv = ConversationHandler(
        entry_points=[CommandHandler('guess', guess_number)],
        states={GUESS_NUMBER: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_guess)]},
        fallbacks=[]
    )
    application.add_handler(guess_conv)
    
    # Модерация
    application.add_handler(CommandHandler("warn", warn_user))
    application.add_handler(CommandHandler("mute", mute_user))
    application.add_handler(CommandHandler("unmute", unmute_user))
    application.add_handler(CommandHandler("kick", kick_user))
    application.add_handler(CommandHandler("ban", ban_user))
    application.add_handler(CommandHandler("setaccess", set_access))
    
    application.add_error_handler(error_handler)
    
    job_queue = application.job_queue
    if job_queue:
        job_queue.run_repeating(hourly_bonus_job, interval=3600, first=10)
    
    logger.info("🤖 Бот запускается на Railway...")
    print("🚀 Бот запущен и работает на Railway!")
    
    # Запуск бота с обработкой ошибок для Railway
    try:
        application.run_polling()
    except Exception as e:
        logger.error(f"❌ Ошибка при запуске бота: {e}")
        # Перезапуск через 10 секунд
        asyncio.run(asyncio.sleep(10))
        main()

if __name__ == '__main__':
    main()