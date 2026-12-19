import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import html
import re
import sqlite3
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from telegram import (
    BotCommand,
    BotCommandScopeChat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonCommands,
    Update,
)
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ========= Final Settings =========
BOT_TOKEN = "9258570066:AAG8p0pM4fydXN_Zl3R_qeqzeXVsL4qAqC4"
LOG_CHANNEL_ID = -1005633002534
OWNER_ID = 8707763476
OWNER_USERNAME = "rabithakurx"
GROUP_LINK = "https://t.me/+C0Xyii6qOtpjMzA1"
DB_FILE = "logs.db"
# ==================================

IST = timezone(timedelta(hours=5, minutes=30))
REASON_TTL_SECONDS = 30
recent_reasons = {}
user_appeal_state = {}
support_waiting = set()
support_msg_map = {}
user_reply_map = {}

broadcast_waiting = set()
broadcast_pending = {}

_SMALL_CAPS_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"
)

def to_small_caps(text: str) -> str:
    return text.translate(_SMALL_CAPS_MAP)

def format_broadcast_html(raw_text: str) -> str:
    stripped = raw_text.strip()
    # Agar user ne pehle se <blockquote> likha ho
    if stripped.lower().startswith("<blockquote") and stripped.lower().endswith("</blockquote>"):
        inner = re.sub(r"^<blockquote[^>]*>", "", stripped, flags=re.IGNORECASE)
        inner = re.sub(r"</blockquote>$", "", inner, flags=re.IGNORECASE).strip()
        return f"<blockquote>{html.escape(to_small_caps(inner))}</blockquote>"
    # Agar user ne ">" quote se shuru kiya ho
    if stripped.startswith(">"):
        inner = re.sub(r"^>+\s*", "", stripped, flags=re.MULTILINE).strip()
        return f"<blockquote>{html.escape(to_small_caps(inner))}</blockquote>"
    # Normal text ko automatic small caps + blockquote
    return f"<blockquote>{html.escape(to_small_caps(stripped))}</blockquote>"

def save_known_group(chat_id: int) -> None:
    if chat_id >= 0:
        return
    conn = sqlite3.connect(DB_FILE)
    conn.execute("INSERT OR IGNORE INTO known_groups (chat_id) VALUES (?)", (chat_id,))
    conn.execute("CREATE TABLE IF NOT EXISTS known_groups (chat_id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()

def get_known_groups():
    conn = sqlite3.connect(DB_FILE)
    rows = conn.execute("SELECT chat_id FROM known_groups").fetchall()
    conn.close()
    return [r[0] for r in rows]


CMD_PATTERN = re.compile(
    r"^[!/\.](?P<cmd>(?:[dst]?banp?|[ds]?kickp?|[dst]?mutep?|unbanp?|unmutep?))(?:@\w+)?(?:\s+(?P<args>.+))?$",
    re.IGNORECASE | re.DOTALL,
)
APPROVE_PATTERN = re.compile(
    r"^[!/\.](?P<cmd>unapprovep?|approvep?)(?:@\w+)?(?:\s+(?P<args>.+))?$",
    re.IGNORECASE | re.DOTALL,
)
DURATION_PATTERN = re.compile(r"^\d+[smhdw]$", re.IGNORECASE)


def now_ist() -> str:
    return datetime.now(IST).strftime("%d-%m-%Y %I:%M:%S %p IST")


def blue_btn(text: str, **kwargs) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, api_kwargs={"style": "primary"}, **kwargs)


def green_btn(text: str, **kwargs) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, api_kwargs={"style": "success"}, **kwargs)


def init_db() -> None:
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS action_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_id INTEGER NOT NULL,
            action_type TEXT NOT NULL,
            reason TEXT,
            actor_name TEXT,
            actor_id INTEGER,
            issuer_name TEXT,
            issuer_id INTEGER,
            ts INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def save_action_log(
    target_id: int,
    action_type: str,
    reason: str,
    actor_name: str,
    actor_id: int,
    issuer_name: str,
    issuer_id: int,
) -> None:
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        "DELETE FROM action_logs WHERE target_id = ? AND action_type = ?",
        (target_id, action_type),
    )
    conn.execute(
        """
        INSERT INTO action_logs (target_id, action_type, reason, actor_name, actor_id, issuer_name, issuer_id, ts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (target_id, action_type, reason, actor_name, actor_id, issuer_name, issuer_id, int(time.time())),
    )
    conn.commit()
    conn.close()


def clear_action_log(target_id: int, action_type: str) -> None:
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        "DELETE FROM action_logs WHERE target_id = ? AND action_type = ?",
        (target_id, action_type),
    )
    conn.commit()
    conn.close()


def get_latest_log(target_id: int, action_type: str):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.execute(
        """
        SELECT reason, actor_name, actor_id, issuer_name, issuer_id
        FROM action_logs
        WHERE target_id = ? AND action_type = ?
        ORDER BY id DESC LIMIT 1
        """,
        (target_id, action_type),
    )
    row = cur.fetchone()
    conn.close()
    return row


def owner_url() -> str:
    if OWNER_USERNAME.strip():
        return f"https://t.me/{OWNER_USERNAME.strip()}"
    return f"tg://user?id={OWNER_ID}"


def mention_only(user) -> str:
    if not user:
        return "Uɴᴋɴᴏᴡɴ"
    name = html.escape(user.full_name or "User")
    if getattr(user, "username", None):
        return f'<a href="https://t.me/{user.username}">{name}</a>'
    return f'<a href="tg://user?id={user.id}">{name}</a>'


def id_link(user_id, username=None) -> str:
    if username:
        return f'<a href="https://t.me/{username}"><code>{user_id}</code></a>'
    return f'<a href="tg://user?id={user_id}"><code>{user_id}</code></a>'


def can_send_flag(member) -> bool:
    if member.status != ChatMemberStatus.RESTRICTED:
        return True
    direct = getattr(member, "can_send_messages", None)
    if direct is False:
        return False
    perms = getattr(member, "permissions", None)
    if perms is not None and getattr(perms, "can_send_messages", None) is False:
        return False
    if direct is None and (perms is None or getattr(perms, "can_send_messages", None) is None):
        return False
    return True


def start_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            blue_btn("Aᴘᴘᴇᴀʟ", callback_data="appeal_menu"),
            blue_btn("Sᴜᴘᴘᴏʀᴛ", callback_data="support_start"),
        ],
        [
            green_btn("Jᴏɪɴ Oᴜʀ Gʀᴏᴜᴘ", url=GROUP_LINK),
        ],
    ])


def appeal_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [blue_btn("Aᴘᴘᴇᴀʟ ꜰᴏʀ ʙᴀɴ", callback_data="appeal_type:BAN")],
        [blue_btn("Aᴘᴘᴇᴀʟ ꜰᴏʀ ᴍᴜᴛᴇ", callback_data="appeal_type:MUTE")],
        [blue_btn("Oᴛʜᴇʀ", callback_data="appeal_type:OTHER")],
        [blue_btn("Bᴀᴄᴋ", callback_data="appeal_back")],
    ])


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [blue_btn("Bᴀᴄᴋ", callback_data="appeal_menu")],
    ])


def start_text(user) -> str:
    return (
        f"<blockquote>👋 <b>Hᴇʟʟᴏ {mention_only(user)},</b>\n\n"
        f"Wᴇʟᴄᴏᴍᴇ ᴛᴏ <b>Pʀɪᴠᴀᴄʏ Hᴜʙ Lᴏɢꜱ</b>.\n\n"
        f"Iꜰ ʏᴏᴜ ᴡᴇʀᴇ ʙᴀɴɴᴇᴅ ᴏʀ ᴍᴜᴛᴇᴅ ɪɴ ᴛʜᴇ ɢʀᴏᴜᴘ, "
        f"ᴛᴀᴘ <b>Aᴘᴘᴇᴀʟ</b> ʙᴇʟᴏᴡ ᴛᴏ ᴄʜᴇᴄᴋ ʏᴏᴜʀ ʀᴇᴀꜱᴏɴ ᴏʀ ᴄᴏɴᴛᴀᴄᴛ <b>Sᴜᴘᴘᴏʀᴛ</b>.</blockquote>"
    )



async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.id != OWNER_ID:
        return
    broadcast_waiting.discard(user.id)
    kb = InlineKeyboardMarkup([
        [blue_btn("Bʀᴏᴀᴅᴄᴀꜱᴛ", callback_data="admin_broadcast")],
    ])
    await msg.reply_text(
        "<blockquote>👑 <b>Aᴅᴍɪɴ ᴘᴀɴᴇʟ</b>\n\n"
        "Cʟɪᴄᴋ <b>Bʀᴏᴀᴅᴄᴀꜱᴛ</b> ʙᴇʟᴏᴡ ᴛᴏ ꜱᴇɴᴅ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴛᴏ ᴀʟʟ ɢʀᴏᴜᴘꜱ.</blockquote>",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return
    if context.args and context.args[0].lower() == "support":
        user_appeal_state.pop(user.id, None)
        support_waiting.add(user.id)
        await msg.reply_text(
            "<blockquote>💬 <b>Sᴜᴘᴘᴏʀᴛ</b>\n\n"
            "Pʟᴇᴀꜱᴇ ᴛʏᴘᴇ ʏᴏᴜʀ ɪꜱꜱᴜᴇ, ᴄᴏᴍᴘʟᴀɪɴᴛ ᴏʀ ᴍᴇꜱꜱᴀɢᴇ ʙᴇʟᴏᴡ.\n"
            "Oᴜʀ ᴛᴇᴀᴍ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ʏᴏᴜ ʜᴇʀᴇ ᴅɪʀᴇᴄᴛʟʏ.</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[blue_btn("Bᴀᴄᴋ", callback_data="appeal_back")]]),
        )
        return
    user_appeal_state.pop(user.id, None)
    support_waiting.discard(user.id)
    await msg.reply_text(
        start_text(user),
        parse_mode=ParseMode.HTML,
        reply_markup=start_keyboard(),
        disable_web_page_preview=True,
    )



async def cmd_support(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return

    bot_username = context.bot.username
    # Group me ho to blue button bhejo jo bot ke DM me open ho
    if update.effective_chat and update.effective_chat.type in ("group", "supergroup"):
        kb = InlineKeyboardMarkup([
            [blue_btn("Sᴜᴘᴘᴏʀᴛ", url=f"https://t.me/{bot_username}?start=support")]
        ])
        await msg.reply_text(
            "<blockquote>💬 <b>Sᴜᴘᴘᴏʀᴛ</b>\n\n"
            "Cʟɪᴄᴋ ᴛʜᴇ ʙᴜᴛᴛᴏɴ ʙᴇʟᴏᴡ ᴛᴏ ᴏᴘᴇɴ ʙᴏᴛ DM ᴀɴᴅ ꜱᴇɴᴅ ʏᴏᴜʀ ɪꜱꜱᴜᴇ.</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
    else:
        # Agar direct DM me /support likhe to seedha support mode on
        user_appeal_state.pop(user.id, None)
        support_waiting.add(user.id)
        await msg.reply_text(
            "<blockquote>💬 <b>Sᴜᴘᴘᴏʀᴛ</b>\n\n"
            "Pʟᴇᴀꜱᴇ ᴛʏᴘᴇ ʏᴏᴜʀ ɪꜱꜱᴜᴇ, ᴄᴏᴍᴘʟᴀɪɴᴛ ᴏʀ ᴍᴇꜱꜱᴀɢᴇ ʙᴇʟᴏᴡ.\n"
            "Oᴜʀ ᴛᴇᴀᴍ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ʏᴏᴜ ʜᴇʀᴇ ᴅɪʀᴇᴄᴛʟʏ.</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[blue_btn("Bᴀᴄᴋ", callback_data="appeal_back")]]),
        )


async def cmd_appeal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return
    user_appeal_state.pop(user.id, None)
    text = (
        "<blockquote><b>Aᴘᴘᴇᴀʟ ᴄᴇɴᴛᴇʀ</b>\n\n"
        "Pʟᴇᴀꜱᴇ ᴄʜᴏᴏꜱᴇ ʏᴏᴜʀ ᴀᴘᴘᴇᴀʟ ᴛʏᴘᴇ ʙᴇʟᴏᴡ:</blockquote>"
    )
    await msg.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=appeal_menu_keyboard(),
    )



async def handle_broadcast_send_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.from_user:
        return
    await query.answer("Sending broadcast...")
    user = query.from_user
    if user.id != OWNER_ID:
        return

    formatted = broadcast_pending.pop(user.id, None)
    if not formatted:
        await context.bot.send_message(
            chat_id=OWNER_ID,
            text="<blockquote>⚠️ <b>Nᴏ ᴘᴇɴᴅɪɴɢ ʙʀᴏᴀᴅᴄᴀꜱᴛ ꜰᴏᴜɴᴅ.</b>\n"
            "Pʟᴇᴀꜱᴇ ᴛʀʏ /admin → Bʀᴏᴀᴅᴄᴀꜱᴛ ᴀɢᴀɪɴ.</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    groups = get_known_groups()
    if not groups:
        await context.bot.send_message(
            chat_id=OWNER_ID,
            text="<blockquote>⚠️ <b>Kᴏɪ ɢʀᴏᴜᴘ ꜱᴀᴠᴇ ɴᴀʜɪ ʜᴀɪ (0 groups).</b>\n\n"
            "Aᴘɴᴇ ʜᴀʀ ɢʀᴏᴜᴘ ᴍᴇ 1 ᴍᴇꜱꜱᴀɢᴇ (ᴊᴀɪꜱᴇ <code>hi</code>) ʙʜᴇᴊᴏ ᴛᴀᴋɪ ʙᴏᴛ ɢʀᴏᴜᴘ ID ꜱᴀᴠᴇ ᴋᴀʀ ʟᴇ.</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    sent_ok = 0
    sent_fail = 0
    errors = []
    for gid in groups:
        try:
            sent_msg = await context.bot.send_message(
                chat_id=gid,
                text=formatted,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
            try:
                await context.bot.pin_chat_message(
                    chat_id=gid,
                    message_id=sent_msg.message_id,
                    disable_notification=False,
                )
            except Exception as pe:
                errors.append(f"{gid} pin error: {pe}")
            sent_ok += 1
        except Exception as e:
            sent_fail += 1
            errors.append(f"{gid}: {e}")

    report = (
        f"<blockquote>✅ <b>Bʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇ!</b>\n\n"
        f"<b>Gʀᴏᴜᴘꜱ ꜰᴏᴜɴᴅ:</b> {len(groups)}\n"
        f"<b>Sᴇɴᴛ & Pɪɴɴᴇᴅ:</b> {sent_ok}\n"
        f"<b>Fᴀɪʟᴇᴅ:</b> {sent_fail}</blockquote>"
    )
    if errors:
        err_text = html.escape("\n".join(errors[:5]))
        report += f"\n<blockquote><b>Eʀʀᴏʀꜱ:</b>\n{err_text}</blockquote>"
    await context.bot.send_message(chat_id=OWNER_ID, text=report, parse_mode=ParseMode.HTML)


async def handle_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.from_user:
        return
    await query.answer()

    data = query.data or ""
    user = query.from_user

    if data == "appeal_menu":
        user_appeal_state.pop(user.id, None)
        support_waiting.discard(user.id)
        text = (
            "<blockquote><b>Aᴘᴘᴇᴀʟ ᴄᴇɴᴛᴇʀ</b>\n\n"
            "Pʟᴇᴀꜱᴇ ᴄʜᴏᴏꜱᴇ ʏᴏᴜʀ ᴀᴘᴘᴇᴀʟ ᴛʏᴘᴇ ʙᴇʟᴏᴡ:</blockquote>"
        )
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=appeal_menu_keyboard(),
        )

    elif data == "support_start":
        user_appeal_state.pop(user.id, None)
        support_waiting.add(user.id)
        text = (
            "<blockquote>💬 <b>Sᴜᴘᴘᴏʀᴛ</b>\n\n"
            "Pʟᴇᴀꜱᴇ ᴛʏᴘᴇ ʏᴏᴜʀ ɪꜱꜱᴜᴇ, ᴄᴏᴍᴘʟᴀɪɴᴛ ᴏʀ ᴍᴇꜱꜱᴀɢᴇ ʙᴇʟᴏᴡ.\n"
            "Oᴜʀ ᴛᴇᴀᴍ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ʏᴏᴜ ʜᴇʀᴇ ᴅɪʀᴇᴄᴛʟʏ.</blockquote>"
        )
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[blue_btn("Bᴀᴄᴋ", callback_data="appeal_back")]]),
        )

    elif data == "admin_broadcast":
        if user.id != OWNER_ID:
            return
        broadcast_waiting.add(user.id)
        await query.edit_message_text(
            "<blockquote>📢 <b>Bʀᴏᴀᴅᴄᴀꜱᴛ</b>\n\n"
            "Sᴇɴᴅ ʏᴏᴜʀ ᴍᴇꜱꜱᴀɢᴇ ʙᴇʟᴏᴡ.\n"
            "Iᴛ ᴡɪʟʟ ʙᴇ ꜱᴇɴᴛ ᴛᴏ ᴀʟʟ ɢʀᴏᴜᴘꜱ ɪɴ <b>ꜱᴍᴀʟʟ ᴄᴀᴘꜱ</b> ᴀɴᴅ <b>ǫᴜᴏᴛᴇ</b> ꜰᴏʀᴍᴀᴛ.</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[blue_btn("Cᴀɴᴄᴇʟ", callback_data="admin_cancel")]]),
        )

    elif data == "admin_broadcast_send":
        if user.id != OWNER_ID:
            return
        formatted = broadcast_pending.pop(user.id, None)
        if not formatted:
            await query.edit_message_text(
                "<blockquote>⚠️ <b>Nᴏ ᴘᴇɴᴅɪɴɢ ʙʀᴏᴀᴅᴄᴀꜱᴛ ꜰᴏᴜɴᴅ.</b></blockquote>",
                parse_mode=ParseMode.HTML,
            )
            return
        groups = get_known_groups()
        if not groups:
            await query.edit_message_text(
                "<blockquote>⚠️ <b>Nᴏ ɢʀᴏᴜᴘꜱ ꜰᴏᴜɴᴅ ʏᴇᴛ.</b>\n"
                "Sᴇɴᴅ ᴀ ᴍᴇꜱꜱᴀɢᴇ ɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘ ꜰɪʀꜱᴛ ꜱᴏ ᴛʜᴇ ʙᴏᴛ ꜱᴀᴠᴇꜱ ɪᴛ.</blockquote>",
                parse_mode=ParseMode.HTML,
            )
            return
        sent_ok = 0
        sent_fail = 0
        for gid in groups:
            try:
                sent_msg = await context.bot.send_message(
                    chat_id=gid,
                    text=formatted,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
                try:
                    await context.bot.pin_chat_message(
                        chat_id=gid,
                        message_id=sent_msg.message_id,
                        disable_notification=False,
                    )
                except Exception:
                    pass
                sent_ok += 1
            except Exception as e:
                print(f"[ERROR] Broadcast failed for {gid}: {e}")
                sent_fail += 1
                await context.bot.send_message(
                    chat_id=OWNER_ID,
                    text=f"<blockquote>⚠️ <b>Fᴀɪʟᴇᴅ ɪɴ {gid}:</b>\n{html.escape(str(e))}</blockquote>",
                    parse_mode=ParseMode.HTML,
                )
        await query.edit_message_text(
            f"<blockquote>✅ <b>Bʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇ!</b>\n\n"
            f"<b>Gʀᴏᴜᴘꜱ ꜰᴏᴜɴᴅ:</b> {len(groups)}\n"
            f"<b>Sᴇɴᴛ & Pɪɴɴᴇᴅ:</b> {sent_ok}\n"
            f"<b>Fᴀɪʟᴇᴅ:</b> {sent_fail}</blockquote>",
            parse_mode=ParseMode.HTML,
        )

    elif data == "admin_cancel":
        if user.id != OWNER_ID:
            return
        broadcast_waiting.discard(user.id)
        await query.edit_message_text(
            "<blockquote>❌ <b>Bʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴀɴᴄᴇʟʟᴇᴅ.</b></blockquote>",
            parse_mode=ParseMode.HTML,
        )

    elif data == "appeal_back":
        user_appeal_state.pop(user.id, None)
        support_waiting.discard(user.id)
        await query.edit_message_text(
            start_text(user),
            parse_mode=ParseMode.HTML,
            reply_markup=start_keyboard(),
            disable_web_page_preview=True,
        )

    elif data == "appeal_type:BAN":
        user_appeal_state[user.id] = "BAN"
        text = (
            "<blockquote><b>Aᴘᴘᴇᴀʟ ꜰᴏʀ ʙᴀɴ</b>\n\n"
            "Pʟᴇᴀꜱᴇ ꜱᴇɴᴅ ʏᴏᴜʀ <b>Uꜱᴇʀ ɪᴅ</b> ʙᴇʟᴏᴡ ᴛᴏ ᴄʜᴇᴄᴋ ʏᴏᴜʀ ʙᴀɴ ʀᴇᴀꜱᴏɴ.</blockquote>"
        )
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_menu_keyboard(),
        )

    elif data == "appeal_type:MUTE":
        user_appeal_state[user.id] = "MUTE"
        text = (
            "<blockquote><b>Aᴘᴘᴇᴀʟ ꜰᴏʀ ᴍᴜᴛᴇ</b>\n\n"
            "Pʟᴇᴀꜱᴇ ꜱᴇɴᴅ ʏᴏᴜʀ <b>Uꜱᴇʀ ɪᴅ</b> ʙᴇʟᴏᴡ ᴛᴏ ᴄʜᴇᴄᴋ ʏᴏᴜʀ ᴍᴜᴛᴇ ʀᴇᴀꜱᴏɴ.</blockquote>"
        )
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_menu_keyboard(),
        )

    elif data == "appeal_type:OTHER":
        user_appeal_state.pop(user.id, None)
        text = (
            "<blockquote><b>Oᴛʜᴇʀ</b>\n\n"
            "Cʜᴏᴏꜱᴇ <b>Sᴜᴘᴘᴏʀᴛ</b> ᴛᴏ ᴄʜᴀᴛ ʜᴇʀᴇ ᴡɪᴛʜ ᴛʜᴇ ꜱᴛᴀꜰꜰ, "
            "ᴏʀ <b>Oᴡɴᴇʀ</b> ᴛᴏ ᴄᴏɴᴛᴀᴄᴛ ᴛʜᴇ ᴏᴡɴᴇʀ ᴅɪʀᴇᴄᴛʟʏ:</blockquote>"
        )
        kb = InlineKeyboardMarkup([
            [
                blue_btn("Sᴜᴘᴘᴏʀᴛ", callback_data="support_start"),
                blue_btn("Oᴡɴᴇʀ", url=owner_url()),
            ],
            [blue_btn("Bᴀᴄᴋ", callback_data="appeal_menu")],
        ])
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )


async def handle_appeal_id_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat or chat.type != "private" or not msg.text:
        return

    if user.id not in user_appeal_state:
        return

    action_type = user_appeal_state[user.id]
    raw_id = msg.text.strip()

    if not raw_id.isdigit():
        await msg.reply_text(
            "<blockquote>❌ <b>Iɴᴠᴀʟɪᴅ ɪᴅ!</b>\n\nPʟᴇᴀꜱᴇ ꜱᴇɴᴅ ᴀ ᴠᴀʟɪᴅ ɴᴜᴍᴇʀɪᴄ <b>Uꜱᴇʀ ɪᴅ</b>.</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_menu_keyboard(),
        )
        return

    target_id = int(raw_id)
    user_appeal_state.pop(user.id, None)

    row = get_latest_log(target_id, action_type)
    label = "Bᴀɴ" if action_type == "BAN" else "Mᴜᴛᴇ"

    if not row:
        not_msg = (
            "<blockquote>✅ <b>Yᴏᴜ ᴀʀᴇ ɴᴏᴛ ᴍᴜᴛᴇᴅ!</b>\n\n"
            "Nᴏ ᴀᴄᴛɪᴠᴇ ᴍᴜᴛᴇ ʀᴇᴄᴏʀᴅ ᴡᴀꜱ ꜰᴏᴜɴᴅ ꜰᴏʀ ᴛʜɪꜱ ɪᴅ.</blockquote>"
            if action_type == "MUTE"
            else "<blockquote>✅ <b>Yᴏᴜ ᴀʀᴇ ɴᴏᴛ ʙᴀɴɴᴇᴅ!</b>\n\n"
            "Nᴏ ᴀᴄᴛɪᴠᴇ ʙᴀɴ ʀᴇᴄᴏʀᴅ ᴡᴀꜱ ꜰᴏᴜɴᴅ ꜰᴏʀ ᴛʜɪꜱ ɪᴅ.</blockquote>"
        )
        await msg.reply_text(
            not_msg,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [blue_btn("Cᴏɴᴛᴀᴄᴛ ᴏᴡɴᴇʀ", url=owner_url())],
                [blue_btn("Bᴀᴄᴋ", callback_data="appeal_menu")],
            ]),
        )
        return

    reason, actor_name, actor_id, issuer_name, issuer_id = row
    reason_disp = html.escape(reason) if reason else "Nᴏ ʀᴇᴀꜱᴏɴ ᴘʀᴏᴠɪᴅᴇᴅ"

    contact_id = issuer_id or actor_id or OWNER_ID
    contact_name = html.escape(issuer_name or actor_name or "Admin")

    text = (
        f"<blockquote><b>{label} ᴅᴇᴛᴀɪʟꜱ</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>Uꜱᴇʀ ɪᴅ:</b> {id_link(target_id)}\n"
        f"<b>Aᴄᴛɪᴏɴ ʙʏ:</b> <a href=\"tg://user?id={contact_id}\">{contact_name}</a>\n"
        f"<b>Rᴇᴀꜱᴏɴ:</b> {reason_disp}</blockquote>"
    )

    kb = InlineKeyboardMarkup([
        [blue_btn("Cᴏɴᴛᴀᴄᴛ ᴀᴅᴍɪɴ", url=f"tg://user?id={contact_id}")],
        [blue_btn("Bᴀᴄᴋ", callback_data="appeal_menu")],
    ])

    await msg.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
        disable_web_page_preview=True,
    )



async def handle_broadcast_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat or chat.type != "private":
        return
    if user.id != OWNER_ID or user.id not in broadcast_waiting:
        return
    if not msg.text or msg.text.startswith("/"):
        return

    broadcast_waiting.discard(user.id)
    formatted = format_broadcast_html(msg.text)
    broadcast_pending[user.id] = formatted
    kb = InlineKeyboardMarkup([
        [
            green_btn("Sᴇɴᴅ", callback_data="admin_broadcast_send"),
            blue_btn("Cᴀɴᴄᴇʟ", callback_data="admin_cancel"),
        ]
    ])
    await msg.reply_text(
        f"<blockquote>👀 <b>Pʀᴇᴠɪᴇᴡ:</b></blockquote>\n{formatted}",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
        disable_web_page_preview=True,
    )


async def handle_support_relay(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat or chat.type != "private":
        return

    # OWNER BROADCAST MODE
    if user.id == OWNER_ID and user.id in broadcast_waiting and msg.text:
        broadcast_waiting.discard(user.id)
        groups = get_known_groups()
        if not groups:
            await msg.reply_text(
                "<blockquote>⚠️ <b>Nᴏ ɢʀᴏᴜᴘꜱ ꜰᴏᴜɴᴅ ʏᴇᴛ.</b>\n"
                "Sᴇɴᴅ ᴀ ᴍᴇꜱꜱᴀɢᴇ ɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘ ꜰɪʀꜱᴛ ꜱᴏ ᴛʜᴇ ʙᴏᴛ ꜱᴀᴠᴇꜱ ɪᴛ.</blockquote>",
                parse_mode=ParseMode.HTML,
            )
            return
        formatted = format_broadcast_html(msg.text)
        sent_ok = 0
        sent_fail = 0
        for gid in groups:
            try:
                sent_msg = await context.bot.send_message(
                    chat_id=gid,
                    text=formatted,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
                try:
                    await context.bot.pin_chat_message(
                        chat_id=gid,
                        message_id=sent_msg.message_id,
                        disable_notification=False,
                    )
                except Exception:
                    pass
                sent_ok += 1
            except Exception:
                sent_fail += 1
        await msg.reply_text(
            f"<blockquote>✅ <b>Bʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇ!</b>\n\n"
            f"<b>Sᴇɴᴛ:</b> {sent_ok}\n"
            f"<b>Fᴀɪʟᴇᴅ:</b> {sent_fail}</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    if user.id == OWNER_ID and msg.reply_to_message:
        replied_id = msg.reply_to_message.message_id
        target_uid = support_msg_map.get(replied_id)
        if target_uid:
            try:
                header = "<blockquote>📩 <b>Rᴇᴘʟʏ ꜰʀᴏᴍ Sᴜᴘᴘᴏʀᴛ:</b></blockquote>\n"
                if msg.text:
                    sent_to_user = await context.bot.send_message(
                        chat_id=target_uid,
                        text=f"{header}{html.escape(msg.text)}",
                        parse_mode=ParseMode.HTML,
                    )
                else:
                    await context.bot.send_message(
                        chat_id=target_uid,
                        text=header,
                        parse_mode=ParseMode.HTML,
                    )
                    sent_to_user = await msg.copy(chat_id=target_uid)
                user_reply_map[sent_to_user.message_id] = target_uid
                await msg.reply_text("<blockquote>✅ <b>Rᴇᴘʟʏ ꜱᴇɴᴛ ᴛᴏ ᴜꜱᴇʀ!</b></blockquote>", parse_mode=ParseMode.HTML)
            except Exception as e:
                await msg.reply_text(
                    f"<blockquote>❌ <b>Fᴀɪʟᴇᴅ:</b> {html.escape(str(e))}</blockquote>",
                    parse_mode=ParseMode.HTML,
                )
            return

    is_replying_to_support = (
        msg.reply_to_message is not None
        and msg.reply_to_message.message_id in user_reply_map
    )

    if user.id in support_waiting or is_replying_to_support:
        support_waiting.discard(user.id)
        try:
            tag_label = "Nᴇᴡ Rᴇᴘʟʏ ꜰʀᴏᴍ Uꜱᴇʀ" if is_replying_to_support else "Nᴇᴡ Sᴜᴘᴘᴏʀᴛ Mᴇꜱꜱᴀɢᴇ"
            header = (
                f"<blockquote>💬 <b>{tag_label}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"<b>Uꜱᴇʀ:</b> {mention_only(user)}\n"
                f"<b>Iᴅ:</b> {id_link(user.id, user.username)}\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"<i>Rᴇᴘʟʏ ᴛᴏ ᴛʜɪꜱ ᴍᴇꜱꜱᴀɢᴇ ᴛᴏ ᴀɴꜱᴡᴇʀ.</i></blockquote>"
            )
            sent_header = await context.bot.send_message(
                chat_id=OWNER_ID,
                text=header,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
            support_msg_map[sent_header.message_id] = user.id

            if msg.text:
                sent_msg = await context.bot.send_message(
                    chat_id=OWNER_ID,
                    text=f"<blockquote>{html.escape(msg.text)}</blockquote>",
                    parse_mode=ParseMode.HTML,
                    reply_to_message_id=sent_header.message_id,
                )
            else:
                sent_msg = await msg.copy(
                    chat_id=OWNER_ID,
                    reply_to_message_id=sent_header.message_id,
                )
            support_msg_map[sent_msg.message_id] = user.id

            await msg.reply_text(
                "<blockquote>✅ <b>Rᴇᴘʟʏ ꜱᴇɴᴛ!</b>\n"
                "Yᴏᴜ ᴄᴀɴ ʀᴇᴘʟʏ ᴛᴏ ᴛʜᴇ ɴᴇxᴛ ᴍᴇꜱꜱᴀɢᴇ ᴛᴏ ᴄᴏɴᴛɪɴᴜᴇ ᴛʜᴇ ᴄʜᴀᴛ.</blockquote>",
                parse_mode=ParseMode.HTML,
            )
        except Exception as e:
            await msg.reply_text(
                f"<blockquote>❌ <b>Eʀʀᴏʀ:</b> {html.escape(str(e))}</blockquote>",
                parse_mode=ParseMode.HTML,
            )


def classify_cmd(cmd: str) -> str:
    c = cmd.lower()
    if "unban" in c:
        return "UNBAN"
    if "unmute" in c:
        return "UNMUTE"
    if "ban" in c or "kick" in c:
        return "BAN"
    return "MUTE"


def prune_reasons(chat_id: int) -> None:
    dq = recent_reasons.get(chat_id)
    if not dq:
        return
    cutoff = time.time() - REASON_TTL_SECONDS
    while dq and dq[0]["ts"] < cutoff:
        dq.popleft()


async def capture_group_commands(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat or not msg.text:
        return

    if chat.type in ("group", "supergroup"):
        save_known_group(chat.id)
    text_str = msg.text.strip()

    ma = APPROVE_PATTERN.match(text_str)
    if ma:
        cmd_name = ma.group("cmd").lower()
        is_unapprove = cmd_name.startswith("unapprove")
        title = "❌ Uꜱᴇʀ ᴜɴᴀᴘᴘʀᴏᴠᴇᴅ" if is_unapprove else "✅ Uꜱᴇʀ ᴀᴘᴘʀᴏᴠᴇᴅ"
        by_label = "Uɴᴀᴘᴘʀᴏᴠᴇᴅ ʙʏ" if is_unapprove else "Aᴘᴘʀᴏᴠᴇᴅ ʙʏ"

        issuer = msg.from_user
        target_str = None
        target_id_str = None

        if msg.reply_to_message and msg.reply_to_message.from_user:
            target = msg.reply_to_message.from_user
            target_str = mention_only(target)
            target_id_str = id_link(target.id, target.username)
        else:
            args = (ma.group("args") or "").strip().split()
            if args:
                first = args[0]
                if first.isdigit():
                    target_str = f'<a href="tg://user?id={first}">User</a>'
                    target_id_str = id_link(first)
                else:
                    target_str = html.escape(first)

        if target_str:
            lines = [
                f"<blockquote><b>{title}</b>",
                "━━━━━━━━━━━━━━━━━━",
                f"<b>Uꜱᴇʀ:</b> {target_str}",
            ]
            if target_id_str:
                lines.append(f"<b>Iᴅ:</b> {target_id_str}")
            if issuer:
                lines.append(f"<b>{by_label}:</b> {mention_only(issuer)}")
                lines.append(f"<b>Iᴅ:</b> {id_link(issuer.id, issuer.username)}")
            lines.append(f"<b>Tɪᴍᴇ:</b> {now_ist()}</blockquote>")
            await send_log(context, "\n".join(lines))
        return

    m = CMD_PATTERN.match(text_str)
    if not m:
        return

    action_type = classify_cmd(m.group("cmd"))
    args = (m.group("args") or "").strip()

    target_id = None
    target_username = None
    reason = None

    if msg.reply_to_message and msg.reply_to_message.from_user:
        target = msg.reply_to_message.from_user
        target_id = target.id
        target_username = (target.username or "").lower() or None
        tokens = args.split()
        if tokens and action_type in ("BAN", "MUTE") and DURATION_PATTERN.match(tokens[0]):
            tokens = tokens[1:]
        reason = " ".join(tokens).strip() or None
    elif args:
        tokens = args.split()
        first = tokens[0]
        rest = tokens[1:]
        if first.startswith("@") and len(first) > 1:
            target_username = first[1:].lower()
        elif first.isdigit():
            target_id = int(first)
        else:
            return
        if rest and action_type in ("BAN", "MUTE") and DURATION_PATTERN.match(rest[0]):
            rest = rest[1:]
        reason = " ".join(rest).strip() or None
    else:
        return

    issuer_user = msg.from_user
    prune_reasons(chat.id)
    dq = recent_reasons.setdefault(chat.id, deque(maxlen=50))
    dq.append({
        "ts": time.time(),
        "action": action_type,
        "target_id": target_id,
        "target_username": target_username,
        "reason": reason,
        "issuer_name": issuer_user.full_name if issuer_user else "Admin",
        "issuer_id": issuer_user.id if issuer_user else None,
    })


def match_reason(chat_id: int, action_type: str, target_user):
    prune_reasons(chat_id)
    dq = recent_reasons.get(chat_id)
    if not dq:
        return None
    t_id = target_user.id
    t_uname = (target_user.username or "").lower() or None

    for entry in reversed(dq):
        if entry["action"] != action_type:
            continue
        if entry["target_id"] and entry["target_id"] == t_id:
            return entry
        if entry["target_username"] and t_uname and entry["target_username"] == t_uname:
            return entry
    return None


async def send_log(context: ContextTypes.DEFAULT_TYPE, text: str, reply_markup=None) -> None:
    try:
        await context.bot.send_message(
            chat_id=LOG_CHANNEL_ID,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except Exception as e:
        print(f"[ERROR] Log bhejne me dikkat: {e}")


async def track_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cm = update.chat_member
    if not cm:
        return

    chat = cm.chat
    if chat.type not in ("group", "supergroup"):
        return
    save_known_group(chat.id)

    old_m = cm.old_chat_member
    new_m = cm.new_chat_member
    old_status = old_m.status
    new_status = new_m.status
    target = new_m.user
    actor = cm.from_user

    print(
        f"[DEBUG] {target.id}: {old_status} -> {new_status} | "
        f"old_send={can_send_flag(old_m)} new_send={can_send_flag(new_m)}"
    )

    # ====== JOIN / JOIN REQUEST ACCEPTED BY ADMIN ======
    if new_status == ChatMemberStatus.MEMBER and old_status not in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
        if actor and target and actor.id != target.id:
            text = (
                f"<blockquote>✅ <b>Jᴏɪɴ ʀᴇǫᴜᴇꜱᴛ ᴀᴄᴄᴇᴘᴛᴇᴅ</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"<b>Uꜱᴇʀ:</b> {mention_only(target)}\n"
                f"<b>Iᴅ:</b> {id_link(target.id, target.username)}\n"
                f"<b>Aᴄᴄᴇᴘᴛᴇᴅ ʙʏ:</b> {mention_only(actor)}\n"
                f"<b>Iᴅ:</b> {id_link(actor.id, actor.username)}\n"
                f"<b>Tɪᴍᴇ:</b> {now_ist()}</blockquote>"
            )
        else:
            text = (
                f"<blockquote>📥 <b>Mᴇᴍʙᴇʀ ᴊᴏɪɴᴇᴅ</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"<b>Uꜱᴇʀ:</b> {mention_only(target)}\n"
                f"<b>Iᴅ:</b> {id_link(target.id, target.username)}\n"
                f"<b>Tɪᴍᴇ:</b> {now_ist()}</blockquote>"
            )
        await send_log(context, text)
        return

    # ====== LEAVE / KICKED BY ADMIN ======
    if old_status in (ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED) and new_status == ChatMemberStatus.LEFT:
        if actor and target and actor.id != target.id:
            matched_kick = match_reason(chat.id, "BAN", target)
            reason_text = html.escape(matched_kick["reason"]) if (matched_kick and matched_kick.get("reason")) else "Nᴏ ʀᴇᴀꜱᴏɴ ᴘʀᴏᴠɪᴅᴇᴅ"
            text = (
                f"<blockquote>👢 <b>Uꜱᴇʀ ᴋɪᴄᴋᴇᴅ</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"<b>Uꜱᴇʀ:</b> {mention_only(target)}\n"
                f"<b>Iᴅ:</b> {id_link(target.id, target.username)}\n"
                f"<b>Kɪᴄᴋᴇᴅ ʙʏ:</b> {mention_only(actor)}\n"
                f"<b>Iᴅ:</b> {id_link(actor.id, actor.username)}\n"
                f"<b>Rᴇᴀꜱᴏɴ:</b> {reason_text}\n"
                f"<b>Tɪᴍᴇ:</b> {now_ist()}</blockquote>"
            )
        else:
            text = (
                f"<blockquote>📤 <b>Mᴇᴍʙᴇʀ ʟᴇꜰᴛ</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"<b>Uꜱᴇʀ:</b> {mention_only(target)}\n"
                f"<b>Iᴅ:</b> {id_link(target.id, target.username)}\n"
                f"<b>Tɪᴍᴇ:</b> {now_ist()}</blockquote>"
            )
        await send_log(context, text)
        return

    # ====== PROMOTE / DEMOTE (ADMIN ACTIONS) ======
    if old_status != ChatMemberStatus.ADMINISTRATOR and new_status == ChatMemberStatus.ADMINISTRATOR:
        text = (
            f"<blockquote>👑 <b>Aᴅᴍɪɴ ᴘʀᴏᴍᴏᴛᴇᴅ</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"<b>Uꜱᴇʀ:</b> {mention_only(target)}\n"
            f"<b>Iᴅ:</b> {id_link(target.id, target.username)}\n"
            f"<b>Pʀᴏᴍᴏᴛᴇᴅ ʙʏ:</b> {mention_only(actor)}\n"
            f"<b>Iᴅ:</b> {id_link(actor.id, actor.username)}\n"
            f"<b>Tɪᴍᴇ:</b> {now_ist()}</blockquote>"
        )
        await send_log(context, text)
        return

    if old_status == ChatMemberStatus.ADMINISTRATOR and new_status != ChatMemberStatus.ADMINISTRATOR:
        text = (
            f"<blockquote>🔻 <b>Aᴅᴍɪɴ ᴅᴇᴍᴏᴛᴇᴅ</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"<b>Uꜱᴇʀ:</b> {mention_only(target)}\n"
            f"<b>Iᴅ:</b> {id_link(target.id, target.username)}\n"
            f"<b>Dᴇᴍᴏᴛᴇᴅ ʙʏ:</b> {mention_only(actor)}\n"
            f"<b>Iᴅ:</b> {id_link(actor.id, actor.username)}\n"
            f"<b>Tɪᴍᴇ:</b> {now_ist()}</blockquote>"
        )
        await send_log(context, text)
        return

    if actor and target and actor.id == target.id:
        return

    action_label = None
    reason_key = None

    old_can_send = can_send_flag(old_m)
    new_can_send = can_send_flag(new_m)

    if new_status == ChatMemberStatus.BANNED and old_status != ChatMemberStatus.BANNED:
        action_label = "🚫 Uꜱᴇʀ ʙᴀɴɴᴇᴅ"
        reason_key = "BAN"
    elif old_status == ChatMemberStatus.BANNED and new_status in (
        ChatMemberStatus.LEFT,
        ChatMemberStatus.MEMBER,
    ):
        action_label = "♻️ Uꜱᴇʀ ᴜɴʙᴀɴɴᴇᴅ"
        reason_key = "UNBAN"
        clear_action_log(target.id, "BAN")
    elif new_status == ChatMemberStatus.RESTRICTED and not new_can_send:
        if (
            old_status != ChatMemberStatus.RESTRICTED
            or old_can_send
            or getattr(old_m, "until_date", None) != getattr(new_m, "until_date", None)
        ):
            action_label = "🔇 Uꜱᴇʀ ᴍᴜᴛᴇᴅ"
            reason_key = "MUTE"
    elif (
        old_status == ChatMemberStatus.RESTRICTED
        and not old_can_send
        and (
            new_status == ChatMemberStatus.MEMBER
            or (new_status == ChatMemberStatus.RESTRICTED and new_can_send)
        )
    ):
        action_label = "🔊 Uꜱᴇʀ ᴜɴᴍᴜᴛᴇᴅ"
        reason_key = "UNMUTE"
        clear_action_log(target.id, "MUTE")

    if not action_label:
        return

    matched = match_reason(chat.id, reason_key, target) if reason_key else None
    actor_name = html.escape(actor.full_name or "Bot") if actor else "Unknown"
    issuer_name = matched["issuer_name"] if matched else None
    issuer_id = matched["issuer_id"] if matched else None

    lines = [
        f"<blockquote><b>{action_label}</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"<b>Uꜱᴇʀ:</b> {mention_only(target)}",
        f"<b>Iᴅ:</b> {id_link(target.id, target.username)}",
        f"<b>Aᴄᴛɪᴏɴ ʙʏ:</b> {actor_name}",
    ]

    if issuer_id:
        lines.append(
            f"<b>Cᴏᴍᴍᴀɴᴅ ʙʏ:</b> <a href=\"tg://user?id={issuer_id}\">{html.escape(issuer_name)}</a>"
        )
        lines.append(f"<b>Iᴅ:</b> {id_link(issuer_id)}")

    if reason_key in ("BAN", "MUTE"):
        reason_text = (
            html.escape(matched["reason"])
            if matched and matched["reason"]
            else "Nᴏ ʀᴇᴀꜱᴏɴ ᴘʀᴏᴠɪᴅᴇᴅ"
        )
        save_action_log(
            target_id=target.id,
            action_type=reason_key,
            reason=matched["reason"] if matched else None,
            actor_name=actor.full_name if actor else None,
            actor_id=actor.id if actor else None,
            issuer_name=issuer_name,
            issuer_id=issuer_id,
        )
        lines.append(f"<b>Rᴇᴀꜱᴏɴ:</b> {reason_text}</blockquote>")
        appeal_target_id = issuer_id or (actor.id if actor and not actor.is_bot else OWNER_ID)
        markup = InlineKeyboardMarkup([
            [blue_btn("Aᴘᴘᴇᴀʟ", url=f"tg://user?id={appeal_target_id}")]
        ])
    else:
        lines[-1] = lines[-1] + "</blockquote>"
        markup = None

    await send_log(context, "\n".join(lines), reply_markup=markup)



async def auto_save_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        save_known_group(chat.id)


async def get_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat:
        return
    await context.bot.send_message(
        chat_id=chat.id,
        text=f"<blockquote><b>Iᴅ:</b> <code>{chat.id}</code></blockquote>",
        parse_mode=ParseMode.HTML,
    )


async def post_init(application: Application) -> None:
    await application.bot.set_my_commands([
        BotCommand("start", "Start bot & open main menu"),
        BotCommand("appeal", "Appeal for ban / mute"),
        BotCommand("support", "Open support chat"),
        BotCommand("id", "Get current chat ID"),
    ])
    await application.bot.set_my_commands(
        [
            BotCommand("start", "Start bot & open main menu"),
            BotCommand("appeal", "Appeal for ban / mute"),
            BotCommand("support", "Open support chat"),
            BotCommand("id", "Get current chat ID"),
            BotCommand("admin", "Owner admin panel & broadcast"),
        ],
        scope=BotCommandScopeChat(chat_id=OWNER_ID),
    )
    await application.bot.set_chat_menu_button(menu_button=MenuButtonCommands())



class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

def start_health_server():
    port = int(os.environ.get("PORT", 10000))
    HTTPServer(("0.0.0.0", port), HealthHandler).serve_forever()


def main() -> None:
    init_db()
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CommandHandler("appeal", cmd_appeal))
    app.add_handler(CommandHandler("support", cmd_support))
    app.add_handler(CommandHandler("id", get_id))
    app.add_handler(CallbackQueryHandler(handle_broadcast_send_cb, pattern="^admin_broadcast_send$"))
    app.add_handler(CallbackQueryHandler(handle_callbacks))
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, handle_broadcast_input),
        group=-1,
    )
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, handle_appeal_id_input),
        group=0,
    )
    app.add_handler(
        MessageHandler(filters.ChatType.GROUPS & filters.TEXT, capture_group_commands),
        group=1,
    )
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & ~filters.COMMAND, handle_support_relay),
        group=2,
    )
    app.add_handler(ChatMemberHandler(track_chat_member, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(auto_save_group, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, auto_save_group), group=10)

    threading.Thread(target=start_health_server, daemon=True).start()
    print("🚀 Privacy Hub Logs Bot चालू है...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
