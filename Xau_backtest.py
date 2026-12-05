import os
import threading
from flask import Flask
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN tidak ditemui dalam Environment Variables!")

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

# Simpan status sesi backtest sementara mengikut user_id
user_sessions = {}

ROUTES = {
    "BUY (H1 -> M5)": "BUY",
    "SELL (H1 -> M5)": "SELL",
    "BUY (H1 -> M3)": "BUY",
    "SELL (H1 -> M3)": "SELL",
}


@app.route("/")
def home():
    return "XAUUSD Backtest Bot is running!", 200


def main_menu_keyboard():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton("BUY (H1 -> M5)"), KeyboardButton("SELL (H1 -> M5)"))
    kb.row(KeyboardButton("BUY (H1 -> M3)"), KeyboardButton("SELL (H1 -> M3)"))
    kb.row(KeyboardButton("Reset / Batal"))
    return kb


def timeframe_inline_keyboard():
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("H1", callback_data="tf_H1"),
        InlineKeyboardButton("M15", callback_data="tf_M15"),
    )
    markup.row(
        InlineKeyboardButton("M5", callback_data="tf_M5"),
        InlineKeyboardButton("M3", callback_data="tf_M3"),
        InlineKeyboardButton("M1", callback_data="tf_M1"),
    )
    return markup


@bot.message_handler(commands=["start"])
def handle_start(message):
    user_id = message.from_user.id
    user_sessions[user_id] = {"step": "idle"}
    text = (
        "📊 *XAUUSD Backtest Bot*\n\n"
        "Pilih arah & laluan *setup* untuk mula merekod *backtest*:\n"
        "• *H1 -> M5* (`BUY` / `SELL`)\n"
        "• *H1 -> M3* (`BUY` / `SELL`)"
    )
    bot.send_message(message.chat.id, text, parse_mode="Markdown", reply_markup=main_menu_keyboard())


@bot.message_handler(func=lambda m: m.text == "Reset / Batal")
def handle_reset(message):
    user_id = message.from_user.id
    user_sessions[user_id] = {"step": "idle"}
    bot.send_message(
        message.chat.id,
        "♻️ Sesi *backtest* telah di-reset. Pilih *setup* untuk mula semula.",
        parse_mode="Markdown",
        reply_markup=main_menu_keyboard(),
    )


@bot.message_handler(func=lambda m: m.text in ROUTES)
def handle_direction(message):
    user_id = message.from_user.id
    route_text = message.text
    direction = ROUTES[route_text]
    user_sessions[user_id] = {
        "step": "awaiting_tf",
        "direction": direction,
        "route": route_text,
    }
    bot.send_message(
        message.chat.id,
        f"Setup dipilih: *{route_text}*\nPilih *timeframe* rujukan yang sedang anda semak:",
        parse_mode="Markdown",
        reply_markup=timeframe_inline_keyboard(),
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("tf_"))
def handle_timeframe_callback(call):
    user_id = call.from_user.id
    tf = call.data.replace("tf_", "")
    session = user_sessions.get(user_id, {"step": "idle", "direction": "BUY", "route": "BUY (H1 -> M5)"})
    session["timeframe"] = tf
    session["step"] = "awaiting_entry"
    user_sessions[user_id] = session

    bot.answer_callback_query(call.id, text=f"Timeframe {tf} dipilih")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=(
            f"📌 *Setup:* {session.get('route')}\n"
            f"🕒 *Timeframe:* {tf}\n\n"
            "Masukkan *harga Entry* XAUUSD (contoh: `2650.50`):"
        ),
        parse_mode="Markdown",
    )


@bot.message_handler(func=lambda m: True)
def handle_flow_inputs(message):
    user_id = message.from_user.id
    session = user_sessions.get(user_id, {"step": "idle"})
    step = session.get("step")
    raw_text = (message.text or "").strip()

    if step == "awaiting_entry":
        session["entry"] = raw_text
        session["step"] = "awaiting_sl"
        user_sessions[user_id] = session
        bot.send_message(
            message.chat.id,
            f"✅ Entry: `{raw_text}`\nSekarang masukkan *Stop Loss (SL)* (contoh: `2645.00`):",
            parse_mode="Markdown",
        )
    elif step == "awaiting_sl":
        session["sl"] = raw_text
        session["step"] = "awaiting_tp"
        user_sessions[user_id] = session
        bot.send_message(
            message.chat.id,
            f"✅ SL: `{raw_text}`\nSekarang masukkan *Take Profit (TP)* atau catatan hasil (contoh: `2662.00` atau `TP1 hit`):",
            parse_mode="Markdown",
        )
    elif step == "awaiting_tp":
        session["tp"] = raw_text
        session["step"] = "idle"
        user_sessions[user_id] = session

        summary = (
            "📝 *Rekod Backtest XAUUSD*\n"
            f"• *Setup:* {session.get('route', '-')}\n"
            f"• *Timeframe:* {session.get('timeframe', '-')}\n"
            f"• *Entry:* `{session.get('entry', '-')}`\n"
            f"• *SL:* `{session.get('sl', '-')}`\n"
            f"• *TP / Nota:* `{session.get('tp', '-')}`\n\n"
            "Pilih *setup* di bawah untuk catat *backtest* seterusnya."
        )
        bot.send_message(message.chat.id, summary, parse_mode="Markdown", reply_markup=main_menu_keyboard())
    else:
        bot.send_message(
            message.chat.id,
            "Guna butang *setup* di bawah, atau hantar `/start`.",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(),
        )


def run_bot():
    bot.remove_webhook()
    bot.infinity_polling(none_stop=True, interval=0, timeout=20)


if __name__ == "__main__":
    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
