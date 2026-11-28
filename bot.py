
import os
import re
import json
import uuid
import asyncio
import logging

from telethon import TelegramClient, events
from telethon.sessions import StringSession

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# =============== SETTINGS ===============

def required_env(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Railway Variable missing: {name}")
    return value


BOT_TOKEN = required_env("BOT_TOKEN")
API_ID = int(required_env("API_ID"))
API_HASH = required_env("API_HASH")
SESSION_STRING = required_env("SESSION_STRING")

ADMIN_ID = int(os.getenv("ADMIN_ID", "6582397711"))
SOURCE_BOT = os.getenv("SOURCE_BOT", "@Downloader_Q_Bot")
CONTACT_USERNAME = os.getenv("CONTACT_USERNAME", "Jai_goyal001")

USERS_FILE = "authorized_users.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(__name__)

client = TelegramClient(
    StringSession(SESSION_STRING),
    API_ID,
    API_HASH,
)

# एक समय में एक Source Bot request
source_lock = asyncio.Lock()

authorized_users = set()
searches = {}
stories = {}
waiting_ranges = {}
user_modes = {}


# =============== ACCESS ===============

def load_users():
    global authorized_users
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            authorized_users = set(json.load(f))
    except (OSError, ValueError):
        authorized_users = set()


def save_users():
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(authorized_users), f)


def is_admin(user_id):
    return user_id == ADMIN_ID


def has_access(user_id):
    return is_admin(user_id) or user_id in authorized_users


# =============== KEYBOARDS ===============

def contact_keyboard():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "📩 Episode लेने के लिए Message करें",
            url=f"https://t.me/{CONTACT_USERNAME.lstrip('@')}",
        )
    ]])
