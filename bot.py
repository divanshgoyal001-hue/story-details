
import os
import json
import uuid
import asyncio
import logging
import re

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
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ==========================================
# SETTINGS
# ==========================================

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]

ADMIN_ID = int(os.getenv("ADMIN_ID", "6582397711"))
SOURCE_BOT = os.getenv("SOURCE_BOT", "@Downloader_Q_Bot")
CONTACT_USERNAME = os.getenv("CONTACT_USERNAME", "Jai_goyal001")

USERS_FILE = "authorized_users.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

log = logging.getLogger(__name__)

client = TelegramClient(
    StringSession(SESSION_STRING),
    API_ID,
    API_HASH,
)

source_lock = asyncio.Lock()

authorized_users = set()
pending_searches = {}
pending_stories = {}
waiting_ranges = {}
user_modes = {}


# ==========================================
# USER ACCESS
# ==========================================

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


# ==========================================
# KEYBOARDS
# ==========================================

def contact_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📩 Episode लेने के लिए मुझे Message करें",
                url=f"https://t.me/{CONTACT_USERNAME.lstrip('@')}",
            )
        ]
    ])


def details_keyboard(token, user_id):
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
                "📖 Source Bot खोलें",
                url="https://t.me/Downloader_Q_Bot",
            )
        ],
    ])


# ==========================================
# SOURCE BOT
# ==========================================

async def get_source_messages(limit=30):
    return await client.get_messages(
        SOURCE_BOT,
        limit=limit,
    )


def get_button_label(button):
    return (getattr(button, "text", "") or "").strip()


def get_story_buttons(message):
    choices = []

    if not message or not message.buttons:
        return choices

    for row_index, row in enumerate(message.buttons):
        for column_index, button in enumerate(row):

            label = get_button_label(button)

            if not label:
                continue

            raw_button = getattr(button, "button", None)

            if getattr(raw_button, "url", None):
                continue

            if label.lower() in ["back", "👈 back"]:
                continue

            choices.append({
                "label": label,
                "row": row_index,
                "column": column_index,
            })

    return choices


async def search_source_story(search_text):

    async with source_lock:

        old = await get_source_messages()
        old_ids = {m.id for m in old}

        await client.send_message(
            SOURCE_BOT,
            search_text,
        )

        end_time = asyncio.get_running_loop().time() + 35

        while asyncio.get_running_loop().time() < end_time:

            messages = await get_source_messages()

            for message in messages:

                if message.id in old_ids:
                    continue

                choices = get_story_buttons(message)

                if choices:
                    return message, choices[:20]

            await asyncio.sleep(1)

    return None, []


async def open_selected_story(message_id, row, column):

    async with source_lock:

        old = await get_source_messages()
        old_ids = {m.id for m in old}

        message = await client.get_messages(
            SOURCE_BOT,
            ids=message_id,
        )

        if not message or not message.buttons:
            return None

        await message.click(
            i=row,
            j=column,
        )

        end_time = asyncio.get_running_loop().time() + 35

        while asyncio.get_running_loop().time() < end_time:

            messages = await get_source_messages()

            for result in messages:

                if result.id not in old_ids:
                    if result.message or result.photo:
                        return result

            await asyncio.sleep(1)

        return None


# ==========================================
# SEND STORY DETAILS
# ==========================================

async def send_story_details(
    update,
    detail,
    token,
):

    caption = detail.message or "कहानी की Details उपलब्ध हैं।"

    keyboard = details_keyboard(
        token,
        update.effective_user.id,
    )

    if detail.photo:

        photo_bytes = await client.download_media(
            detail,
            file=bytes,
        )

        if photo_bytes:

            await update.effective_chat.send_photo(
                photo=photo_bytes,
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


# ==========================================
# SEARCH HANDLER
# ==========================================

async def search_handler(update, context):

    if not update.message:
        return

    search_text = update.message.text.strip()

    if len(search_text) < 2:
        return

    status = await update.message.reply_text(
        "🔎 कहानी खोजी जा रही है..."
    )

    try:

        result, choices = await search_source_story(
            search_text
        )

        if not result or not choices:
            await status.edit_text(
                "❌ कोई कहानी नहीं मिली। नाम दोबारा जाँचें।"
            )
            return

        keyboard = []

        for choice in choices:

            token = uuid.uuid4().hex[:10]

            pending_searches[token] = {
                "user_id": update.effective_user.id,
                "source_message_id": result.id,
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
            "📚 अपनी पसंद की कहानी चुनें:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    except Exception:
        log.exception("Search error")

        await status.edit_text(
            "❌ Search में समस्या आई। Render Logs देखें।"
        )


# ==========================================
# STORY BUTTON
# ==========================================

async def story_callback(update, context):

    query = update.callback_query
    await query.answer()

    token = query.data.split(":", 1)[1]

    item = pending_searches.get(token)

    if not item:
        await query.message.reply_text(
            "⌛ यह Search पुरानी हो गई है। फिर से Search करें।"
        )
        return

    if item["user_id"] != query.from_user.id:
        await query.answer(
            "यह किसी दूसरे यूज़र की Search है।",
            show_alert=True,
        )
        return

    await query.edit_message_text(
        f"⏳ {item['label']} की Details प्राप्त हो रही हैं..."
    )

    try:

        detail = await open_selected_story(
            item["source_message_id"],
            item["row"],
            item["column"],
        )

        if not detail:
            await query.edit_message_text(
                "❌ कहानी की Details नहीं मिलीं।"
            )
            return

        story_token = uuid.uuid4().hex[:10]

        pending_stories[story_token] = {
            "user_id": query.from_user.id,
            "chat_id": query.message.chat_id,
            "detail_message_id": detail.id,
            "label": item["label"],
        }

        await send_story_details(
            update,
            detail,
            story_token,
        )

        await query.delete_message()

    except Exception:
        log.exception("Story detail error")

        await query.edit_message_text(
            "❌ Details प्राप्त करने में समस्या आई।"
        )


# ==========================================
# EPISODE BUTTONS
# ==========================================

async def episode_callback(update, context):

    query = update.callback_query

    await query.answer()

    parts = query.data.split(":")
    action = parts[0]
    token = parts[-1]

    item = pending_stories.get(token)

    if not item or item["user_id"] != query.from_user.id:
        await query.message.reply_text(
            "❌ कहानी का रिकॉर्ड नहीं मिला।"
        )
        return

    if not has_access(query.from_user.id):
        await query.message.reply_text(
            "❌ आपके पास Episode Access नहीं है।"
        )
        return

    if action == "mode":

        mode = parts[1]

        user_modes[query.from_user.id] = mode

        await query.message.reply_text(
            "✅ Audio Mode चुन लिया गया।"
            if mode == "audio"
            else "✅ Video Mode चुन लिया गया।"
        )
        return

    if action == "all":

        await query.message.reply_text(
            "📚 सभी Episodes देखने के लिए Source Bot खोलें।",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "📖 Source Bot खोलें",
                        url="https://t.me/Downloader_Q_Bot",
                    )
                ]
            ]),
        )
        return

    if action == "range":

        waiting_ranges[query.from_user.id] = token

        await query.message.reply_text(
            "🎯 Episode Range लिखें।\n\n"
            "उदाहरण:\n"
            "50-60\n\n"
            "अपने अधिकार वाले Episodes के लिए ही Range चुनें।"
        )
        return


# ==========================================
# RANGE INPUT
# ==========================================

async def range_handler(update, context):

    user_id = update.effective_user.id

    if user_id not in waiting_ranges:
        return False

    token = waiting_ranges[user_id]

    item = pending_stories.get(token)

    if not item or not has_access(user_id):
        waiting_ranges.pop(user_id, None)

        await update.message.reply_text(
            "❌ आपका Access उपलब्ध नहीं है।"
        )
        return True

    value = update.message.text.strip()

    if not re.fullmatch(r"\d+(\s*-\s*\d+)?", value):

        await update.message.reply_text(
            "❌ सही Range लिखें। उदाहरण: 50-60"
        )
        return True

    numbers = [int(x) for x in re.findall(r"\d+", value)]

    if len(numbers) == 2:

        start, end = numbers

        if start < 1 or end < start or end - start > 49:
            await update.message.reply_text(
                "❌ Range गलत है। एक बार में अधिकतम 50 Episodes चुनें।"
            )
            return True

    else:
        start = end = numbers[0]

    waiting_ranges.pop(user_id, None)

    mode = user_modes.get(user_id, "audio")

    await update.message.reply_text(
        f"✅ Episode Range: {start}-{end}\n"
        f"Mode: {mode.title()}\n\n"
        "📖 Episodes के लिए Source Bot खोलें।",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "📖 Source Bot खोलें",
                    url="https://t.me/Downloader_Q_Bot",
                )
            ]
        ]),
    )

    return True


# ==========================================
# ADMIN COMMANDS
# ==========================================

async def start(update, context):

    await update.message.reply_text(
        "नमस्ते! 👋\n\n"
        "कहानी का नाम भेजकर Search करें।"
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
            f"✅ User {uid} को Access दे दिया गया।"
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
            "अभी कोई अतिरिक्त यूज़र अधिकृत नहीं है।"
        )
        return

    text = "\n".join(
        str(uid) for uid in sorted(authorized_users)
    )

    await update.message.reply_text(
        "अधिकृत यूज़र:\n\n" + text
    )


# ==========================================
# MESSAGE ROUTER
# ==========================================

async def message_router(update, context):

    if not update.message or not update.message.text:
        return

    handled = await range_handler(
        update,
        context,
    )

    if handled:
        return

    await search_handler(
        update,
        context,
    )


# ==========================================
# MAIN
# ==========================================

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
            message_router,
        )
    )

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    log.info("StoryDetailsBot is running.")

    try:
        await asyncio.Event().wait()

    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
