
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


def details_keyboard(token, user_id):
    if not has_access(user_id):
        return contact_keyboard()

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📚 All Episodes",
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


# =============== EVENT-BASED WAIT ===============

async def wait_for_source_message(timeout=25, old_ids=None):
    """
    Polling के बजाय Source Bot के नए या edited message का इंतज़ार।
    """
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    old_ids = old_ids or set()

    async def on_new(event):
        if event.chat_id and event.message.id not in old_ids:
            if not future.done():
                future.set_result(event.message)

    async def on_edit(event):
        if event.chat_id and event.message.id not in old_ids:
            if not future.done():
                future.set_result(event.message)

    new_handler = on_new
    edit_handler = on_edit

    client.add_event_handler(
        new_handler,
        events.NewMessage(chats=SOURCE_BOT),
    )
    client.add_event_handler(
        edit_handler,
        events.MessageEdited(chats=SOURCE_BOT),
    )

    try:
        return await asyncio.wait_for(future, timeout=timeout)
    except asyncio.TimeoutError:
        return None
    finally:
        client.remove_event_handler(
            new_handler,
            events.NewMessage(chats=SOURCE_BOT),
        )
        client.remove_event_handler(
            edit_handler,
            events.MessageEdited(chats=SOURCE_BOT),
        )


def extract_buttons(message):
    result = []

    if not message or not message.buttons:
        return result

    for row_index, row in enumerate(message.buttons):
        for col_index, button in enumerate(row):
            label = (getattr(button, "text", "") or "").strip()
            raw = getattr(button, "button", None)

            if not label or getattr(raw, "url", None):
                continue

            if label.lower() in ("back", "👈 back"):
                continue

            result.append({
                "label": label,
                "row": row_index,
                "col": col_index,
            })

    return result


# =============== SEARCH SOURCE ===============

async def search_source(text):
    async with source_lock:
        old = await client.get_messages(SOURCE_BOT, limit=10)
        old_ids = {m.id for m in old}

        # पहले event listener, फिर request
        waiter = asyncio.create_task(
            wait_for_source_message(
                timeout=25,
                old_ids=old_ids,
            )
        )

        await asyncio.sleep(0.05)
        await client.send_message(SOURCE_BOT, text)

        result = await waiter

        if not result:
            return None, []

        buttons = extract_buttons(result)

        return result, buttons[:20]


async def open_story(message_id, row, col):
    async with source_lock:
        message = await client.get_messages(
            SOURCE_BOT,
            ids=message_id,
        )

        if not message or not message.buttons:
            return None

        # Click से पहले नए/edit हुए मैसेज का इंतज़ार शुरू
        waiter = asyncio.create_task(
            wait_for_source_message(
                timeout=25,
                old_ids=set(),
            )
        )

        await asyncio.sleep(0.05)
        await message.click(i=row, j=col)

        return await waiter


# =============== SEND DETAILS ===============

async def send_details(update, detail, token):
    caption = detail.message or "कहानी की जानकारी उपलब्ध नहीं है।"

    keyboard = details_keyboard(
        token,
        update.effective_user.id,
    )

    if detail.photo:
        photo = await client.download_media(detail, file=bytes)

        if photo:
            await update.effective_chat.send_photo(
                photo=photo,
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


# =============== SEARCH HANDLER ===============

async def search_handler(update, context):
    text = update.message.text.strip()

    if len(text) < 2:
        return

    status = await update.message.reply_text("🔎 खोज रहा हूँ...")

    try:
        message, buttons = await search_source(text)

        if not message or not buttons:
            await status.edit_text(
                "❌ कोई कहानी नहीं मिली। नाम जाँचकर फिर कोशिश करें।"
            )
            return

        keyboard = []

        for button in buttons:
            token = uuid.uuid4().hex[:10]

            searches[token] = {
                "user_id": update.effective_user.id,
                "message_id": message.id,
                "row": button["row"],
                "col": button["col"],
                "label": button["label"],
            }

            keyboard.append([
                InlineKeyboardButton(
                    button["label"][:60],
                    callback_data=f"story:{token}",
                )
            ])

        await status.edit_text(
            "📚 अपनी पसंद की कहानी चुनें:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    except Exception:
        log.exception("Search failed")
        await status.edit_text(
            "❌ Search में समस्या आई। थोड़ी देर बाद कोशिश करें।"
        )


# =============== STORY CALLBACK ===============

async def story_callback(update, context):
    query = update.callback_query
    await query.answer()

    token = query.data.split(":", 1)[1]
    item = searches.get(token)

    if not item or item["user_id"] != query.from_user.id:
        await query.message.reply_text(
            "❌ यह Search उपलब्ध नहीं है। दोबारा Search करें।"
        )
        return

    await query.edit_message_text("⏳ कहानी की Details ला रहा हूँ...")

    try:
        detail = await open_story(
            item["message_id"],
            item["row"],
            item["col"],
        )

        if not detail:
            await query.message.reply_text(
                "❌ Source Bot से Details का जवाब नहीं मिला।"
            )
            return

        story_token = uuid.uuid4().hex[:10]

        stories[story_token] = {
            "user_id": query.from_user.id,
            "chat_id": query.message.chat_id,
            "detail_message_id": detail.id,
            "label": item["label"],
        }

        await send_details(update, detail, story_token)

        await query.delete_message()

    except Exception:
        log.exception("Details failed")
        await query.message.reply_text(
            "❌ Details लाने में समस्या हुई।"
        )


# =============== EPISODE CONTROLS ===============

async def episode_callback(update, context):
    query = update.callback_query
    await query.answer()

    parts = query.data.split(":")
    action = parts[0]
    token = parts[-1]

    item = stories.get(token)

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
            f"✅ {mode.title()} Mode चुना गया।"
        )
        return

    if action == "all":
        await query.message.reply_text(
            "📚 Episodes देखने के लिए Source Bot खोलें।",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "📖 Source Bot खोलें",
                    url="https://t.me/Downloader_Q_Bot",
                )
            ]]),
        )
        return

    if action == "range":
        waiting_ranges[query.from_user.id] = token

        await query.message.reply_text(
            "🎯 Episode Range लिखें।\n\n"
            "उदाहरण: 50-60"
        )


# =============== RANGE HANDLER ===============

async def range_handler(update, context):
    uid = update.effective_user.id

    if uid not in waiting_ranges:
        return False

    token = waiting_ranges[uid]
    item = stories.get(token)

    if not item or not has_access(uid):
        waiting_ranges.pop(uid, None)
        await update.message.reply_text("❌ Access उपलब्ध नहीं है।")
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
    else:
        start = end = numbers[0]

    if start < 1 or end < start or end - start > 49:
        await update.message.reply_text(
            "❌ एक बार में 1 से 50 Episodes तक चुनें।"
        )
        return True

    waiting_ranges.pop(uid, None)

    mode = user_modes.get(uid, "audio")

    await update.message.reply_text(
        f"✅ Range: {start}-{end}\n"
        f"Mode: {mode.title()}\n\n"
        "Episodes देखने के लिए Source Bot खोलें।",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "📖 Source Bot खोलें",
                url="https://t.me/Downloader_Q_Bot",
            )
        ]]),
    )

    return True


# =============== COMMANDS ===============

async def start(update, context):
    await update.message.reply_text(
        "नमस्ते! 👋\nकहानी का नाम भेजकर Search करें।"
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
            f"✅ {uid} को Access दे दिया गया।"
        )
    except ValueError:
        await update.message.reply_text("❌ सही User ID डालें।")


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
            f"✅ {uid} का Access हटा दिया गया।"
        )
    except ValueError:
        await update.message.reply_text("❌ सही User ID डालें।")


async def users(update, context):
    if not is_admin(update.effective_user.id):
        return

    if not authorized_users:
        await update.message.reply_text("कोई अतिरिक्त यूज़र नहीं है।")
        return

    await update.message.reply_text(
        "Authorized Users:\n" +
        "\n".join(str(x) for x in sorted(authorized_users))
    )


# =============== MESSAGE ROUTER ===============

async def message_router(update, context):
    if not update.message or not update.message.text:
        return

    if await range_handler(update, context):
        return

    await search_handler(update, context)


# =============== MAIN ===============

async def main():
    load_users()

    log.info("Connecting Telegram client...")
    await client.start()
    log.info("Telegram client connected.")

    app = Application.builder().token(BOT_TOKEN).build()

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
