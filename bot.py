
import os
import re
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

# ==================================================
# SETTINGS
# ==================================================

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]
ADMIN_ID = int(os.environ["ADMIN_ID"])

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

source_lock = asyncio.Lock()

authorized_users = set()
pending_stories = {}
waiting_ranges = {}
user_modes = {}


# ==================================================
# USER ACCESS
# ==================================================

def load_users():
    global authorized_users

    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            authorized_users = set(json.load(f))
    except Exception:
        authorized_users = set()


def save_users():
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(authorized_users), f)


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


def story_keyboard(token, user_id):
    if not has_access(user_id):
        return contact_keyboard()

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📩 All Episodes",
                callback_data=f"all:{token}",
            ),
            InlineKeyboardButton(
                "🎯 Select Episodes",
                callback_data=f"range:{token}",
            ),
        ],
        [
            InlineKeyboardButton(
                "🎧 Audio Mode",
                callback_data=f"mode:audio:{token}",
            ),
            InlineKeyboardButton(
                "🎬 Video Mode",
                callback_data=f"mode:video:{token}",
            ),
        ],
        [
            InlineKeyboardButton(
                "📩 Episode लेने के लिए Message करें",
                url=f"https://t.me/{CONTACT_USERNAME.lstrip('@')}",
            )
        ],
    ])


# ==================================================
# SOURCE BOT HELPERS
# ==================================================

async def source_messages(limit=40):
    return await client.get_messages(SOURCE_BOT, limit=limit)


def button_text(button):
    return (getattr(button, "text", "") or "").strip()


def find_button(message, words):
    if not message or not message.buttons:
        return None

    for i, row in enumerate(message.buttons):
        for j, button in enumerate(row):
            label = button_text(button).lower()

            raw = getattr(button, "button", None)
            if getattr(raw, "url", None):
                continue

            if any(word.lower() in label for word in words):
                return i, j, label

    return None


async def find_latest_button_message(words):
    messages = await source_messages()

    for message in messages:
        if find_button(message, words):
            return message

    return None


async def click_source_button(message, words):
    found = find_button(message, words)

    if not found:
        return False

    row, column, label = found

    log.info("Clicking source button: %s", label)

    await message.click(i=row, j=column)
    return True


async def wait_for_search_result(old_ids, timeout=45):
    end = asyncio.get_running_loop().time() + timeout

    while asyncio.get_running_loop().time() < end:
        messages = await source_messages()

        for message in messages:
            if message.id in old_ids:
                continue

            if message.buttons:
                return message

        await asyncio.sleep(1)

    return None


async def wait_for_story_details(old_ids, timeout=45):
    end = asyncio.get_running_loop().time() + timeout

    while asyncio.get_running_loop().time() < end:
        messages = await source_messages()

        for message in messages:
            if message.id not in old_ids:
                if message.message or message.photo:
                    return message

        # कभी-कभी Source Bot पुराने मैसेज को Edit करता है
        await asyncio.sleep(1)

    return None


# ==================================================
# SEARCH STORY
# ==================================================

async def search_story(search_text):

    async with source_lock:

        old_messages = await source_messages()
        old_ids = {m.id for m in old_messages}

        await client.send_message(
            SOURCE_BOT,
            search_text,
        )

        result = await wait_for_search_result(
            old_ids,
            timeout=45,
        )

        if not result:
            return None, "सर्च रिज़ल्ट के कहानी बटन नहीं मिले।"

        choices = []

        if result.buttons:
            for row_index, row in enumerate(result.buttons):
                for col_index, button in enumerate(row):

                    label = button_text(button)

                    if not label:
                        continue

                    raw = getattr(button, "button", None)
                    if getattr(raw, "url", None):
                        continue

                    if label.lower() in ("back", "👈 back"):
                        continue

                    choices.append({
                        "label": label,
                        "row": row_index,
                        "column": col_index,
                    })

        if not choices:
            return None, "कहानी के विकल्प नहीं मिले।"

        return {
            "source_message_id": result.id,
            "choices": choices[:20],
        }, None


# ==================================================
# OPEN SELECTED STORY
# ==================================================

async def open_story(source_message_id, row, column):

    async with source_lock:

        old_messages = await source_messages()
        old_ids = {m.id for m in old_messages}

        source_message = await client.get_messages(
            SOURCE_BOT,
            ids=source_message_id,
        )

        if not source_message or not source_message.buttons:
            return None

        await source_message.click(
            i=row,
            j=column,
        )

        # Source Bot कुछ समय में Details मैसेज भेजता है
        detail = await wait_for_story_details(
            old_ids,
            timeout=45,
        )

        if not detail:
            # संभव है उसी मैसेज को Edit किया गया हो
            source_message = await client.get_messages(
                SOURCE_BOT,
                ids=source_message_id,
            )

            if source_message and (
                source_message.message or source_message.photo
            ):
                detail = source_message

        return detail


# ==================================================
# SEND STORY DETAILS
# ==================================================

async def send_details(update, detail, token):

    caption = detail.message or "कहानी की जानकारी उपलब्ध है।"

    keyboard = story_keyboard(
        token,
        update.effective_user.id,
    )

    if detail.photo:

        photo_data = await client.download_media(
            detail,
            file=bytes,
        )

        if photo_data:
            await update.effective_chat.send_photo(
                photo=BytesIO(photo_data),
                caption=caption[:1024],
                reply_markup=keyboard,
            )

            if len(caption) > 1024:
                await update.effective_chat.send_message(
                    caption[1024:4096]
                )

            return

    await update.effective_chat.send_message(
        text=caption[:4096],
        reply_markup=keyboard,
    )


# ==================================================
# SEARCH HANDLER
# ==================================================

async def search_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.message or not update.message.text:
        return

    search_text = update.message.text.strip()

    if len(search_text) < 2:
        return

    status = await update.message.reply_text(
        "🔎 कहानी खोज रहा हूँ..."
    )

    try:
        result, error = await search_story(search_text)

        if error:
            await status.edit_text("❌ " + error)
            return

        keyboard = []

        for choice in result["choices"]:

            token = uuid.uuid4().hex[:10]

            pending_stories[token] = {
                "user_id": update.effective_user.id,
                "chat_id": update.effective_chat.id,
                "source_message_id": result["source_message_id"],
                "row": choice["row"],
                "column": choice["column"],
                "label": choice["label"],
            }

            keyboard.append([
                InlineKeyboardButton(
                    choice["label"][:60],
                    callback_data=f"story:{token}",
                )
            ])

        await status.edit_text(
            "📚 ये कहानियाँ मिली हैं:\n\n"
            "अपनी पसंद की कहानी चुनें:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    except Exception:
        log.exception("Search failed")
        await status.edit_text(
            "❌ सर्च में समस्या आई। Render Logs देखें।"
        )


# ==================================================
# STORY SELECTION
# ==================================================

async def story_callback(update, context):

    query = update.callback_query
    await query.answer()

    token = query.data.split(":", 1)[1]
    item = pending_stories.get(token)

    if not item:
        await query.edit_message_text(
            "⌛ यह सर्च पुरानी हो गई है। फिर से सर्च करें।"
        )
        return

    if query.from_user.id != item["user_id"]:
        await query.answer(
            "यह किसी दूसरे यूज़र की सर्च है।",
            show_alert=True,
        )
        return

    await query.edit_message_text(
        f"⏳ {item['label']} की Details प्राप्त कर रहा हूँ..."
    )

    try:
        detail = await open_story(
            item["source_message_id"],
            item["row"],
            item["column"],
        )

        if not detail:
            await query.edit_message_text(
                "❌ कहानी की Details नहीं मिली।"
            )
            return

        story_token = uuid.uuid4().hex[:10]

        pending_stories[story_token] = {
            "user_id": query.from_user.id,
            "chat_id": item["chat_id"],
            "detail_message_id": detail.id,
            "label": item["label"],
        }

        await send_details(
            update,
            detail,
            story_token,
        )

        await query.delete_message()

    except Exception:
        log.exception("Story opening failed")
        await query.edit_message_text(
            "❌ कहानी खोलने में समस्या आई।"
        )


# ==================================================
# EPISODE MEDIA COLLECTION
# ==================================================

def get_media_type(message):

    if not message.media:
        return None

    mime = ""

    if message.file:
        mime = message.file.mime_type or ""

    if mime.startswith("audio/"):
        return "audio"

    if mime.startswith("video/"):
        return "video"

    if message.voice:
        return "audio"

    if message.video:
        return "video"

    if message.document:
        return "document"

    return None


async def send_media_to_user(context, chat_id, message):

    media_type = get_media_type(message)

    if not media_type:
        return False

    data = await client.download_media(
        message,
        file=bytes,
    )

    if not data:
        return False

    file_name = "episode"

    if message.file and message.file.name:
        file_name = message.file.name

    file_obj = BytesIO(data)
    file_obj.name = file_name

    caption = (message.message or "")[:900]

    if media_type == "audio":
        await context.bot.send_audio(
            chat_id=chat_id,
            audio=file_obj,
            caption=caption or None,
        )

    elif media_type == "video":
        await context.bot.send_video(
            chat_id=chat_id,
            video=file_obj,
            caption=caption or None,
        )

    else:
        await context.bot.send_document(
            chat_id=chat_id,
            document=file_obj,
            caption=caption or None,
        )

    return True


async def collect_episodes(context, chat_id, old_ids, timeout=120):

    delivered = set()
    last_new_time = asyncio.get_running_loop().time()
    started = last_new_time

    while asyncio.get_running_loop().time() - started < timeout:

        messages = await source_messages(limit=100)

        for message in reversed(messages):

            if message.id in old_ids or message.id in delivered:
                continue

            if not get_media_type(message):
                continue

            try:
                await send_media_to_user(
                    context,
                    chat_id,
                    message,
                )

                delivered.add(message.id)
                last_new_time = asyncio.get_running_loop().time()

            except Exception:
                log.exception(
                    "Could not transfer episode %s",
                    message.id,
                )

        # नया Media आना बंद होने पर समाप्त
        if delivered and (
            asyncio.get_running_loop().time() - last_new_time > 12
        ):
            break

        await asyncio.sleep(2)

    return len(delivered)


# ==================================================
# EPISODE MODE AND RANGE
# ==================================================

async def get_story_record(token, user_id):

    item = pending_stories.get(token)

    if not item:
        return None

    if item["user_id"] != user_id:
        return None

    if not has_access(user_id):
        return None

    return item


async def run_episode_job(
    context,
    chat_id,
    token,
    action,
    mode,
    episode_range=None,
):

    item = pending_stories.get(token)

    if not item:
        await context.bot.send_message(
            chat_id,
            "❌ कहानी का रिकॉर्ड नहीं मिला। फिर से सर्च करें।",
        )
        return

    status = await context.bot.send_message(
        chat_id,
        "⏳ Source Bot से Episodes प्राप्त कर रहा हूँ...",
    )

    try:

        async with source_lock:

            old_messages = await source_messages(limit=100)
            old_ids = {m.id for m in old_messages}

            detail = await client.get_messages(
                SOURCE_BOT,
                ids=item["detail_message_id"],
            )

            if not detail or not detail.buttons:
                await status.edit_text(
                    "❌ Source Bot का Details पेज नहीं मिला।"
                )
                return

            # पहले Audio या Video Mode चुनें
            mode_words = (
                ["audio mode"]
                if mode == "audio"
                else ["video mode"]
            )

            mode_button = find_button(detail, mode_words)

            if mode_button:
                await detail.click(
                    i=mode_button[0],
                    j=mode_button[1],
                )
                await asyncio.sleep(2)

            # Mode बदलने के बाद Source Bot का नया पेज
            current = await client.get_messages(
                SOURCE_BOT,
                ids=detail.id,
            )

            if not current or not current.buttons:
                latest = await find_latest_button_message(
                    ["all episodes", "select episodes"]
                )
                if latest:
                    current = latest

            if not current or not current.buttons:
                await status.edit_text(
                    "❌ Episode वाले बटन नहीं मिले।"
                )
                return

            if action == "all":
                words = ["all episodes"]

            else:
                words = ["select episodes"]

            selected_button = find_button(current, words)

            if not selected_button:
                await status.edit_text(
                    "❌ Episode विकल्प नहीं मिला।"
                )
                return

            await current.click(
                i=selected_button[0],
                j=selected_button[1],
            )

            await asyncio.sleep(2)

            if action == "range":

                if not episode_range:
                    await status.edit_text(
                        "❌ Episode Range नहीं मिली।"
                    )
                    return

                # Source Bot को Range भेजें
                await client.send_message(
                    SOURCE_BOT,
                    episode_range,
                )

        await status.edit_text(
            "📥 Episode प्राप्त करने की प्रक्रिया शुरू हो गई है।"
        )

        count = await collect_episodes(
            context,
            chat_id,
            old_ids,
            timeout=180,
        )

        if count:
            await status.edit_text(
                f"✅ कुल {count} Media फ़ाइलें भेज दी गईं।"
            )
        else:
            await status.edit_text(
                "❌ कोई Episode Media नहीं मिला। "
                "Source Bot के बटन और Range प्रक्रिया जाँचनी होगी।"
            )

    except Exception:
        log.exception("Episode job failed")

        await status.edit_text(
            "❌ Episode प्राप्त करने में समस्या आई। "
            "Render Logs देखें।"
        )


# ==================================================
# EPISODE BUTTON CALLBACK
# ==================================================

async def episode_callback(update, context):

    query = update.callback_query
    await query.answer()

    parts = query.data.split(":")
    action = parts[0]
    token = parts[-1]

    item = await get_story_record(
        token,
        query.from_user.id,
    )

    if not item:
        await query.answer(
            "आपको Episode Access नहीं है।",
            show_alert=True,
        )
        return

    if action == "mode":

        mode = parts[1]
        user_modes[query.from_user.id] = mode

        await query.answer(
            "Audio Mode चुना गया।" if mode == "audio"
            else "Video Mode चुना गया।"
        )

        return

    if action == "all":

        mode = user_modes.get(
            query.from_user.id,
            "audio",
        )

        await query.edit_message_text(
            "⏳ All Episodes की प्रक्रिया शुरू हो रही है..."
        )

        await run_episode_job(
            context,
            item["chat_id"],
            token,
            "all",
            mode,
        )

        return

    if action == "range":

        waiting_ranges[query.from_user.id] = token

        await query.message.reply_text(
            "🎯 कितने Episodes चाहिए?\n\n"
            "उदाहरण:\n"
            "`50-60`\n"
            "`50,52,55`\n"
            "`50`\n\n"
            "Range भेजें:",
            parse_mode="Markdown",
        )


# ==================================================
# RANGE INPUT
# ==================================================

async def range_handler(update, context):

    user_id = update.effective_user.id

    if user_id not in waiting_ranges:
        return False

    token = waiting_ranges.pop(user_id)
    item = pending_stories.get(token)

    if not item or not has_access(user_id):
        await update.message.reply_text(
            "❌ आपका Access उपलब्ध नहीं है।"
        )
        return True

    value = update.message.text.strip()

    # सिर्फ वैध Episode Range स्वीकार करें
    if not re.fullmatch(r"\d+(\s*-\s*\d+)?", value):

        await update.message.reply_text(
            "❌ सही Range लिखें। उदाहरण: 50-60"
        )
        waiting_ranges[user_id] = token
        return True

    numbers = [int(x) for x in re.findall(r"\d+", value)]

    if len(numbers) == 2:
        start, end = numbers

        if start < 1 or end < start:
            await update.message.reply_text(
                "❌ Range सही नहीं है।"
            )
            waiting_ranges[user_id] = token
            return True

        if end - start > 49:
            await update.message.reply_text(
                "एक बार में अधिकतम 50 Episodes चुनें।"
            )
            waiting_ranges[user_id] = token
            return True

    elif len(numbers) == 1:
        start = end = numbers[0]

    else:
        return True

    mode = user_modes.get(user_id, "audio")

    await update.message.reply_text(
        f"📥 Episode {value} प्राप्त किए जा रहे हैं..."
    )

    await run_episode_job(
        context,
        item["chat_id"],
        token,
        "range",
        mode,
        value,
    )

    return True


# ==================================================
# START / ID / ADMIN
# ==================================================

async def start(update, context):

    await update.message.reply_text(
        "नमस्ते! 👋\n\n"
        "कहानी का नाम भेजें और उपलब्ध विकल्पों में से कहानी चुनें।"
    )


async def myid(update, context):

    await update.message.reply_text(
        f"आपका Telegram ID: {update.effective_user.id}"
    )


async def adduser(update, context):

    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "उपयोग: /adduser USER_ID"
        )
        return

    try:
        uid = int(context.args[0])
        authorized_users.add(uid)
        save_users()

        await update.message.reply_text(
            f"✅ User {uid} को Episode Access दे दिया गया।"
        )

    except ValueError:
        await update.message.reply_text(
            "❌ सही User ID डालें।"
        )


async def removeuser(update, context):

    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "उपयोग: /removeuser USER_ID"
        )
        return

    try:
        uid = int(context.args[0])
        authorized_users.discard(uid)
        save_users()

        await update.message.reply_text(
            f"✅ User {uid} का Access हटा दिया गया।"
        )

    except ValueError:
        await update.message.reply_text(
            "❌ सही User ID डालें।"
        )


async def users(update, context):

    if not is_admin(update.effective_user.id):
        return

    if not authorized_users:
        await update.message.reply_text(
            "अभी कोई अतिरिक्त अधिकृत यूज़र नहीं है।"
        )
        return

    result = "\n".join(
        str(uid) for uid in sorted(authorized_users)
    )

    await update.message.reply_text(
        "अधिकृत यूज़र:\n\n" + result
    )


# ==================================================
# HEALTH SERVER
# ==================================================

async def health_server():

    async def handle(reader, writer):
        try:
            await reader.read(1024)

            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Length: 2\r\n"
                b"Connection: close\r\n\r\nOK"
            )

            await writer.drain()

        finally:
            writer.close()
            await writer.wait_closed()

    port = int(os.getenv("PORT", "10000"))

    return await asyncio.start_server(
        handle,
        "0.0.0.0",
        port,
    )


# ==================================================
# MAIN
# ==================================================

async def main():

    load_users()

    log.info("Connecting to Source Bot...")
    await client.start()
    log.info("Source Bot connected.")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("myid", myid))
    app.add_handler(CommandHandler("adduser", adduser))
    app.add_handler(CommandHandler("removeuser", removeuser))
    app.add_handler(CommandHandler("users", users))

    app.add_handler(
        CallbackQueryHandler(
            story_callback,
            pattern=r"^story:",
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            episode_callback,
            pattern=r"^(all|range|mode):",
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            search_and_range,
        )
    )

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    server = await health_server()

    log.info("StoryDetailsBot started.")

    try:
        await asyncio.Event().wait()

    finally:
        server.close()
        await server.wait_closed()

        await app.updater.stop()
        await app.stop()
        await app.shutdown()

        await client.disconnect()


async def search_and_range(update, context):

    handled = await range_handler(update, context)

    if handled:
        return

    await search_handler(update, context)


if __name__ == "__main__":
    asyncio.run(main())
