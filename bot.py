
import os
import re
import json
import asyncio
import logging
from io import BytesIO
from difflib import SequenceMatcher

from telethon import TelegramClient
from telethon.sessions import StringSession
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ---------------- CONFIG ----------------

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]

SOURCE_BOT = os.getenv("SOURCE_BOT", "@Downloader_Q_Bot")
CONTACT_USERNAME = os.getenv("CONTACT_USERNAME", "Jai_goyal001")
ADMIN_ID = int(os.environ["ADMIN_ID"])

USERS_FILE = "authorized_users.json"

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
log = logging.getLogger(__name__)

# ---------------- TELETHON ----------------

user_client = TelegramClient(
    StringSession(SESSION_STRING),
    API_ID,
    API_HASH,
)

source_lock = asyncio.Lock()


# ---------------- USER ACCESS ----------------

def load_users():
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


authorized_users = load_users()


def save_users():
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(authorized_users), f)


def is_admin(user_id):
    return user_id == ADMIN_ID


def has_access(user_id):
    return is_admin(user_id) or user_id in authorized_users


# ---------------- SOURCE BOT SEARCH ----------------

def get_button_texts(message):
    result = []

    if not message.buttons:
        return result

    for row in message.buttons:
        for button in row:
            label = getattr(button, "text", None)
            if label:
                result.append(label)

    return result


def choose_story_button(message, query):
    if not message.buttons:
        return None

    buttons = [
        button
        for row in message.buttons
        for button in row
        if getattr(button, "text", None)
    ]

    if not buttons:
        return None

    # पहले सबसे मिलता-जुलता कहानी का नाम खोजें
    best_button = max(
        buttons,
        key=lambda b: SequenceMatcher(
            None,
            query.lower(),
            b.text.lower()
        ).ratio()
    )

    score = SequenceMatcher(
        None,
        query.lower(),
        best_button.text.lower()
    ).ratio()

    # अगर केवल एक कहानी का बटन है, तो उसे चुनें
    if len(buttons) == 1:
        return best_button

    if score >= 0.30:
        return best_button

    return None


async def wait_for_source_message(old_ids, timeout=25):
    """Source bot के नए मैसेज का इंतज़ार करें."""
    end_time = asyncio.get_running_loop().time() + timeout

    while asyncio.get_running_loop().time() < end_time:
        messages = await user_client.get_messages(
            SOURCE_BOT,
            limit=10
        )

        for msg in messages:
            if msg.id not in old_ids:
                return msg

        await asyncio.sleep(1)

    return None


async def search_story(query):
    """
    Source bot में कहानी खोजता है,
    रिजल्ट बटन क्लिक करता है और डिटेल मैसेज लाता है।
    """

    async with source_lock:
        try:
            before = await user_client.get_messages(
                SOURCE_BOT,
                limit=10
            )
            old_ids = {m.id for m in before}

            await user_client.send_message(SOURCE_BOT, query)

            search_result = await wait_for_source_message(
                old_ids,
                timeout=25
            )

            if not search_result:
                return None, "Source bot से सर्च रिजल्ट नहीं मिला।"

            # अगर पहले मैसेज में ही पूरी डिटेल है
            text = search_result.message or ""
            if (
                search_result.media
                and ("Total Episodes" in text or "कुल एपिसोड" in text)
            ):
                return search_result, None

            # सर्च रिजल्ट में कहानी का बटन क्लिक करें
            button = choose_story_button(search_result, query)

            if not button:
                return search_result, (
                    "कहानी का सही बटन नहीं मिला। "
                    "सर्च रिजल्ट में कई विकल्प हो सकते हैं।"
                )

            current_ids = {search_result.id}

            await search_result.click(text=button.text)

            detail = await wait_for_source_message(
                current_ids,
                timeout=30
            )

            if not detail:
                return None, (
                    "कहानी का डिटेल पेज नहीं मिला। "
                    "Source bot ने शायद नया मैसेज नहीं भेजा।"
                )

            return detail, None

        except Exception as e:
            log.exception("Source bot search failed")
            return None, f"सर्च में समस्या आई: {str(e)[:250]}"


# ---------------- TELEGRAM BOT ----------------

def contact_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📩 Episode लेने के लिए मुझे Message करें",
                url=f"https://t.me/{CONTACT_USERNAME.lstrip('@')}"
            )
        ]
    ])


def authorized_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📖 Source Bot खोलें",
                url=f"https://t.me/{SOURCE_BOT.lstrip('@')}"
            )
        ],
        [
            InlineKeyboardButton(
                "📩 Episode लेने के लिए मुझे Message करें",
                url=f"https://t.me/{CONTACT_USERNAME.lstrip('@')}"
            )
        ]
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "नमस्ते! 👋\n\n"
        "कहानी का नाम लिखकर भेजें।\n"
        "मैं उसकी उपलब्ध जानकारी दिखाने की कोशिश करूँगा।"
    )


async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"आपका Telegram User ID: {update.effective_user.id}"
    )


async def adduser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id

    if not is_admin(uid):
        return

    if not context.args:
        await update.message.reply_text(
            "उपयोग: /adduser USER_ID"
        )
        return

    try:
        new_id = int(context.args[0])
        authorized_users.add(new_id)
        save_users()

        await update.message.reply_text(
            f"✅ User {new_id} को अनुमति दे दी गई।"
        )
    except ValueError:
        await update.message.reply_text("सही User ID डालें।")


async def removeuser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "उपयोग: /removeuser USER_ID"
        )
        return

    try:
        user_id = int(context.args[0])
        authorized_users.discard(user_id)
        save_users()

        await update.message.reply_text(
            f"✅ User {user_id} की अनुमति हटा दी गई।"
        )
    except ValueError:
        await update.message.reply_text("सही User ID डालें।")


async def users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return

    if not authorized_users:
        await update.message.reply_text(
            "अभी कोई अतिरिक्त अधिकृत यूज़र नहीं है।"
        )
        return

    text = "अधिकृत यूज़र:\n\n"
    text += "\n".join(str(uid) for uid in sorted(authorized_users))

    await update.message.reply_text(text)


async def story_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    query = update.message.text.strip()

    if len(query) < 2:
        return

    status = await update.message.reply_text(
        "🔎 कहानी की जानकारी खोज रहा हूँ... थोड़ा इंतज़ार करें।"
    )

    detail, error = await search_story(query)

    if error:
        await status.edit_text(
            "❌ " + error +
            "\n\nकहानी का नाम दोबारा जाँचकर कोशिश करें।"
        )
        return

    if not detail:
        await status.edit_text(
            "❌ कहानी की जानकारी नहीं मिली।"
        )
        return

    caption = detail.message or "कहानी की जानकारी उपलब्ध है।"

    # बहुत लंबा caption Telegram की सीमा से अधिक हो सकता है
    if len(caption) > 1000:
        caption = caption[:1000]

    user_id = update.effective_user.id
    keyboard = (
        authorized_keyboard()
        if has_access(user_id)
        else contact_keyboard()
    )

    try:
        if detail.photo:
            photo_bytes = await user_client.download_media(
                detail,
                file=bytes
            )

            if photo_bytes:
                await update.message.reply_photo(
                    photo=BytesIO(photo_bytes),
                    caption=caption,
                    reply_markup=keyboard
                )
            else:
                await update.message.reply_text(
                    caption,
                    reply_markup=keyboard
                )
        else:
            await update.message.reply_text(
                caption,
                reply_markup=keyboard
            )

        await status.delete()

    except Exception:
        log.exception("Could not send story details")
        await status.edit_text(
            "❌ जानकारी मिली, लेकिन उसे ग्रुप में भेजने में समस्या आई।"
        )


# ---------------- HEALTH CHECK ----------------

async def health_server():
    async def handle(reader, writer):
        try:
            request = await reader.read(1024)
            response = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/plain\r\n"
                b"Content-Length: 2\r\n"
                b"Connection: close\r\n\r\n"
                b"OK"
            )
            writer.write(response)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    port = int(os.getenv("PORT", "10000"))
    server = await asyncio.start_server(
        handle,
        "0.0.0.0",
        port
    )
    log.info("Health server running on port %s", port)
    return server


# ---------------- START BOT ----------------

async def main():
    log.info("Connecting Telegram user session...")
    await user_client.start()

    log.info("Connecting bot...")
    application = Application.builder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("myid", myid))
    application.add_handler(CommandHandler("adduser", adduser))
    application.add_handler(CommandHandler("removeuser", removeuser))
    application.add_handler(CommandHandler("users", users))

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            story_search
        )
    )

    await application.initialize()
    await application.start()
    await application.updater.start_polling()

    server = await health_server()

    log.info("Story Details Bot is running.")

    try:
        await asyncio.Event().wait()
    finally:
        server.close()
        await server.wait_closed()
        await application.updater.stop()
        await application.stop()
        await application.shutdown()
        await user_client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
