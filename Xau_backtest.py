import os
import threading
import psycopg2
from psycopg2.extras import RealDictCursor
from flask import Flask
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN tidak ditemui dalam Environment Variables!")
if not DATABASE_URL:
    raise ValueError("DATABASE_URL tidak ditemui dalam Environment Variables!")

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

# Simpan status input sementara sahaja (rekod trade disimpan dalam Neon)
user_sessions = {}

ROUTES = {
    "BUY (H1 -> M5)": "BUY",
    "SELL (H1 -> M5)": "SELL",
    "BUY (H1 -> M3)": "BUY",
    "SELL (H1 -> M3)": "SELL",
}


def get_conn():
    return psycopg2.connect(DATABASE_URL, sslmode="require")


def init_db():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS backtest_records (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    route VARCHAR(50) NOT NULL,
                    direction VARCHAR(10) NOT NULL,
                    timeframe VARCHAR(10) NOT NULL,
                    trade_date VARCHAR(50) NOT NULL,
                    entry VARCHAR(50) NOT NULL,
                    sl VARCHAR(50) NOT NULL,
                    tp VARCHAR(100) NOT NULL,
                    outcome VARCHAR(10) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
        conn.commit()


def add_record(user_id, session):
    with get_conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO backtest_records
                    (user_id, route, direction, timeframe, trade_date, entry, sl, tp, outcome)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *;
                """,
                (
                    user_id,
                    session.get("route", "-"),
                    session.get("direction", "-"),
                    session.get("timeframe", "-"),
                    session.get("date", "-"),
                    session.get("entry", "-"),
                    session.get("sl", "-"),
                    session.get("tp", "-"),
                    session.get("outcome", "PROFIT"),
                ),
            )
            row = cur.fetchone()
        conn.commit()
        return row


def get_records(user_id):
    with get_conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT * FROM backtest_records
                WHERE user_id = %s
                ORDER BY id ASC;
                """,
                (user_id,),
            )
            return cur.fetchall()


def delete_record_by_id(user_id, record_id):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM backtest_records
                WHERE id = %s AND user_id = %s;
                """,
                (record_id, user_id),
            )
            deleted = cur.rowcount
        conn.commit()
        return deleted > 0


@app.route("/")
def home():
    return "XAUUSD Backtest Bot is running!", 200


def main_menu_keyboard():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton("BUY (H1 -> M5)"), KeyboardButton("SELL (H1 -> M5)"))
    kb.row(KeyboardButton("BUY (H1 -> M3)"), KeyboardButton("SELL (H1 -> M3)"))
    kb.row(KeyboardButton("Laporan"), KeyboardButton("Padam Rekod"))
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


def outcome_inline_keyboard():
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("✅ PROFIT", callback_data="res_PROFIT"),
        InlineKeyboardButton("❌ LOSS", callback_data="res_LOSS"),
    )
    return markup


def delete_records_keyboard(records):
    markup = InlineKeyboardMarkup()
    # Papar 10 rekod terkini supaya senang pilih yang mahu dipadam
    recent = records[-10:]
    for idx, r in enumerate(recent, start=max(1, len(records) - len(recent) + 1)):
        badge = "✅" if r["outcome"] == "PROFIT" else "❌"
        label = f"🗑️ #{idx} {badge} {r['trade_date']} | {r['route']} | E:{r['entry']}"
        markup.row(InlineKeyboardButton(label, callback_data=f"del_{r['id']}"))
    markup.row(InlineKeyboardButton("✖️ Tutup Pilihan", callback_data="del_cancel"))
    return markup


def build_report_text(user_id):
    records = get_records(user_id)
    total = len(records)
    profit_count = sum(1 for r in records if r["outcome"] == "PROFIT")
    loss_count = sum(1 for r in records if r["outcome"] == "LOSS")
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
            badge = "✅" if r["outcome"] == "PROFIT" else "❌"
            lines.append(
                f"{idx}. {badge} *{r['outcome']}* | `{r['trade_date']}` | {r['route']} ({r['timeframe']}) "
                f"| E: `{r['entry']}` | SL: `{r['sl']}` | TP/Nota: `{r['tp']}`"
            )
    else:
        lines.append("\n_Belum ada trade direkodkan._")

    return "\n".join(lines)


@bot.message_handler(commands=["start"])
def handle_start(message):
    user_id = message.from_user.id
    user_sessions[user_id] = {"step": "idle"}
    text = (
        "📊 *XAUUSD Backtest Bot*\n\n"
        "Pilih arah & laluan *setup* untuk mula merekod *backtest*:\n"
        "• *H1 -> M5* (`BUY` / `SELL`)\n"
        "• *H1 -> M3* (`BUY` / `SELL`)\n\n"
        "Rekod disimpan ke *database* dan boleh dipadam satu per satu melalui *Padam Rekod*."
    )
    bot.send_message(message.chat.id, text, parse_mode="Markdown", reply_markup=main_menu_keyboard())


@bot.message_handler(func=lambda m: m.text == "Laporan")
def handle_report(message):
    user_id = message.from_user.id
    report_text = build_report_text(user_id)
    bot.send_message(message.chat.id, report_text, parse_mode="Markdown", reply_markup=main_menu_keyboard())


@bot.message_handler(func=lambda m: m.text == "Padam Rekod")
def handle_delete_menu(message):
    user_id = message.from_user.id
    records = get_records(user_id)
    if not records:
        bot.send_message(
            message.chat.id,
            "ℹ️ Tiada rekod trade untuk dipadam.",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(),
        )
        return

    bot.send_message(
        message.chat.id,
        "🗑️ Pilih rekod yang mahu dipadam sahaja:",
        parse_mode="Markdown",
        reply_markup=delete_records_keyboard(records),
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("del_"))
def handle_delete_callback(call):
    user_id = call.from_user.id
    payload = call.data.replace("del_", "", 1)

    if payload == "cancel":
        bot.answer_callback_query(call.id, text="Dibatalkan")
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text="✖️ Pilihan padam rekod ditutup.",
        )
        return

    try:
        record_id = int(payload)
    except ValueError:
        bot.answer_callback_query(call.id, text="ID rekod tidak sah")
        return

    deleted = delete_record_by_id(user_id, record_id)
    if deleted:
        bot.answer_callback_query(call.id, text="Rekod dipilih telah dipadam")
        remaining = get_records(user_id)
        if remaining:
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text="✅ Rekod terpilih berjaya dipadam. Pilih rekod lain jika mahu padam lagi:",
                reply_markup=delete_records_keyboard(remaining),
            )
        else:
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text="✅ Rekod terpilih dipadam. Tiada rekod tersisa.",
            )
    else:
        bot.answer_callback_query(call.id, text="Rekod tidak ditemui")


@bot.message_handler(func=lambda m: m.text == "Reset / Batal")
def handle_reset(message):
    user_id = message.from_user.id
    user_sessions[user_id] = {"step": "idle"}
    bot.send_message(
        message.chat.id,
        "♻️ Sesi input semasa telah di-reset. Rekod dalam *database* tidak dipadam.",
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

    session["outcome"] = outcome
    saved = add_record(user_id, session)
    user_sessions[user_id] = {"step": "idle"}

    badge = "✅ PROFIT" if outcome == "PROFIT" else "❌ LOSS"
    bot.answer_callback_query(call.id, text=f"Disimpan ke database: {outcome}")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=(
            "📝 *Rekod Backtest Disimpan ke Neon*\n"
            f"• *Keputusan:* *{badge}*\n"
            f"• *Date:* `{saved['trade_date']}`\n"
            f"• *Setup:* {saved['route']}\n"
            f"• *Timeframe:* {saved['timeframe']}\n"
            f"• *Entry:* `{saved['entry']}`\n"
            f"• *SL:* `{saved['sl']}`\n"
            f"• *TP / Nota:* `{saved['tp']}`\n\n"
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
            "Guna butang *setup*, *Laporan*, atau *Padam Rekod* di bawah, atau hantar `/start`.",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(),
        )


def run_bot():
    init_db()
    bot.remove_webhook()
    bot.infinity_polling(none_stop=True, interval=0, timeout=20)


if __name__ == "__main__":
    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
