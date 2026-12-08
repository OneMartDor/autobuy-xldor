"""
Telegram Bot wrapper for cli-autobuy (MYnyak Engsel Sunset)

Commands:
/start          - Menu utama & status
/login          - Login / ganti akun via OTP
/otp <kode>     - Kirim kode OTP (setelah /login)
/status         - Info pulsa, kuota, poin
/autobuy        - Menu Auto Buy
/buynow         - Beli manual paket terdaftar
/log            - Tampilkan 30 log terakhir
/help           - Daftar perintah
"""

import os
import re
import sys
import json
import copy
import time
import asyncio
import threading
from datetime import datetime
from dotenv import load_dotenv

# PENTING: load .env SEBELUM import app.* karena modul-modul app membaca
# environment variables di top-level (waktu import).
load_dotenv()

# --- App modules ---
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Validasi environment variables kritis lebih dulu.
# AX_FP, ENCRYPTED_FIELD_KEY, XDATA_KEY, AX_API_SIG_KEY, X_API_BASE_SECRET
# tidak wajib — module akan pakai fallback / skip fungsi terkait jika kosong.
_REQUIRED = ["BASE_CIAM_URL", "BASE_API_URL", "API_KEY", "AES_KEY_ASCII",
             "AX_FP_KEY", "BASIC_AUTH", "UA"]
_missing = [k for k in _REQUIRED if not os.getenv(k)]
if _missing:
    print(f"[ERROR] Environment variables hilang di .env: {', '.join(_missing)}")
    print("Salin .env.template ke .env lalu isi semua nilai.")
    sys.exit(1)

# --- Telegram ---
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

from app.service.auth import AuthInstance
from app.service.autobuy import AutoBuyInstance, PAYMENT_METHODS
from app.client.ciam import get_otp, submit_otp
from app.client.engsel import get_balance, get_tiering_info, get_family, get_package_details, get_package
from app.menus.util import clear_screen, pause

# ────────────────────────────────────────────────────────────────────
# Config
# ────────────────────────────────────────────────────────────────────
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ALLOWED_IDS = os.getenv("ALLOWED_IDS", "")
ADMIN_USER_IDS = {int(x.strip()) for x in ALLOWED_IDS.split(",") if x.strip().isdigit()}

if not BOT_TOKEN:
    print("[ERROR] BOT_TOKEN belum diatur di .env")
    sys.exit(1)

# State untuk ConversationHandler
ST_WAIT_PHONE, ST_WAIT_OTP, ST_WAIT_FAMILY, ST_WAIT_PRESET_PICK = range(4)

LOG_FILE = "autobuy.log"
AUTOBUY_FILE = "autobuy.json"
REFRESH_FILE = "refresh-tokens.json"

# [TEMP-DEBUG] file penampung traceback error selama pengujian.
# Hapus baris ini + perintah /dbgerror /dbgclear setelah selesai.
DEBUG_ERROR_FILE = "debug_error.log"


def _is_admin(user_id: int) -> bool:
    if not ADMIN_USER_IDS:
        return True
    return user_id in ADMIN_USER_IDS


def _secure_log(msg: str):
    """Log ke konsol + file autobuy.log (sinkronisasi sederhana)."""
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    try:
        lines = []
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
        lines.append(line + "\n")
        if len(lines) > 500:
            lines = lines[-500:]
        with open(LOG_FILE, "w", encoding="utf-8") as f:
            f.writelines(lines)
    except Exception:
        pass


def _fmt_profile() -> str:
    active = AuthInstance.get_active_user()
    if not active:
        return "Belum ada akun aktif. Gunakan /login"
    try:
        bal = get_balance(AuthInstance.api_key, active["tokens"]["id_token"])
        exp = datetime.fromtimestamp(bal.get("expired_at", 0)).strftime("%Y-%m-%d")
        point_info = "Points: N/A | Tier: N/A"
        if active.get("subscription_type") == "PREPAID":
            tier = get_tiering_info(AuthInstance.api_key, active["tokens"])
            point_info = f"Points: {tier.get('current_point', 0)} | Tier: {tier.get('tier', 0)}"
        return (
            f"📱 *{active['number']}*  `[{active['subscription_type']}]`\n"
            f"💰 Pulsa: Rp {bal.get('remaining', 0):,}\n"
            f"📅 Aktif s/d: {exp}\n"
            f"⭐ {point_info}"
        )
    except Exception as e:
        return f"Gagal ambil profil: `{e}`"


def _main_menu():
    ab = "🟢" if AutoBuyInstance.is_monitor_running() else "🔴"
    ar = "🟢" if AutoBuyInstance.is_refresh_running() else "🔴"
    keyboard = [
        [InlineKeyboardButton("🔑 Login / Ganti Akun", callback_data="login")],
        [InlineKeyboardButton("⚡ Auto Buy", callback_data="autobuy_menu")],
        [InlineKeyboardButton("🔄 Auto Refresh Token", callback_data="refresh_menu")],
        [InlineKeyboardButton("🛒 Beli Manual", callback_data="buynow")],
        [InlineKeyboardButton("📋 Status & Log", callback_data="status")],
        [InlineKeyboardButton("❓ Bantuan", callback_data="help")],
    ]
    text = (
        f"*MYnyak Engsel Bot*\n\n"
        f"{_fmt_profile()}\n\n"
        f"Auto Buy: {ab}  |  Auto Refresh: {ar}"
    )
    return text, InlineKeyboardMarkup(keyboard)


# ────────────────────────────────────────────────────────────────────
# Command handlers
# ────────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not _is_admin(user_id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return
    text, reply_markup = _main_menu()
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=reply_markup)


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return
    await update.message.reply_text(_fmt_profile(), parse_mode="Markdown")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return
    text = (
        "*Daftar Perintah:*\n\n"
        "/start — Menu utama\n"
        "/status — Info pulsa & kuota\n"
        "/login — Login/ganti akun via OTP\n"
        "/autobuy — Menu Auto Buy\n"
        "/buynow — Beli manual paket terdaftar\n"
        "/log — 30 log terakhir\n"
        "/help — Bantuan ini\n\n"
        "Jalankan dari menu atau langsung dengan command."
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def log_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return
    if not os.path.exists(LOG_FILE):
        await update.message.reply_text("Belum ada log.")
        return
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
        tail = "".join(lines[-30:])
        if len(tail) > 4000:
            tail = tail[-4000:]
        await update.message.reply_text(f"*Log terakhir:*\n```\n{tail}\n```", parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"Gagal baca log: `{e}`")


# ────────────────────────────────────────────────────────────────────
# Login Conversation
# ────────────────────────────────────────────────────────────────────

async def login_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return ConversationHandler.END

    query = update.callback_query
    if query:
        await query.answer()
        await query.edit_message_text("📱 Kirim nomor XL (contoh: `6281234567890`)", parse_mode="Markdown")
    else:
        await update.message.reply_text("📱 Kirim nomor XL (contoh: `6281234567890`)", parse_mode="Markdown")
    return ST_WAIT_PHONE


async def login_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = update.message.text.strip()
    if not re.fullmatch(r"628\d{8,12}", phone):
        await update.message.reply_text("❌ Nomor tidak valid. Harus diawali 628 dan 10-14 digit.")
        return ST_WAIT_PHONE

    context.user_data["phone"] = phone
    await update.message.reply_text("⏳ Mengirim OTP...")

    try:
        subscriber_id = get_otp(phone)
        if not subscriber_id:
            await update.message.reply_text("❌ Gagal kirim OTP. Coba lagi nanti.")
            return ConversationHandler.END
        context.user_data["subscriber_id"] = subscriber_id
        await update.message.reply_text("✅ OTP terkirim. Balas dengan /otp `<kode>`", parse_mode="Markdown")
        return ST_WAIT_OTP
    except Exception as e:
        await update.message.reply_text(f"❌ Gagal kirim OTP: `{e}`")
        return ConversationHandler.END


async def login_otp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    otp = context.args[0].strip() if context.args else ""
    if not re.fullmatch(r"\d{6}", otp):
        await update.message.reply_text("❌ OTP harus 6 digit angka.")
        return ST_WAIT_OTP

    phone = context.user_data.get("phone")
    await update.message.reply_text("⏳ Verifikasi OTP...")

    try:
        tokens = submit_otp(AuthInstance.api_key, "SMS", phone, otp)
        if not tokens or not isinstance(tokens, dict) or "refresh_token" not in tokens:
            err = tokens.get("error_description") if isinstance(tokens, dict) else "OTP salah/expired atau response tidak valid"
            await update.message.reply_text(f"❌ Verifikasi gagal: `{err}`")
            return ST_WAIT_OTP

        AuthInstance.add_refresh_token(int(phone), tokens["refresh_token"])
        await update.message.reply_text(f"✅ Berhasil login: `{phone}`", parse_mode="Markdown")
        text, reply_markup = _main_menu()
        await update.message.reply_text(text, parse_mode="Markdown", reply_markup=reply_markup)
        return ConversationHandler.END
    except Exception as e:
        await update.message.reply_text(f"❌ Gagal verifikasi: `{e}`")
        return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Dibatalkan.")
    return ConversationHandler.END


# ────────────────────────────────────────────────────────────────────
# [TEMP-DEBUG] Error visibility — hapus seluruh blok ini setelah pengujian
# ────────────────────────────────────────────────────────────────────

import traceback as _tb

def _dbg_err(tag: str, err: Exception, context=None, update=None):
    """Log traceback penuh + kirim ringkasan ke admin lewat /dbgerror."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tb = "".join(_tb.format_exception(type(err), err, err.__traceback__))
    line = f"[{ts}] [ERROR:{tag}] {err}\n{tb}"
    print(line, flush=True)
    _secure_log(f"[ERROR:{tag}] {err}")
    try:
        with open(DEBUG_ERROR_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n" + "=" * 60 + "\n")
    except Exception:
        pass
    if context is not None:
        try:
            context.bot_data["last_error"] = line
        except Exception:
            pass


async def dbg_error_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """[TEMP-DEBUG] /dbgerror — ambil traceback error terakhir + isi debug file."""
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return
    last = context.bot_data.get("last_error", "")
    payload = last if last else "(belum ada error)"
    if os.path.exists(DEBUG_ERROR_FILE):
        try:
            with open(DEBUG_ERROR_FILE, "r", encoding="utf-8") as f:
                payload += "\n\n--- file ---\n" + f.read()[-3500:]
        except Exception as e:
            payload += f"\n(gagal baca file: {e})"
    if len(payload) > 3900:
        payload = payload[-3900:]
    await update.message.reply_text(f"```\n{payload}\n```", parse_mode="Markdown")


async def dbg_clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """[TEMP-DEBUG] /dbgclear — hapus file + memory error."""
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return
    context.bot_data["last_error"] = ""
    try:
        if os.path.exists(DEBUG_ERROR_FILE):
            os.remove(DEBUG_ERROR_FILE)
    except Exception:
        pass
    await update.message.reply_text("✅ Debug error dibersihkan.")


# ────────────────────────────────────────────────────────────────────
# Callback handlers
# ────────────────────────────────────────────────────────────────────

async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    # [TEMP-DEBUG] traceback lengkap untuk setiap error callback. Hapus blok
    # _dbg_err() beserta pemanggilannya setelah pengujian selesai.
    try:
        return await _callback_router_body(update, context, query, data)
    except Exception as err:
        _dbg_err("callback_router", err, context, update)
        try:
            await query.edit_message_text(f"❌ Error: `{err}`", parse_mode="Markdown")
        except Exception:
            pass


async def _callback_router_body(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                query, data: str):

    if data == "login":
        return await login_start(update, context)

    if data == "status":
        await query.edit_message_text(_fmt_profile(), parse_mode="Markdown")
        return

    if data == "help":
        text = (
            "*Bantuan Singkat*\n\n"
            "Gunakan tombol menu untuk navigasi.\n"
            "Auto Buy akan membeli paket otomatis saat kuota <= threshold.\n"
            "Auto Refresh menjaga token tetap valid setiap 55 menit.\n\n"
            "Command cepat: /login /status /autobuy /buynow /log /help"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return

    if data == "autobuy_menu":
        await autobuy_menu(update, context)
        return

    if data == "refresh_menu":
        await refresh_menu(update, context)
        return

    if data == "buynow":
        await buy_now_menu(update, context)
        return

    if data == "main_menu":
        text, reply_markup = _main_menu()
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=reply_markup)
        return

    # Auto Buy sub-actions
    if data == "ab_register":
        await ab_register(update, context)
    elif data == "ab_list":
        await ab_list(update, context)
    elif data == "ab_start":
        AutoBuyInstance.start_monitor()
        await query.edit_message_text("✅ Auto Buy monitor dimulai.")
    elif data == "ab_stop":
        AutoBuyInstance.stop_monitor()
        await query.edit_message_text("✅ Auto Buy monitor dihentikan.")
    elif data == "ab_refresh":
        AutoBuyInstance.reload()
        await query.edit_message_text("✅ Konfigurasi Auto Buy di-reload.")
    elif data.startswith("ab_edit|"):
        number = int(data.split("|")[1])
        await ab_edit_menu(update, context, number)
    elif data.startswith("ab_delete|"):
        number = int(data.split("|")[1])
        AutoBuyInstance.remove_entry(number)
        await query.edit_message_text(f"✅ {number} dihapus dari Auto Buy.")
    elif data.startswith("ab_toggle|"):
        number = int(data.split("|")[1])
        AutoBuyInstance.toggle_active(number)
        await query.edit_message_text(f"✅ Status {number} dibalik.")

    # Edit sub-actions
    elif data.startswith("ab_set_active|"):
        number = int(data.split("|")[1])
        v = data.split("|")[2]
        AutoBuyInstance.update_entry(number, active=(v == "1"))
        await ab_edit_menu(update, context, number)
    elif data.startswith("ab_set_method|"):
        number = int(data.split("|")[1])
        method = data.split("|")[2]
        AutoBuyInstance.update_entry(number, payment_method=method)
        await ab_edit_menu(update, context, number)
    elif data.startswith("ab_set_threshold|"):
        await query.edit_message_text("Ketik threshold MB (contoh: `100`)")
        context.user_data["edit_number"] = int(data.split("|")[1])
        context.user_data["edit_field"] = "threshold_mb"
    elif data.startswith("ab_set_interval|"):
        await query.edit_message_text("Ketik interval menit (contoh: `5`)")
        context.user_data["edit_number"] = int(data.split("|")[1])
        context.user_data["edit_field"] = "interval_minutes"
    elif data.startswith("ab_set_delay|"):
        await query.edit_message_text("Ketik jeda detik antar beli (contoh: `16`)")
        context.user_data["edit_number"] = int(data.split("|")[1])
        context.user_data["edit_field"] = "buy_delay_seconds"
    elif data.startswith("ab_set_maxbuy|"):
        await query.edit_message_text("Ketik max beli/sesi, 0 = unlimited (contoh: `3`)")
        context.user_data["edit_number"] = int(data.split("|")[1])
        context.user_data["edit_field"] = "max_buy"
    elif data.startswith("ab_packages|"):
        number = int(data.split("|")[1])
        await ab_packages_menu(update, context, number)
    elif data.startswith("ab_add_family|"):
        await query.edit_message_text("Kirim family code paket:")
        context.user_data["edit_number"] = int(data.split("|")[1])
        return ST_WAIT_FAMILY

    # Package add/remove
    elif data.startswith("ab_pkg_add|"):
        parts = data.split("|")
        number = int(parts[1])
        idx = int(parts[2])
        pending = context.user_data.get("pending_packages") or []
        if not (0 <= idx < len(pending)):
            await query.edit_message_text("❌ Pilihan kedaluwarsa. Ulangi dari Kelola Paket.")
            return
        pkg = pending[idx]
        ok = AutoBuyInstance.add_package(number, pkg)
        await query.edit_message_text("✅ Ditambahkan." if ok else "⚠️ Sudah ada / gagal.")
    elif data.startswith("ab_pkg_remove|"):
        parts = data.split("|")
        number, idx = int(parts[1]), int(parts[2])
        AutoBuyInstance.remove_package(number, idx)
        await ab_packages_menu(update, context, number)

    # Buy now
    elif data.startswith("bn_"):
        await buy_now_action(update, context)

    # Refresh token
    elif data == "ref_start":
        AutoBuyInstance.start_refresh()
        await query.edit_message_text("✅ Auto Refresh Token dimulai.")
    elif data == "ref_stop":
        AutoBuyInstance.stop_refresh()
        await query.edit_message_text("✅ Auto Refresh Token dihentikan.")
    elif data == "ref_now":
        await manual_refresh_all(update, context)


# ────────────────────────────────────────────────────────────────────
# Auto Buy Menu
# ────────────────────────────────────────────────────────────────────

async def autobuy_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    entries = AutoBuyInstance.get_all()
    is_on = AutoBuyInstance.is_monitor_running()

    lines = ["*⚡ Auto Buy*\n"]
    lines.append(f"Status monitor: {'🟢 JALAN' if is_on else '🔴 MATI'}\n")
    if not entries:
        lines.append("Belum ada nomor terdaftar.")
    else:
        for e in entries:
            st = "🟢" if e.get("active", True) else "🔴"
            lines.append(
                f"{st} `{e['number']}` — threshold `{e.get('threshold_mb', 100)}MB`, "
                f"interval `{e.get('interval_minutes', 5)}m`, max `{e.get('max_buy', 3)}`, "
                f"metode `{e.get('payment_method', 'balance')}`"
            )

    keyboard = [
        [InlineKeyboardButton("➕ Daftarkan Nomor", callback_data="ab_register")],
        [InlineKeyboardButton("📋 Daftar & Edit", callback_data="ab_list")],
    ]
    if is_on:
        keyboard.append([InlineKeyboardButton("⏹ Hentikan Monitor", callback_data="ab_stop")])
    else:
        keyboard.append([InlineKeyboardButton("▶️ Mulai Monitor", callback_data="ab_start")])
    keyboard.append([InlineKeyboardButton("🔄 Reload Config", callback_data="ab_refresh")])
    keyboard.append([InlineKeyboardButton("◀ Kembali", callback_data="main_menu")])

    await update.callback_query.edit_message_text(
        "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def ab_register(update: Update, context: ContextTypes.DEFAULT_TYPE):
    users = AuthInstance.refresh_tokens
    if not users:
        await update.callback_query.edit_message_text("Belum ada akun. Login dulu dengan /login")
        return

    keyboard = []
    for u in users:
        reg = "✅" if AutoBuyInstance.get_by_number(u["number"]) else "  "
        keyboard.append([
            InlineKeyboardButton(f"{reg} {u['number']}", callback_data=f"ab_register_sel|{u['number']}")
        ])
    keyboard.append([InlineKeyboardButton("◀ Batal", callback_data="autobuy_menu")])
    await update.callback_query.edit_message_text(
        "Pilih nomor untuk didaftarkan ke Auto Buy:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def ab_register_config(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    if not data.startswith("ab_register_sel|"):
        return
    number = int(data.split("|")[1])

    if AutoBuyInstance.get_by_number(number):
        await query.edit_message_text(f"{number} sudah terdaftar. Edit via /autobuy > Daftar & Edit.")
        return

    AutoBuyInstance.add_entry(
        number=number,
        threshold_mb=100,
        max_buy=3,
        interval_minutes=5,
        buy_delay_seconds=16,
        payment_method="balance",
    )
    await query.edit_message_text(
        f"✅ `{number}` didaftarkan ke Auto Buy.\n\n"
        "Edit threshold, paket, dan metode pembayaran melalui menu Daftar & Edit.",
        parse_mode="Markdown",
    )


async def ab_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    entries = AutoBuyInstance.get_all()
    if not entries:
        await update.callback_query.edit_message_text("Belum ada entry.")
        return

    keyboard = []
    for e in entries:
        keyboard.append([
            InlineKeyboardButton(
                f"✏️ {e['number']}", callback_data=f"ab_edit|{e['number']}"
            ),
            InlineKeyboardButton(
                "🗑", callback_data=f"ab_delete|{e['number']}"
            ),
        ])
    keyboard.append([InlineKeyboardButton("◀ Kembali", callback_data="autobuy_menu")])

    await update.callback_query.edit_message_text(
        "Pilih entry untuk diedit:", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def ab_edit_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, number: int):
    e = AutoBuyInstance.get_by_number(number)
    if not e:
        await update.callback_query.edit_message_text("Entry tidak ditemukan.")
        return

    status = "AKTIF" if e.get("active", True) else "NONAKTIF"
    method_label = PAYMENT_METHODS.get(e.get("payment_method", "balance"), "?")

    text = (
        f"*Edit — {number}*\n\n"
        f"1. Status: `{status}`\n"
        f"2. Threshold: `{e.get('threshold_mb', 100)} MB`\n"
        f"3. Interval: `{e.get('interval_minutes', 5)} menit`\n"
        f"4. Jeda antar beli: `{e.get('buy_delay_seconds', 16)} detik`\n"
        f"5. Max beli/sesi: `{e.get('max_buy', 3)}`\n"
        f"6. Metode bayar: `{method_label}`\n"
        f"7. Kelola paket"
    )

    keyboard = [
        [InlineKeyboardButton("Toggle Status", callback_data=f"ab_toggle|{number}")],
        [
            InlineKeyboardButton("Threshold", callback_data=f"ab_set_threshold|{number}"),
            InlineKeyboardButton("Interval", callback_data=f"ab_set_interval|{number}"),
        ],
        [
            InlineKeyboardButton("Jeda", callback_data=f"ab_set_delay|{number}"),
            InlineKeyboardButton("Max Buy", callback_data=f"ab_set_maxbuy|{number}"),
        ],
        [InlineKeyboardButton("Metode Bayar", callback_data=f"ab_method_menu|{number}")],
        [InlineKeyboardButton("Kelola Paket", callback_data=f"ab_packages|{number}")],
        [InlineKeyboardButton("◀ Kembali", callback_data="ab_list")],
    ]
    await update.callback_query.edit_message_text(
        text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def ab_method_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not query.data.startswith("ab_method_menu|"):
        return
    number = int(query.data.split("|")[1])
    keyboard = []
    for k, label in PAYMENT_METHODS.items():
        keyboard.append([InlineKeyboardButton(label, callback_data=f"ab_set_method|{number}|{k}")])
    keyboard.append([InlineKeyboardButton("◀ Kembali", callback_data=f"ab_edit|{number}")])
    await query.edit_message_text("Pilih metode pembayaran:", reply_markup=InlineKeyboardMarkup(keyboard))


async def ab_packages_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, number: int):
    e = AutoBuyInstance.get_by_number(number)
    if not e:
        await update.callback_query.edit_message_text("Entry tidak ditemukan.")
        return

    pkgs = e.get("packages", [])
    lines = [f"*Paket — {number}*\n"]
    keyboard = []
    for i, p in enumerate(pkgs):
        lines.append(f"{i+1}. {p.get('option_name', '?')}")
        keyboard.append([
            InlineKeyboardButton(
                f"❌ {p.get('option_name', '?')[:30]}",
                callback_data=f"ab_pkg_remove|{number}|{i}",
            )
        ])
    if not pkgs:
        lines.append("(belum ada paket)")

    keyboard.append([InlineKeyboardButton("➕ Tambah via Family Code", callback_data=f"ab_add_family|{number}")])
    keyboard.append([InlineKeyboardButton("◀ Kembali", callback_data=f"ab_edit|{number}")])

    await update.callback_query.edit_message_text(
        "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def handle_family_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Wrapper debug. [TEMP-DEBUG] — kembalikan ke isi lama setelah pengujian."""
    try:
        return await _handle_family_code(update, context)
    except Exception as err:
        _dbg_err("family_code", err, context, update)
        try:
            await update.message.reply_text(f"❌ Error: `{err}`", parse_mode="Markdown")
        except Exception:
            pass
        return ConversationHandler.END


async def _handle_family_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    number = context.user_data.get("edit_number")
    if not number:
        # Bukan dalam sesi family code, biarkan handler lain menangani
        return
    family_code = update.message.text.strip()

    await update.message.reply_text("⏳ Mengambil data paket...")
    try:
        AuthInstance.set_active_user(number)
        active = AuthInstance.get_active_user()
        if not active:
            await update.message.reply_text("❌ Gagal ambil token.")
            return ConversationHandler.END

        data = get_family(AuthInstance.api_key, active["tokens"], family_code)
        if not data:
            await update.message.reply_text("❌ Family code tidak ditemukan.")
            return ConversationHandler.END

        fname = data["package_family"]["name"]
        variants = data["package_variants"]

        numbered = []
        for v in variants:
            vname = v["name"]
            vcode = v["package_variant_code"]
            for opt in v["package_options"]:
                bnames = [b["name"] for b in opt.get("benefits", [])
                          if b.get("data_type") == "DATA" and b.get("name")]
                numbered.append({
                    "family_code": family_code,
                    "family_name": fname,
                    "variant_code": vcode,
                    "variant_name": vname,
                    "option_name": opt["name"],
                    "order": opt["order"],
                    "is_enterprise": False,
                    "benefit_names": bnames,
                    "price": opt["price"],
                })

        if not numbered:
            await update.message.reply_text("Tidak ada pilihan paket.")
            return ConversationHandler.END

        keyboard = []
        for i, p in enumerate(numbered):
            label = f"{i+1}. {p['option_name']} — Rp{p['price']:,}"
            keyboard.append([InlineKeyboardButton(label, callback_data=f"ab_pkg_add|{number}|{i}")])
        keyboard.append([InlineKeyboardButton("◀ Batal", callback_data=f"ab_packages|{number}")])

        # Simpan payload ke memori; callback_data hanya boleh max 64 byte (limit Telegram).
        context.user_data["pending_packages"] = numbered

        # Safety net: pastikan setiap tombol dibawah 64 byte.
        for row in keyboard:
            for btn in row:
                if len(btn.callback_data.encode("utf-8")) > 64:
                    raise RuntimeError(f"callback_data >64 byte: {btn.callback_data[:64]}...")

        await update.message.reply_text(
            f"*{fname}*\nPilih paket yang akan didaftarkan:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return ConversationHandler.END
    except Exception as e:
        await update.message.reply_text(f"❌ Error: `{e}`", parse_mode="Markdown")
        return ConversationHandler.END


# ────────────────────────────────────────────────────────────────────
# Text input untuk edit angka
# ────────────────────────────────────────────────────────────────────

async def handle_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Wrapper debug. [TEMP-DEBUG] — kembalikan ke isi lama setelah pengujian."""
    try:
        return await _handle_text_input(update, context)
    except Exception as err:
        _dbg_err("text_input", err, context, update)
        try:
            await update.message.reply_text(f"❌ Error: `{err}`", parse_mode="Markdown")
        except Exception:
            pass


async def _handle_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "edit_number" not in context.user_data or "edit_field" not in context.user_data:
        return

    number = context.user_data.pop("edit_number")
    field = context.user_data.pop("edit_field")
    try:
        value = int(update.message.text.strip())
        if field == "interval_minutes":
            value = max(1, value)
        elif field in ("threshold_mb", "buy_delay_seconds", "max_buy"):
            value = max(0, value)
        AutoBuyInstance.update_entry(number, **{field: value})
        await update.message.reply_text(f"✅ {field} diubah menjadi `{value}`.", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Harus berupa angka.")


# ────────────────────────────────────────────────────────────────────
# Auto Refresh Token Menu
# ────────────────────────────────────────────────────────────────────

async def refresh_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    is_on = AutoBuyInstance.is_refresh_running()
    entries = AutoBuyInstance.get_all()
    lines = ["*🔄 Auto Refresh Token*\n", f"Status: {'🟢 JALAN' if is_on else '🔴 MATI'}"]
    lines.append(f"Interval: setiap 55 menit\n")
    if entries:
        lines.append("Nomor yang di-refresh:")
        for e in entries:
            st = "✅" if e.get("active", True) else "⛔"
            lines.append(f"{st} `{e['number']}`")
    else:
        lines.append("Belum ada nomor terdaftar.")

    keyboard = []
    if is_on:
        keyboard.append([InlineKeyboardButton("⏹ Hentikan", callback_data="ref_stop")])
    else:
        keyboard.append([InlineKeyboardButton("▶️ Mulai", callback_data="ref_start")])
    keyboard.append([InlineKeyboardButton("🔄 Refresh Sekarang", callback_data="ref_now")])
    keyboard.append([InlineKeyboardButton("◀ Kembali", callback_data="main_menu")])

    await update.callback_query.edit_message_text(
        "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def manual_refresh_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from app.client.ciam import get_new_token
    entries = AutoBuyInstance.get_all()
    if not entries:
        await update.callback_query.edit_message_text("Tidak ada nomor terdaftar.")
        return

    msg = await update.callback_query.edit_message_text("⏳ Refresh token semua nomor...")
    success = 0
    fail = 0
    for entry in entries:
        number = entry["number"]
        rt = next((r for r in AuthInstance.refresh_tokens if r["number"] == number), None)
        if not rt:
            fail += 1
            continue
        try:
            new = get_new_token(AuthInstance.api_key, rt["refresh_token"], rt.get("subscriber_id", ""))
            if new and "refresh_token" in new:
                rt["refresh_token"] = new["refresh_token"]
                AuthInstance.write_tokens_to_file()
                success += 1
            else:
                fail += 1
        except Exception:
            fail += 1

    await msg.edit_text(f"✅ {success} berhasil, ❌ {fail} gagal.")


# ────────────────────────────────────────────────────────────────────
# Beli Manual
# ────────────────────────────────────────────────────────────────────

async def buy_now_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    entries = AutoBuyInstance.get_all()
    if not entries:
        await update.callback_query.edit_message_text("Belum ada entry Auto Buy. Daftarkan dulu.")
        return

    keyboard = []
    for e in entries:
        pkgs = e.get("packages", [])
        label = f"{e['number']} ({len(pkgs)} paket)"
        keyboard.append([InlineKeyboardButton(label, callback_data=f"bn_select|{e['number']}")])
    keyboard.append([InlineKeyboardButton("◀ Kembali", callback_data="main_menu")])

    await update.callback_query.edit_message_text(
        "Pilih nomor untuk beli manual:", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def buy_now_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("bn_select|"):
        number = int(data.split("|")[1])
        e = AutoBuyInstance.get_by_number(number)
        if not e or not e.get("packages"):
            await query.edit_message_text("Tidak ada paket untuk nomor ini.")
            return

        context.user_data["buy_number"] = number
        keyboard = []
        for i, p in enumerate(e["packages"]):
            keyboard.append([
                InlineKeyboardButton(
                    f"{i+1}. {p.get('option_name', '?')}",
                    callback_data=f"bn_buy|{number}|{i}|1",
                )
            ])
        keyboard.append([InlineKeyboardButton("◀ Batal", callback_data="buynow")])
        await query.edit_message_text(
            "Pilih paket:", reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data.startswith("bn_buy|"):
        parts = data.split("|")
        number, idx, count = int(parts[1]), int(parts[2]), int(parts[3])
        e = AutoBuyInstance.get_by_number(number)
        if not e or idx >= len(e["packages"]):
            await query.edit_message_text("Paket tidak valid.")
            return

        await query.edit_message_text(f"⏳ Membeli `{e['packages'][idx]['option_name']}` untuk `{number}`...", parse_mode="Markdown")

        AuthInstance.set_active_user(number)
        active = AuthInstance.get_active_user()
        if not active:
            await query.edit_message_text("❌ Gagal ambil token.")
            return

        temp = copy.copy(e)
        temp["packages"] = [e["packages"][idx]]
        try:
            done = AutoBuyInstance.do_purchase(AuthInstance.api_key, active["tokens"], temp, count=count)
            await query.edit_message_text(f"{'✅' if done > 0 else '❌'} {done}/{count} berhasil.")
        except Exception as ex:
            await query.edit_message_text(f"❌ Error: `{ex}`", parse_mode="Markdown")


# ────────────────────────────────────────────────────────────────────
# Autobuy slash command
# ────────────────────────────────────────────────────────────────────

async def autobuy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("🚫 Akses ditolak.")
        return
    # Simulasi callback
    update.callback_query = None
    text, reply_markup = _main_menu()
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=reply_markup)


# ────────────────────────────────────────────────────────────────────
# Main
# ────────────────────────────────────────────────────────────────────

def main():
    app = Application.builder().token(BOT_TOKEN).build()

    login_conv = ConversationHandler(
        entry_points=[
            CommandHandler("login", login_start),
            CallbackQueryHandler(login_start, pattern="^login$"),
        ],
        states={
            ST_WAIT_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, login_phone)],
            ST_WAIT_OTP: [CommandHandler("otp", login_otp)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    app.add_handler(login_conv)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("log", log_cmd))
    app.add_handler(CommandHandler("autobuy", autobuy_cmd))
    app.add_handler(CommandHandler("buynow", autobuy_cmd))

    # [TEMP-DEBUG] command error visibility — hapus saat pengujian selesai.
    app.add_handler(CommandHandler("dbgerror", dbg_error_cmd))
    app.add_handler(CommandHandler("dbgclear", dbg_clear_cmd))

    # Callback routing
    app.add_handler(CallbackQueryHandler(ab_register_config, pattern="^ab_register_sel\\|"))
    app.add_handler(CallbackQueryHandler(ab_method_menu, pattern="^ab_method_menu\\|"))
    app.add_handler(CallbackQueryHandler(callback_router))

    # Text input untuk family code / edit field
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_family_code), group=1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_input), group=2)

    print("[Bot] Starting...")
    app.run_polling()


if __name__ == "__main__":
    main()
