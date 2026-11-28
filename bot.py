
import os
import json
import uuid
import asyncio
import logging
from io import BytesIO

from telethon import TelegramClient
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

# =====================================================
# CONFIGURATION
# =====================================================

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]

SOURCE_BOT = os.getenv("SOURCE_BOT", "@Downloader_Q_Bot")
CONTACT_USERNAME = os.getenv("CONTACT_USERNAME", "Jai_goyal001")
ADMIN_ID = int(os.environ["ADMIN_ID"])

USERS_FILE = "authorized_users.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger(__name__)

# =====================================================
# TELEGRAM USER SESSION
# =====================================================

user_client = TelegramClient(
    StringSession(SESSION_STRING),
    API_ID,
    API_HASH,
)

source_lock = asyncio.Lock()

# Temporary story selection storage
pending_stories = {}


# =====================================================
# AUTHORIZED USERS
# =====================================================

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


# =====================================================
# KEYBOARDS
# =====================================================

def contact_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📩 Episode लेने के लिए मुझे Message करें",
                url=f"https://t.me/{CONTACT_USERNAME.lstrip('@')}",
            )
        ]
    ])


def authorized_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📖 Source Bot खोलें",
                url=f"https://t.me/{SOURCE_BOT.lstrip('@')}",
            )
        ],
        [
            InlineKeyboardButton(
                "📩 Episode लेने के लिए मुझे Message करें",
                url=f"https://t.me/{CONTACT_USERNAME.lstrip('@')}",
            )
        ]
    ])


# =====================================================
# SOURCE MESSAGE SIGNATURE
# =====================================================

def get_signature(message):
    text = message.message or ""

    buttons = []

    if message.buttons:
        for row in message.buttons:
            for button in row:
                buttons.append(
                    getattr(button, "text", "") or ""
                )

    media_id = ""

    if message.photo:
        media_id = str(message.photo.id)
    elif message.document:
        media_id = str(message.document.id)

    return (
        text,
        tuple(buttons),
        media_id,
        str(message.edit_date),
    )


async def get_source_snapshot():
    messages = await user_client.get_messages(
        SOURCE_BOT,
        limit=30,
    )

    return {
        message.id: get_signature(message)
        for message in messages
    }


# =====================================================
# WAIT FOR SEARCH RESULTS
# =====================================================

async def wait_for_search_results(old_snapshot, timeout=40):
    """
    Source Bot के कई मैसेज चेक करता है।
    जिस नए/Edited मैसेज में कहानी के बटन मिलें,
    उसे सर्च रिज़ल्ट मानता है।
    """

    end_time = asyncio.get_running_loop().time() + timeout

    while asyncio.get_running_loop().time() < end_time:

        messages = await user_client.get_messages(
            SOURCE_BOT,
            limit=30,
        )

        for message in messages:

            previous = old_snapshot.get(message.id)
            current = get_signature(message)

            is_new = message.id not in old_snapshot
            is_edited = previous is not None and current != previous

            if not (is_new or is_edited):
                continue

            # असली रिज़ल्ट मैसेज में बटन होने चाहिए
            if message.buttons:
                return message

        await asyncio.sleep(1)

    return None


# =====================================================
# WAIT FOR SELECTED STORY DETAILS
# =====================================================

async def wait_for_detail(old_snapshot, source_message_id, timeout=40):
    """
    बटन क्लिक होने के बाद नया या Edited डिटेल मैसेज खोजता है।
    """

    end_time = asyncio.get_running_loop().time() + timeout

    while asyncio.get_running_loop().time() < end_time:

        messages = await user_client.get_messages(
            SOURCE_BOT,
            limit=30,
        )

        # पहले उसी मैसेज को चेक करो जिस पर बटन क्लिक किया
        for message in messages:

            if message.id == source_message_id:

                previous = old_snapshot.get(message.id)
                current = get_signature(message)

                if previous is not None and current != previous:
                    return message

        # फिर बाकी नए या Edited मैसेज चेक करो
        for message in messages:

            if message.id == source_message_id:
                continue

            previous = old_snapshot.get(message.id)
            current = get_signature(message)

            is_new = message.id not in old_snapshot
            is_edited = previous is not None and current != previous

            if is_new or is_edited:
                return message

        await asyncio.sleep(1)

    return None


# =====================================================
# EXTRACT STORY BUTTONS
# =====================================================

def extract_story_buttons(message):
    choices = []

    if not message.buttons:
        return choices

    for row_index, row in enumerate(message.buttons):

        for column_index, button in enumerate(row):

            label = getattr(button, "text", None)

            if not label:
                continue

            # Back बटन को कहानी का विकल्प न बनाएं
            if label.strip().lower() in (
                "back",
                "👈 back",
                "⬅ back",
            ):
                continue

            # URL बटन को कहानी का विकल्प न बनाएं
            raw_button = getattr(button, "button", None)

            if getattr(raw_button, "url", None):
                continue

            choices.append({
                "label": label,
                "row": row_index,
                "column": column_index,
                "token": uuid.uuid4().hex[:10],
            })

    return choices


# =====================================================
# STORY SEARCH
# =====================================================

async def search_story(search_text):

    async with source_lock:

        try:
            old_snapshot = await get_source_snapshot()

            await user_client.send_message(
                SOURCE_BOT,
                search_text,
            )

            result = await wait_for_search_results(
                old_snapshot,
                timeout=40,
            )

            if not result:
                return None, "Source Bot से कहानी के बटन नहीं मिले।"

            return result, None

        except Exception as error:
            log.exception("Search error")

            return None, f"सर्च में समस्या: {str(error)[:200]}"


# =====================================================
# SEND STORY DETAILS
# =====================================================

async def send_story_details(
    context,
    chat_id,
    user_id,
    detail,
):

    caption = detail.message or "कहानी की जानकारी उपलब्ध है।"

    keyboard = (
        authorized_keyboard()
        if has_access(user_id)
        else contact_keyboard()
    )

    try:

        if detail.photo:

            photo_bytes = await user_client.download_media(
                detail,
                file=bytes,
            )

            if photo_bytes:

                await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=BytesIO(photo_bytes),
                    caption=caption[:1024],
                    reply_markup=keyboard,
                )

                if len(caption) > 1024:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=caption[1024:4096],
                    )

                return

        await context.bot.send_message(
            chat_id=chat_id,
            text=caption[:4096],
            reply_markup=keyboard,
        )

    except Exception:
        log.exception("Details sending error")

        await context.bot.send_message(
            chat_id=chat_id,
            text="❌ कहानी की जानकारी भेजने में समस्या आई।",
        )


# =====================================================
# START COMMAND
# =====================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "नमस्ते! 👋\n\n"
        "कहानी का नाम लिखकर भेजें।\n"
        "मैं उपलब्ध कहानियों के बटन दिखाऊँगा।\n\n"
        "अपनी पसंद की कहानी पर क्लिक करें।"
    )


# =====================================================
# MY ID
# =====================================================

async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        f"आपका Telegram User ID: {update.effective_user.id}"
    )


# =====================================================
# ADD USER
# =====================================================

async def adduser(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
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
            f"✅ User {new_id} अधिकृत कर दिया गया।"
        )

    except ValueError:
        await update.message.reply_text("सही User ID डालें।")


# =====================================================
# REMOVE USER
# =====================================================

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


# =====================================================
# LIST USERS
# =====================================================

async def users(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    if not authorized_users:
        await update.message.reply_text(
            "अभी कोई अतिरिक्त अधिकृत यूज़र नहीं है।"
        )
        return

    user_list = "\n".join(
        str(uid) for uid in sorted(authorized_users)
    )

    await update.message.reply_text(
        "अधिकृत यूज़र:\n\n" + user_list
    )


# =====================================================
# STORY SEARCH HANDLER
# =====================================================

async def story_search(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.message or not update.message.text:
        return

    search_text = update.message.text.strip()

    if len(search_text) < 2:
        return

    status = await update.message.reply_text(
        "🔎 कहानी खोज रहा हूँ..."
    )

    result, error = await search_story(search_text)

    if error or not result:

        await status.edit_text(
            "❌ " + (error or "कहानी नहीं मिली।")
        )
        return

    choices = extract_story_buttons(result)

    if not choices:

        await status.edit_text(
            "❌ सर्च रिज़ल्ट मिला, लेकिन उसमें कहानी के क्लिक करने वाले बटन नहीं मिले।"
        )
        return

    # अधिकतम 20 विकल्प दिखाएँ
    choices = choices[:20]

    keyboard = []

    for item in choices:

        token = item["token"]

        pending_stories[token] = {
            "user_id": update.effective_user.id,
            "chat_id": update.effective_chat.id,
            "source_message_id": result.id,
            "row": item["row"],
            "column": item["column"],
            "label": item["label"],
        }

        keyboard.append([
            InlineKeyboardButton(
                text=item["label"][:60],
                callback_data=f"story:{token}",
            )
        ])

    await status.edit_text(
        "📚 ये कहानियाँ मिली हैं:\n\n"
        "जिस कहानी की जानकारी चाहिए, उस पर क्लिक करें:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# =====================================================
# STORY BUTTON CALLBACK
# =====================================================

async def story_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):

    query = update.callback_query
    await query.answer()

    data = query.data or ""

    if not data.startswith("story:"):
        return

    token = data.split(":", 1)[1]
    item = pending_stories.get(token)

    if not item:

        await query.edit_message_text(
            "⌛ यह सर्च पुराना हो चुका है। फिर से सर्च करें।"
        )
        return

    if query.from_user.id != item["user_id"]:

        await query.answer(
            "यह किसी दूसरे यूज़र की सर्च है।",
            show_alert=True,
        )
        return

    await query.edit_message_text(
        f"⏳ {item['label']} की डिटेल प्राप्त कर रहा हूँ..."
    )

    try:

        async with source_lock:

            old_snapshot = await get_source_snapshot()

            source_message = await user_client.get_messages(
                SOURCE_BOT,
                ids=item["source_message_id"],
            )

            if not source_message or not source_message.buttons:

                await query.edit_message_text(
                    "❌ Source Bot का सर्च रिज़ल्ट अब उपलब्ध नहीं है।"
                )
                return

            # यूज़र के चुने हुए बटन पर क्लिक
            await source_message.click(
                i=item["row"],
                j=item["column"],
            )

            detail = await wait_for_detail(
                old_snapshot,
                source_message_id=item["source_message_id"],
                timeout=40,
            )

        if not detail:

            await query.edit_message_text(
                "❌ इस कहानी का डिटेल पेज नहीं मिला। दोबारा कोशिश करें।"
            )
            return

        await send_story_details(
            context,
            item["chat_id"],
            query.from_user.id,
            detail,
        )

        pending_stories.pop(token, None)

    except Exception as error:

        log.exception("Story selection error")

        await query.edit_message_text(
            "❌ कहानी खोलने में समस्या आई:\n"
            f"{str(error)[:250]}"
        )


# =====================================================
# RENDER HEALTH SERVER
# =====================================================

async def start_health_server():

    async def handle(reader, writer):

        try:
            await reader.read(1024)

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
        port,
    )

    log.info("Health server running on port %s", port)

    return server


# =====================================================
# MAIN FUNCTION
# =====================================================

async def main():

    log.info("Connecting Source Bot...")

    await user_client.start()

    log.info("Source Bot connected.")

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("myid", myid)
    )

    application.add_handler(
        CommandHandler("adduser", adduser)
    )

    application.add_handler(
        CommandHandler("removeuser", removeuser)
    )

    application.add_handler(
        CommandHandler("users", users)
    )

    application.add_handler(
        CallbackQueryHandler(
            story_choice,
            pattern=r"^story:",
        )
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            story_search,
        )
    )

    await application.initialize()
    await application.start()
    await application.updater.start_polling()

    server = await start_health_server()

    log.info("StoryDetailsBot is running.")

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
