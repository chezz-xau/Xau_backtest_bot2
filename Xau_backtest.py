import os
import re
import threading
from datetime import datetime, timedelta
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

# Simpan status input sementara sahaja (rekod disimpan dalam Neon)
user_sessions = {}

ACCOUNT_MODES = {
    "Trade Demo": ("LIVE_DEMO", "DEMO"),
    "Trade Real": ("LIVE_REAL", "REAL"),
}

DIRECTION_BUTTONS = {
    "BUY (M30 -> M1)": ("BUY", "M30 -> M1"),
    "SELL (M30 -> M1)": ("SELL", "M30 -> M1"),
    "BUY (M15 -> M1)": ("BUY", "M15 -> M1"),
    "SELL (M15 -> M1)": ("SELL", "M15 -> M1"),
}


def parse_float_value(text):
    if not text:
        return None
    cleaned = text.strip().replace(",", ".")
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not match or match.group(0) != cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_trade_datetime(date_str):
    cleaned = (date_str or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return None


def parse_trade_date_sort_key(date_str):
    cleaned = (date_str or "").strip()
    dt = parse_trade_datetime(cleaned)
    if dt is not None:
        return (0, dt, cleaned)
    return (1, datetime.max, cleaned)


def get_week_key_and_label(date_str):
    cleaned = (date_str or "").strip()
    dt = parse_trade_datetime(cleaned)
    if dt is None:
        return ((1, datetime.max, cleaned), f"Tarikh: {cleaned}")
    monday = dt - timedelta(days=dt.weekday())
    sunday = monday + timedelta(days=6)
    iso_year, iso_week, _ = monday.isocalendar()
    label = f"W{iso_week} ({monday.strftime('%d/%m/%Y')} - {sunday.strftime('%d/%m/%Y')})"
    return ((0, iso_year, iso_week, monday), label)


def extract_pips_from_record(record):
    for field in ("tp", "sl"):
        val = record.get(field) or ""
        match = re.search(r"\((-?\d+(?:\.\d+)?)\s*pips\)", val, flags=re.IGNORECASE)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                pass
    return 0.0


def format_mode_with_pips(entry_raw, mode_tag, level_raw):
    trimmed = (level_raw or "").strip()
    level_val = parse_float_value(trimmed)
    entry_val = parse_float_value(entry_raw or "")

    if level_val is not None and entry_val is not None:
        pips = abs(entry_val - level_val) * 10.0
        return f"{mode_tag} @ {trimmed} ({pips:.1f} pips)"

    return f"{mode_tag} @ {trimmed}"


def clean_side_label(record):
    side = (record.get("direction") or "").strip().upper()
    if side in ("BUY", "SELL"):
        return side
    route = (record.get("route") or "").upper()
    if "SELL" in route:
        return "SELL"
    if "BUY" in route:
        return "BUY"
    return side or "-"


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
                    timeframe VARCHAR(20) NOT NULL,
                    trade_date VARCHAR(50) NOT NULL,
                    entry VARCHAR(50) NOT NULL,
                    sl VARCHAR(100) NOT NULL,
                    tp VARCHAR(100) NOT NULL,
                    outcome VARCHAR(10) NOT NULL,
                    account_type VARCHAR(20) NOT NULL DEFAULT 'DEMO',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cur.execute(
                """
                ALTER TABLE backtest_records
                ADD COLUMN IF NOT EXISTS account_type VARCHAR(20) NOT NULL DEFAULT 'DEMO';
                """
            )
            cur.execute(
                """
                ALTER TABLE backtest_records
                ALTER COLUMN sl TYPE VARCHAR(100);
                """
            )
            cur.execute(
                """
                ALTER TABLE backtest_records
                ALTER COLUMN tp TYPE VARCHAR(100);
                """
            )
        conn.commit()


def add_record(user_id, session):
    with get_conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO backtest_records
                    (user_id, route, direction, timeframe, trade_date, entry, sl, tp, outcome, account_type)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    session.get("account_type", "DEMO"),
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
    return "XAUUSD Trade Bot is running!", 200


def main_menu_keyboard():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton("Trade Demo"), KeyboardButton("Trade Real"))
    kb.row(KeyboardButton("Laporan"), KeyboardButton("Padam Rekod"))
    kb.row(KeyboardButton("Reset / Batal"))
    return kb


def direction_menu_keyboard():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton("BUY (M30 -> M1)"), KeyboardButton("SELL (M30 -> M1)"))
    kb.row(KeyboardButton("BUY (M15 -> M1)"), KeyboardButton("SELL (M15 -> M1)"))
    kb.row(KeyboardButton("Reset / Batal"))
    return kb


def exit_mode_inline_keyboard():
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("🎯 TP", callback_data="exitmode_TP"),
        InlineKeyboardButton("🛑 CL", callback_data="exitmode_CL"),
        InlineKeyboardButton("⚖️ BE", callback_data="exitmode_BE"),
    )
    return markup


def outcome_inline_keyboard():
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("✅ PROFIT", callback_data="res_PROFIT"),
        InlineKeyboardButton("❌ LOSS", callback_data="res_LOSS"),
    )
    return markup


def delete_dates_keyboard(records):
    markup = InlineKeyboardMarkup()
    seen_dates = []
    date_counts = {}
    for r in records:
        d = (r["trade_date"] or "-").strip()
        if d not in date_counts:
            seen_dates.append(d)
            date_counts[d] = 0
        date_counts[d] += 1

    seen_dates.sort(key=parse_trade_date_sort_key)

    for idx, d in enumerate(seen_dates):
        label = f"📅 {d} ({date_counts[d]} rekod)"
        markup.row(InlineKeyboardButton(label, callback_data=f"deldate_{idx}"))

    markup.row(InlineKeyboardButton("✖️ Tutup Pilihan", callback_data="del_cancel"))
    return markup, seen_dates


def delete_records_for_date_keyboard(records, target_date):
    markup = InlineKeyboardMarkup()
    matching = []
    for global_idx, r in enumerate(records, start=1):
        d = (r["trade_date"] or "-").strip()
        if d == target_date:
            matching.append((global_idx, r))

    for global_idx, r in matching:
        badge = "✅" if r["outcome"] == "PROFIT" else "❌"
        acc = r.get("account_type") or "DEMO"
        side = clean_side_label(r)
        side_short = "B" if side == "BUY" else ("S" if side == "SELL" else side)
        entry_clean = (r["entry"] or "").strip()
        label = f"#{global_idx} [{acc}] {side_short} | {entry_clean} | {badge}"
        markup.row(InlineKeyboardButton(label, callback_data=f"del_{r['id']}"))

    markup.row(InlineKeyboardButton("⬅️ Senarai Tarikh", callback_data="del_backdates"))
    markup.row(InlineKeyboardButton("✖️ Tutup Pilihan", callback_data="del_cancel"))
    return markup


def format_section(title, subset):
    total = len(subset)
    profit_count = sum(1 for r in subset if r["outcome"] == "PROFIT")
    loss_count = sum(1 for r in subset if r["outcome"] == "LOSS")
    win_rate = (profit_count / total * 100) if total > 0 else 0.0

    sec_lines = [
        f"*{title}*",
        f"• Jumlah: *{total}* | ✅ {profit_count} | ❌ {loss_count} | WR: *{win_rate:.1f}%*",
    ]

    if not subset:
        sec_lines.append("  _Tiada rekod._")
        return "\n".join(sec_lines)

    grouped_dates = {}
    for r in subset:
        d = (r["trade_date"] or "-").strip()
        if d not in grouped_dates:
            grouped_dates[d] = {"total": 0, "profit": 0, "loss": 0}
        grouped_dates[d]["total"] += 1
        if r["outcome"] == "PROFIT":
            grouped_dates[d]["profit"] += 1
        else:
            grouped_dates[d]["loss"] += 1

    sorted_dates = sorted(grouped_dates.keys(), key=parse_trade_date_sort_key)

    for d in sorted_dates:
        stats = grouped_dates[d]
        d_wr = (stats["profit"] / stats["total"] * 100) if stats["total"] > 0 else 0.0
        sec_lines.append(
            f"  - `{d}`: *{stats['total']}* (✅ {stats['profit']} | ❌ {stats['loss']} | {d_wr:.1f}%)"
        )

    return "\n".join(sec_lines)


def format_weekly_pips_section(title, subset):
    sec_lines = [f"*{title}*"]

    if not subset:
        sec_lines.append("  _Tiada rekod._")
        return "\n".join(sec_lines)

    weekly_map = {}
    for r in subset:
        w_key, w_label = get_week_key_and_label(r.get("trade_date") or "")
        if w_key not in weekly_map:
            weekly_map[w_key] = {
                "label": w_label,
                "profit_pips": 0.0,
                "loss_pips": 0.0,
            }
        pips_val = abs(extract_pips_from_record(r))
        if r.get("outcome") == "PROFIT":
            weekly_map[w_key]["profit_pips"] += pips_val
        else:
            weekly_map[w_key]["loss_pips"] += pips_val

    for w_key in sorted(weekly_map.keys()):
        data = weekly_map[w_key]
        p_pips = data["profit_pips"]
        l_pips = data["loss_pips"]
        net_pips = p_pips - l_pips
        net_sign = "+" if net_pips > 0 else ""
        sec_lines.append(
            f"  - *{data['label']}*: ✅ +{p_pips:.1f} pips | ❌ -{l_pips:.1f} pips (Net: *{net_sign}{net_pips:.1f}*)"
        )

    return "\n".join(sec_lines)


def build_report_text(user_id):
    records = get_records(user_id)
    demo_recs = [r for r in records if r.get("account_type") == "DEMO"]
    real_recs = [r for r in records if r.get("account_type") == "REAL"]
    visible_recs = demo_recs + real_recs

    lines = [
        "📈 *Laporan Gabungan XAUUSD*",
        "",
        format_section("🎮 Akaun Demo", demo_recs),
        "",
        format_section("💰 Akaun Real", real_recs),
        "",
        "📏 *Pips Profit & Loss Ikut Minggu*",
        format_weekly_pips_section("🎮 Demo (Pips Mingguan)", demo_recs),
        format_weekly_pips_section("💰 Real (Pips Mingguan)", real_recs),
    ]

    if visible_recs:
        latest_date = (visible_recs[-1]["trade_date"] or "-").strip()
        same_date_trades = [
            (idx, r)
            for idx, r in enumerate(visible_recs, start=1)
            if (r["trade_date"] or "-").strip() == latest_date
        ]
        lines.append(f"\n🗂️ *Semua Trade ({latest_date}):*")
        for idx, r in same_date_trades:
            badge = "✅ PROFIT" if r["outcome"] == "PROFIT" else "❌ LOSS"
            side = clean_side_label(r)
            lines.append(
                f"{idx}. `{r['trade_date']}` | *{side}* | `{r['entry']}` | {badge}"
            )
    else:
        lines.append("\n_Belum ada trade direkodkan._")

    return "\n".join(lines)


@bot.message_handler(commands=["start"])
def handle_start(message):
    user_id = message.from_user.id
    user_sessions[user_id] = {"step": "idle"}
    text = (
        "📊 *XAUUSD Trade Bot*\n\n"
        "Pilih *Trade Demo* atau *Trade Real* di bawah, kemudian pilih arah *BUY / SELL (M30 -> M1 / M15 -> M1)*:"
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

    kb, seen_dates = delete_dates_keyboard(records)
    session = user_sessions.get(user_id, {"step": "idle"})
    session["delete_dates"] = seen_dates
    user_sessions[user_id] = session

    bot.send_message(
        message.chat.id,
        "🗑️ Pilih *Tarikh (Date)* rekod yang mahu dipadam:",
        parse_mode="Markdown",
        reply_markup=kb,
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("deldate_"))
def handle_delete_date_callback(call):
    user_id = call.from_user.id
    idx_str = call.data.replace("deldate_", "", 1)
    session = user_sessions.get(user_id, {})
    seen_dates = session.get("delete_dates") or []

    records = get_records(user_id)
    if not seen_dates:
        _, seen_dates = delete_dates_keyboard(records)

    try:
        d_idx = int(idx_str)
        target_date = seen_dates[d_idx]
    except (ValueError, IndexError):
        bot.answer_callback_query(call.id, text="Tarikh tidak sah")
        return

    session["delete_target_date"] = target_date
    user_sessions[user_id] = session

    bot.answer_callback_query(call.id, text=f"Tarikh {target_date}")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=f"🗑️ Pilih rekod pada tarikh `{target_date}` yang mahu dipadam:",
        parse_mode="Markdown",
        reply_markup=delete_records_for_date_keyboard(records, target_date),
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("del_"))
def handle_delete_callback(call):
    user_id = call.from_user.id
    payload = call.data.replace("del_", "", 1)
    session = user_sessions.get(user_id, {})

    if payload == "cancel":
        bot.answer_callback_query(call.id, text="Dibatalkan")
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text="✖️ Pilihan padam rekod ditutup.",
        )
        return

    if payload == "backdates":
        records = get_records(user_id)
        if not records:
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text="ℹ️ Tiada rekod trade tersisa.",
            )
            return
        kb, seen_dates = delete_dates_keyboard(records)
        session["delete_dates"] = seen_dates
        user_sessions[user_id] = session
        bot.answer_callback_query(call.id, text="Senarai tarikh")
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text="🗑️ Pilih *Tarikh (Date)* rekod yang mahu dipadam:",
            parse_mode="Markdown",
            reply_markup=kb,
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
        target_date = session.get("delete_target_date")
        if not remaining:
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text="✅ Rekod terpilih dipadam. Tiada rekod tersisa.",
            )
            return

        if target_date and any((r["trade_date"] or "").strip() == target_date for r in remaining):
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=f"✅ Rekod terpilih dipadam. Rekod lain pada `{target_date}`:",
                parse_mode="Markdown",
                reply_markup=delete_records_for_date_keyboard(remaining, target_date),
            )
        else:
            kb, seen_dates = delete_dates_keyboard(remaining)
            session["delete_dates"] = seen_dates
            user_sessions[user_id] = session
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text="✅ Rekod pada tarikh tersebut telah habis dipadam. Pilih tarikh lain:",
                reply_markup=kb,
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


@bot.message_handler(func=lambda m: m.text in ACCOUNT_MODES)
def handle_account_mode(message):
    user_id = message.from_user.id
    btn_text = message.text
    _, acc_type = ACCOUNT_MODES[btn_text]
    user_sessions[user_id] = {
        "step": "awaiting_direction",
        "account_type": acc_type,
        "account_label": btn_text,
    }
    bot.send_message(
        message.chat.id,
        f"📌 *Akaun dipilih:* *{acc_type}* ({btn_text})\n\n"
        "Sekarang pilih arah setup *M30 -> M1* atau *M15 -> M1* di bawah:",
        parse_mode="Markdown",
        reply_markup=direction_menu_keyboard(),
    )


@bot.message_handler(func=lambda m: m.text in DIRECTION_BUTTONS)
def handle_direction_selection(message):
    user_id = message.from_user.id
    session = user_sessions.get(user_id, {})

    if session.get("step") != "awaiting_direction" or not session.get("account_type"):
        bot.send_message(
            message.chat.id,
            "Sila pilih *Trade Demo* atau *Trade Real* terlebih dahulu sebelum memilih arah *BUY / SELL*.",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(),
        )
        return

    dir_text = message.text
    direction, tf_label = DIRECTION_BUTTONS[dir_text]
    acc_type = session["account_type"]

    session["direction"] = direction
    session["timeframe"] = tf_label
    session["route"] = f"{dir_text} ({acc_type})"
    session["step"] = "awaiting_date"
    user_sessions[user_id] = session

    bot.send_message(
        message.chat.id,
        f"📌 *Akaun:* *{acc_type}* | *Setup:* {dir_text}\n\n"
        "Masukkan *Tarikh (Date)* (contoh: `12/12/2026`):",
        parse_mode="Markdown",
        reply_markup=main_menu_keyboard(),
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("exitmode_"))
def handle_exit_mode_callback(call):
    user_id = call.from_user.id
    mode = call.data.replace("exitmode_", "", 1)
    session = user_sessions.get(user_id, {})

    if session.get("step") != "awaiting_exit_mode":
        bot.answer_callback_query(call.id, text="Tiada pilihan aktif")
        return

    if mode not in ("TP", "CL", "BE"):
        bot.answer_callback_query(call.id, text="Pilihan tidak sah")
        return

    session["exit_mode"] = mode
    session["step"] = "awaiting_exit_level"
    user_sessions[user_id] = session

    badge_map = {"TP": "🎯 TP", "CL": "🛑 CL", "BE": "⚖️ BE"}
    badge = badge_map[mode]
    bot.answer_callback_query(call.id, text=f"Masukkan level {mode}")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=f"{badge} *dipilih.* Masukkan *level harga {mode}* (jumlah *pips* akan dikira automatik):",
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
    acc = saved.get("account_type") or "DEMO"
    bot.answer_callback_query(call.id, text=f"Disimpan ke database: {outcome}")
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=(
            "📝 *Rekod Disimpan ke Neon*\n"
            f"• *Akaun:* *{acc}*\n"
            f"• *Keputusan:* *{badge}*\n"
            f"• *Date:* `{saved['trade_date']}`\n"
            f"• *Setup:* {saved['route']}\n"
            f"• *Entry:* `{saved['entry']}`\n"
            f"• *SL:* `{saved['sl']}`\n"
            f"• *TP:* `{saved['tp']}`\n\n"
            "Tekan *Laporan* untuk semak pecahan *Demo* dan *Real*."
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
            f"✅ Date: `{raw_text}`\nSekarang masukkan *harga Entry* XAUUSD (contoh: `3783.31`):",
            parse_mode="Markdown",
        )
    elif step == "awaiting_entry":
        session["entry"] = raw_text
        session["step"] = "awaiting_exit_mode"
        user_sessions[user_id] = session
        bot.send_message(
            message.chat.id,
            f"✅ Entry: `{raw_text}`\nPilih *TP*, *CL*, atau *BE* di bawah:",
            parse_mode="Markdown",
            reply_markup=exit_mode_inline_keyboard(),
        )
    elif step == "awaiting_exit_mode":
        uppered = raw_text.upper()
        if uppered in ("TP", "CL", "BE"):
            session["exit_mode"] = uppered
            session["step"] = "awaiting_exit_level"
            user_sessions[user_id] = session
            bot.send_message(
                message.chat.id,
                f"*{uppered} dipilih.* Masukkan *level harga {uppered}* (jumlah *pips* akan dikira automatik):",
                parse_mode="Markdown",
            )
        else:
            bot.send_message(
                message.chat.id,
                "Tekan butang *TP*, *CL*, atau *BE* di atas (atau taip `TP`, `CL`, atau `BE`).",
                parse_mode="Markdown",
                reply_markup=exit_mode_inline_keyboard(),
            )
    elif step == "awaiting_exit_level":
        mode_tag = session.get("exit_mode", "TP")
        formatted = format_mode_with_pips(session.get("entry", ""), mode_tag, raw_text)
        if mode_tag == "TP":
            session["tp"] = formatted
            session["sl"] = "-"
        else:
            session["sl"] = formatted
            session["tp"] = "-"

        session.pop("exit_mode", None)
        session["step"] = "awaiting_outcome"
        user_sessions[user_id] = session

        bot.send_message(
            message.chat.id,
            f"✅ {mode_tag}: `{formatted}`\nPilih keputusan *trade* ini:",
            parse_mode="Markdown",
            reply_markup=outcome_inline_keyboard(),
        )
    else:
        bot.send_message(
            message.chat.id,
            "Guna butang *Trade Demo*, *Trade Real*, *Laporan*, atau *Padam Rekod* di bawah, atau hantar `/start`.",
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
