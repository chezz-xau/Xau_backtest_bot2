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

# Simpan status sesi aktif & sejarah trade sementara mengikut user_id
user_sessions = {}
user_records = {}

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
    kb.row(KeyboardButton("Laporan"), KeyboardButton("Reset / Batal"))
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


def outcome_inline_keyboard():
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("✅ PROFIT", callback_data="res_PROFIT"),
        InlineKeyboardButton("❌ LOSS", callback_data="res_LOSS"),
    )
    return markup


def build_report_text(user_id):
    records = user_records.get(user_id, [])
    total = len(records)
    profit_count = sum(1 for r in records if r.get("outcome") == "PROFIT")
    loss_count = sum(1 for r in records if r.get("outcome") == "LOSS")
    win_rate = (profit_count / total * 100) if total > 0 else 0.0

    lines = [
        "📈 *Laporan Backtest XAUUSD*",
        f"• *Jumlah Trade:* {total}",
        f"• *Profit:* {profit_count}",
        f"• *Loss:* {loss_count}",
        f"• *Win Rate:* {win_rate:.1f}%",
    ]

    if records:
        lines.append("\n🗂️ *5 Rekod Terakhir:*")
        for idx, r in enumerate(records[-5:], start=max(1, total - 4)):
            badge = "✅" if r.get("outcome") == "PROFIT" else "❌"
            lines.append(
                f"{idx}. {badge} *{r.get('outcome')}* | `{r.get('date', '-')}` | {r.get('route')} ({r.get('timeframe')}) "
                f"| E: `{r.get('entry')}` | SL: `{r.get('sl')}` | TP/Nota: `{r.get('tp')}`"
            )
    else:
        lines.append("\n_Belum ada trade direkodkan dalam sesi ini._")

    return "\n".join(lines)


@bot.message_handler(commands=["start"])
def handle_start(message):
    user_id = message.from_user.id
    user_sessions[user_id] = {"step": "idle"}
    user_records.setdefault(user_id, [])
    text = (
        "📊 *XAUUSD Backtest Bot*\n\n"
        "Pilih arah & laluan *setup* untuk mula merekod *backtest*:\n"
        "• *H1 -> M5* (`BUY` / `SELL`)\n"
        "• *H1 -> M3* (`BUY` / `SELL`)\n\n"
        "Tekan *Laporan* bila-bila masa untuk lihat jumlah *Profit* dan *Loss*."
    )
    bot.send_message(message.chat.id, text, parse_mode="Markdown", reply_markup=main_menu_keyboard())


@bot.message_handler(func=lambda m: m.text == "Laporan")
def handle_report(message):
    user_id = message.from_user.id
    report_text = build_report_text(user_id)
    bot.send_message(message.chat.id, report_text, parse_mode="Markdown", reply_markup=main_menu_keyboard())


@bot.message_handler(func=lambda m: m.text == "Reset / Batal")
def handle_reset(message):
    user_id = message.from_user.id
    user_sessions[user_id] = {"step": "idle"}
    bot.send_message(
        message.chat.id,
        "♻️ Sesi input semasa telah di-reset. Rekod *Laporan* anda masih disimpan selagi servis aktif.",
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
    session["step"] = "awaiting_date"
    user_sessions[user_id] = session

    bot.answer_callback_query(call.id, text=f"Timeframe {tf} dipilih")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=(
            f"📌 *Setup:* {session.get('route')}\n"
            f"🕒 *Timeframe:* {tf}\n\n"
            "Masukkan *Tarikh (Date)* *backtest* (contoh: `2026-05-14` atau `14/05/2026`):"
        ),
        parse_mode="Markdown",
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("res_"))
def handle_outcome_callback(call):
    user_id = call.from_user.id
    outcome = call.data.replace("res_", "")
    session = user_sessions.get(user_id, {})

    if session.get("step") != "awaiting_outcome":
        bot.answer_callback_query(call.id, text="Tiada trade menunggu keputusan")
        return

    record = {
        "route": session.get("route", "-"),
        "direction": session.get("direction", "-"),
        "timeframe": session.get("timeframe", "-"),
        "date": session.get("date", "-"),
        "entry": session.get("entry", "-"),
        "sl": session.get("sl", "-"),
        "tp": session.get("tp", "-"),
        "outcome": outcome,
    }
    user_records.setdefault(user_id, []).append(record)
    user_sessions[user_id] = {"step": "idle"}

    badge = "✅ PROFIT" if outcome == "PROFIT" else "❌ LOSS"
    bot.answer_callback_query(call.id, text=f"Direkod sebagai {outcome}")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=(
            "📝 *Rekod Backtest Disimpan*\n"
            f"• *Keputusan:* *{badge}*\n"
            f"• *Date:* `{record['date']}`\n"
            f"• *Setup:* {record['route']}\n"
            f"• *Timeframe:* {record['timeframe']}\n"
            f"• *Entry:* `{record['entry']}`\n"
            f"• *SL:* `{record['sl']}`\n"
            f"• *TP / Nota:* `{record['tp']}`\n\n"
            "Tekan *Laporan* untuk semak jumlah *Profit* & *Loss*."
        ),
        parse_mode="Markdown",
    )


@bot.message_handler(func=lambda m: True)
def handle_flow_inputs(message):
    user_id = message.from_user.id
    session = user_sessions.get(user_id, {"step": "idle"})
    step = session.get("step")
    raw_text = (message.text or "").strip()

    if step == "awaiting_date":
        session["date"] = raw_text
        session["step"] = "awaiting_entry"
        user_sessions[user_id] = session
        bot.send_message(
            message.chat.id,
            f"✅ Date: `{raw_text}`\nSekarang masukkan *harga Entry* XAUUSD (contoh: `3700.17`):",
            parse_mode="Markdown",
        )
    elif step == "awaiting_entry":
        session["entry"] = raw_text
        session["step"] = "awaiting_sl"
        user_sessions[user_id] = session
        bot.send_message(
            message.chat.id,
            f"✅ Entry: `{raw_text}`\nSekarang masukkan *Stop Loss (SL)* atau catatan cutloss (contoh: `CL` atau `2645.00`):",
            parse_mode="Markdown",
        )
    elif step == "awaiting_sl":
        session["sl"] = raw_text
        session["step"] = "awaiting_tp"
        user_sessions[user_id] = session
        bot.send_message(
            message.chat.id,
            f"✅ SL: `{raw_text}`\nSekarang masukkan *Take Profit (TP)* atau catatan (contoh: `3695.17` atau `TP1 hit`):",
            parse_mode="Markdown",
        )
    elif step == "awaiting_tp":
        session["tp"] = raw_text
        session["step"] = "awaiting_outcome"
        user_sessions[user_id] = session
        bot.send_message(
            message.chat.id,
            f"✅ TP / Nota: `{raw_text}`\nPilih keputusan *trade* ini:",
            parse_mode="Markdown",
            reply_markup=outcome_inline_keyboard(),
        )
    else:
        bot.send_message(
            message.chat.id,
            "Guna butang *setup* atau *Laporan* di bawah, atau hantar `/start`.",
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
