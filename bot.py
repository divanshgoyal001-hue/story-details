
import os
import asyncio
import logging
from aiohttp import web

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    ContextTypes, filters
)

from telethon import TelegramClient, events
from telethon.sessions import StringSession

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("story-bot")

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]

ADMIN_ID = int(os.environ["ADMIN_ID"])
SOURCE_BOT = os.getenv("SOURCE_BOT", "Downloader_Q_Bot").lstrip("@")
CONTACT_USERNAME = os.getenv("CONTACT_USERNAME", "Jai_goyal001").lstrip("@")

# Access list: Admin always has full permissions.
authorized_users = set()

user_client = TelegramClient(
    StringSession(SESSION_STRING), API_ID, API_HASH
)

search_lock = asyncio.Lock()


def is_admin(user_id):
    return user_id == ADMIN_ID


def has_access(user_id):
    return is_admin(user_id) or user_id in authorized_users


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "नमस्ते! कहानी खोजने के लिए लिखें:\n"
        "/search कहानी का नाम"
    )


async def adduser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    if not is_admin(user.id):
        await update.message.reply_text("❌ यह Command केवल Admin के लिए है।")
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "उपयोग: /adduser TELEGRAM_USER_ID"
        )
        return

    new_id = int(context.args[0])

    if new_id == ADMIN_ID:
        await update.message.reply_text("यह User पहले से Admin है।")
        return

    authorized_users.add(new_id)

    await update.message.reply_text(
        f"✅ User {new_id} को Access दे दिया गया।"
    )


async def removeuser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("❌ केवल Admin यह कर सकता है।")
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "उपयोग: /removeuser TELEGRAM_USER_ID"
        )
        return

    remove_id = int(context.args[0])
    authorized_users.discard(remove_id)

    await update.message.reply_text(
        f"✅ User {remove_id} का Access हटा दिया गया।"
    )


async def users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("❌ केवल Admin यह देख सकता है।")
        return

    if not authorized_users:
        await update.message.reply_text("अभी कोई Authorized User नहीं है।")
        return

    result = "\n".join(str(uid) for uid in sorted(authorized_users))
    await update.message.reply_text("Authorized Users:\n" + result)


async def fetch_story_details(query):
    async with search_lock:
        source = await user_client.get_entity(SOURCE_BOT)
        event = asyncio.Event()
        captured = {"text": None}

        async def on_message(event_obj):
            msg = event_obj.message
            body = (msg.message or "").strip()

            if body:
                captured["text"] = body
                event.set()

        user_client.add_event_handler(
            on_message,
            events.NewMessage(chats=source, incoming=True)
        )

        try:
            await user_client.send_message(source, query)
            try:
                await asyncio.wait_for(event.wait(), timeout=35)
            except asyncio.TimeoutError:
                return None

            return captured["text"]

        finally:
            user_client.remove_event_handler(on_message)


async def show_story(update, query):
    query = query.strip()

    if not query:
        await update.message.reply_text(
            "उदाहरण: /search Garud Warrior"
        )
        return

    status = await update.message.reply_text(
        "🔎 कहानी की जानकारी खोज रहा हूँ..."
    )

    try:
        details = await fetch_story_details(query)

        if not details:
            await status.edit_text(
                "कहानी की जानकारी नहीं मिली। "
                "कहानी का नाम जाँचकर फिर कोशिश करें।"
            )
            return

        buttons = [
            [
                InlineKeyboardButton(
                    "📩 Episode लेने के लिए मुझे Message करें",
                    url=f"https://t.me/{CONTACT_USERNAME}"
                )
            ]
        ]

        if has_access(update.effective_user.id):
            buttons.append(
                [
                    InlineKeyboardButton(
                        "📖 अधिकृत Episodes के लिए Source Bot खोलें",
                        url=f"https://t.me/{SOURCE_BOT}"
                    )
                ]
            )

        await status.edit_text(
            details[:4000],
            reply_markup=InlineKeyboardMarkup(buttons),
            disable_web_page_preview=True
        )

    except Exception:
        log.exception("Story search failed")
        await status.edit_text(
            "अभी कहानी की जानकारी प्राप्त नहीं हो सकी। "
            "कृपया बाद में कोशिश करें।"
        )


async def search(update, context):
    await show_story(update, " ".join(context.args))


async def plain_text(update, context):
    text = (update.message.text or "").strip()

    if text and not text.startswith("/"):
        await show_story(update, text)


async def health(request):
    return web.Response(text="ok")


async def run_health_server():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(
        runner, "0.0.0.0", int(os.getenv("PORT", "10000"))
    )
    await site.start()
    return runner


async def main():
    await user_client.start()
    log.info("Source Telegram account connected")

    runner = await run_health_server()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("search", search))
    app.add_handler(CommandHandler("adduser", adduser))
    app.add_handler(CommandHandler("removeuser", removeuser))
    app.add_handler(CommandHandler("users", users))

    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, plain_text)
    )

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    log.info("Story Bot started")

    try:
        await asyncio.Event().wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        await runner.cleanup()
        await user_client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
