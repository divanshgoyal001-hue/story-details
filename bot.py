
import os
import json
import uuid
import asyncio
import logging
from io import BytesIO

from telethon import TelegramClient, types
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

# ==================================================
# CONFIGURATION
# ==================================================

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

# ==================================================
# TELETHON USER SESSION
# ==================================================

user_client = TelegramClient(
    StringSession(SESSION_STRING),
    API_ID,
    API_HASH,
)

source_lock = asyncio.Lock()

# Temporary search results
pending_stories = {}

# ==================================================
# AUTHORIZED USERS
# ==================================================

def load_users():
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as file:
            return set(json.load(file))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


authorized_users = load_users()


def save_users():
    with open(USERS_FILE, "w", encoding="utf-8") as file:
        json.dump(
            sorted(authorized_users),
            file,
            ensure_ascii=False,
        )


def is_admin(user_id):
    return user_id == ADMIN_ID


def has_access(user_id):
    return is_admin(user_id) or user_id in authorized_users


# ==================================================
# KEYBOARDS
# ==================================================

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
        ],
    ])


def result_keyboard(buttons):
    keyboard = []

    for item in buttons:
        keyboard.append([
            InlineKeyboardButton(
                text=item["label"][:60],
                callback_data=f"story:{item['token']}",
            )
        ])

    return InlineKeyboardMarkup(keyboard)


# ==================================================
# SOURCE BOT MESSAGE TRACKING
# ==================================================

def message_signature(message):
    """
    मैसेज का ऐसा विवरण बनाता है जिससे पता चले
    कि नया मैसेज आया है या पुराना मैसेज Edit हुआ है।
    """

    text = message.message or ""

    button_texts = []

    if message.buttons:
        for row in message.buttons:
            for button in row:
                button_texts.append(
                    getattr(button, "text", "") or ""
                )

    media_id = ""

    if message.photo:
        media_id = str(message.photo.id)
    elif message.document:
        media_id = str(message.document.id)

    return (
        text,
        tuple(button_texts),
        media_id,
        str(message.edit_date),
    )


async def get_source_snapshot():
    messages = await user_client.get_messages(
        SOURCE_BOT,
        limit=20,
    )

    return {
        message.id: message_signature(message)
        for message in messages
    }


async def wait_for_source_update(
    old_snapshot,
    timeout=30,
    ignore_ids=None,
):
    """
    Source Bot से नया मैसेज या पुराने मैसेज का
    Edited Version आने का इंतजार करता है।
    """

    ignore_ids = ignore_ids or set()

    end_time = asyncio.get_running_loop().time() + timeout

    while asyncio.get_running_loop().time() < end_time:

        messages = await user_client.get_messages(
            SOURCE_BOT,
            limit=20,
        )

        # नए मैसेज पहले खोजें
        for message in reversed(messages):

            if message.id in ignore_ids:
                continue

            if message.id not in old_snapshot:
                return message

        # फिर पुराने Edited मैसेज खोजें
        for message in messages:

            if message.id in ignore_ids:
                continue

            previous = old_snapshot.get(message.id)

            if previous is None:
                continue

            current = message_signature(message)

            if current != previous:
                return message

        await asyncio.sleep(1)

    return None


# ==================================================
# SOURCE BOT SEARCH
# ==================================================

async def search_story(query):

    async with source_lock:

        try:
            old_snapshot = await get_source_snapshot()

            await user_client.send_message(
                SOURCE_BOT,
                query,
            )

            result = await wait_for_source_update(
                old_snapshot,
                timeout=35,
            )

            if not result:
                return None, "Source Bot से कोई रिजल्ट नहीं आया।"

            return result, None

        except Exception as error:

            log.exception("Source search error")

            return (
                None,
                f"Source Bot में समस्या आई: {str(error)[:200]}",
            )


# ==================================================
# EXTRACT STORY BUTTONS
# ==================================================

def extract_story_buttons(message):

    choices = []

    if not message.buttons:
        return choices

    for row_index, row in enumerate(message.buttons):

        for column_index, button in enumerate(row):

            label = getattr(button, "text", None)

            if not label:
                continue

            # केवल Callback Buttons को चुनने योग्य बनाएं।
            # URL वाले बटन को कहानी का विकल्प न बनाएं।
            raw_button = getattr(button, "button", None)

            if not isinstance(
                raw_button,
                types.KeyboardButtonCallback,
            ):
                continue

            choices.append({
                "label": label,
                "row": row_index,
                "column": column_index,
                "token": uuid.uuid4().hex[:10],
            })

    return choices


# ==================================================
# SEND STORY DETAILS
# ==================================================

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

                # यदि जानकारी बहुत लंबी है तो बाकी टेक्स्ट अलग भेजें
                if len(caption) > 1024:

                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=caption[1024:4096],
                    )

                return

        if len(caption) <= 4096:

            await context.bot.send_message(
                chat_id=chat_id,
                text=caption,
                reply_markup=keyboard,
            )

        else:

            await context.bot.send_message(
                chat_id=chat_id,
                text=caption[:4096],
                reply_markup=keyboard,
            )

            await context.bot.send_message(
                chat_id=chat_id,
                text=caption[4096:8192],
            )

    except Exception:

        log.exception("Sending story details failed")

        await context.bot.send_message(
            chat_id=chat_id,
            text="❌ कहानी की जानकारी भेजने में समस्या आई।",
        )


# ==================================================
# START COMMAND
# ==================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "नमस्ते! 👋\n\n"
        "कहानी का नाम लिखकर भेजें।\n"
        "मैं उपलब्ध कहानियों के विकल्प दिखाऊँगा।\n\n"
        "किसी एक विकल्प पर क्लिक करके उसकी जानकारी देखें।"
    )


# ==================================================
# MY ID COMMAND
# ==================================================

async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        f"आपका Telegram User ID है:\n{update.effective_user.id}"
    )


# ==================================================
# ADD USER COMMAND
# ==================================================

async def adduser(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    if not context.args:

        await update.message.reply_text(
            "उपयोग:\n/adduser USER_ID"
        )
        return

    try:

        new_id = int(context.args[0])

        authorized_users.add(new_id)
        save_users()

        await update.message.reply_text(
            f"✅ User {new_id} को अनुमति मिल गई।"
        )

    except ValueError:

        await update.message.reply_text(
            "❌ सही Telegram User ID डालें।"
        )


# ==================================================
# REMOVE USER COMMAND
# ==================================================

async def removeuser(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    if not context.args:

        await update.message.reply_text(
            "उपयोग:\n/removeuser USER_ID"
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

        await update.message.reply_text(
            "❌ सही Telegram User ID डालें।"
        )


# ==================================================
# LIST AUTHORIZED USERS
# ==================================================

async def users(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    if not authorized_users:

        await update.message.reply_text(
            "अभी कोई अतिरिक्त अधिकृत यूज़र नहीं है।"
        )
        return

    user_list = "\n".join(
        str(user_id)
        for user_id in sorted(authorized_users)
    )

    await update.message.reply_text(
        "अधिकृत यूज़र्स:\n\n" + user_list
    )


# ==================================================
# STORY SEARCH MESSAGE
# ==================================================

async def story_search(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    if not update.message or not update.message.text:
        return

    query = update.message.text.strip()

    if len(query) < 2:
        return

    status = await update.message.reply_text(
        "🔎 कहानी खोज रहा हूँ... कृपया इंतज़ार करें।"
    )

    result, error = await search_story(query)

    if error or not result:

        await status.edit_text(
            "❌ " + (error or "कहानी नहीं मिली।")
        )
        return

    # Source Bot के रिजल्ट से सभी कहानी विकल्प निकालें
    choices = extract_story_buttons(result)

    # यदि बटन नहीं मिले, हो सकता है सीधे डिटेल आई हो
    if not choices:

        if result.message or result.photo:

            await send_story_details(
                context,
                update.effective_chat.id,
                update.effective_user.id,
                result,
            )

            await status.delete()
            return

        await status.edit_text(
            "❌ Source Bot के रिजल्ट में क्लिक करने योग्य "
            "कहानी के बटन नहीं मिले।"
        )
        return

    # बटन की जानकारी सुरक्षित रखें
    for item in choices:

        pending_stories[item["token"]] = {
            "user_id": update.effective_user.id,
            "chat_id": update.effective_chat.id,
            "source_message_id": result.id,
            "row": item["row"],
            "column": item["column"],
            "label": item["label"],
        }

    keyboard = result_keyboard(choices)

    await status.edit_text(
        "📚 कहानी के विकल्प मिल गए!\n\n"
        "जिस कहानी की जानकारी चाहिए, उस पर क्लिक करें:",
        reply_markup=keyboard,
    )


# ==================================================
# STORY BUTTON CLICK
# ==================================================

async def story_choice(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    query = update.callback_query

    await query.answer()

    data = query.data or ""

    if not data.startswith("story:"):
        return

    token = data.split(":", 1)[1]

    item = pending_stories.get(token)

    if not item:

        await query.edit_message_text(
            "⌛ यह सर्च पुराना हो चुका है।\n"
            "कहानी दोबारा सर्च करें।"
        )
        return

    # केवल वही व्यक्ति अपना चुना हुआ रिजल्ट खोल सकता है
    if query.from_user.id != item["user_id"]:

        await query.answer(
            "यह किसी दूसरे यूज़र की सर्च है।",
            show_alert=True,
        )
        return

    await query.edit_message_text(
        f"⏳ {item['label']} की जानकारी प्राप्त कर रहा हूँ..."
    )

    try:

        async with source_lock:

            old_snapshot = await get_source_snapshot()

            source_message = await user_client.get_messages(
                SOURCE_BOT,
                ids=item["source_message_id"],
            )

            if not source_message:

                await query.edit_message_text(
                    "❌ Source Bot का सर्च रिजल्ट नहीं मिला।"
                )
                return

            # यूज़र के चुने हुए असली बटन पर क्लिक
            await source_message.click(
                i=item["row"],
                j=item["column"],
            )

            # Source Bot नया मैसेज भेजे या पुराना Edit करे
            detail = await wait_for_source_update(
                old_snapshot,
                timeout=35,
                ignore_ids=set(),
            )

        if not detail:

            await query.edit_message_text(
                "❌ कहानी का डिटेल पेज नहीं मिला।\n"
                "कृपया दोबारा कोशिश करें।"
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

        log.exception("Story button click failed")

        await query.edit_message_text(
            "❌ कहानी खोलने में समस्या आई:\n"
            f"{str(error)[:250]}"
        )


# ==================================================
# HEALTH SERVER FOR RENDER
# ==================================================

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


# ==================================================
# MAIN
# ==================================================

async def main():

    log.info("Connecting Source Bot session...")

    await user_client.start()

    log.info("Source Bot session connected.")

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    # Commands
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

    # Story selection buttons
    application.add_handler(
        CallbackQueryHandler(
            story_choice,
            pattern=r"^story:",
        )
    )

    # Story search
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

    log.info("Story Details Bot started successfully.")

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
