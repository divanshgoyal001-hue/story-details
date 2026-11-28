import os
import asyncio
import logging

from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)
from telethon import TelegramClient, events
from telethon.sessions import StringSession

# ==============================
# CONFIGURATION
# ==============================

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]

SOURCE_BOT = os.getenv("SOURCE_BOT", "Downloader_Q_Bot")
CONTACT_USERNAME = os.getenv("CONTACT_USERNAME", "Jai_goyal001").lstrip("@")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Telegram User Client
client = TelegramClient(
    StringSession(SESSION_STRING),
    API_ID,
    API_HASH
)

search_lock = asyncio.Lock()


# ==============================
# OLD BOT SE STORY DETAILS
# ==============================

async def get_story_details(story_name):

    async with search_lock:

        source = await client.get_entity(SOURCE_BOT)

        result = asyncio.get_running_loop().create_future()

        async def receive_message(event):

            message = event.message
            text = (message.message or "").strip()

            if text and not result.done():
                result.set_result(text)

        client.add_event_handler(
            receive_message,
            events.NewMessage(
                chats=source,
                incoming=True
            )
        )

        try:

            await client.send_message(
                source,
                story_name
            )

            try:
                details = await asyncio.wait_for(
                    result,
                    timeout=40
                )

                return details

            except asyncio.TimeoutError:

                return (
                    "❌ इस कहानी की जानकारी नहीं मिली।\n"
                    "कृपया कहानी का नाम दोबारा जाँचें।"
                )

        finally:

            client.remove_event_handler(receive_message)


# ==============================
# CONTACT BUTTON
# ==============================

def contact_button():

    keyboard = InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "📩 Episode लेने के लिए मुझे Message करें",
                url=f"https://t.me/{CONTACT_USERNAME}"
            )
        ]

    ])

    return keyboard


# ==============================
# START COMMAND
# ==============================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "🙏 स्वागत है!\n\n"
        "कहानी खोजने के लिए लिखें:\n"
        "/search Garud Warrior"
    )


# ==============================
# STORY SEARCH
# ==============================

async def search_story(update: Update, context: ContextTypes.DEFAULT_TYPE):

    story_name = " ".join(context.args).strip()

    if not story_name:

        await update.message.reply_text(
            "कहानी का नाम लिखें।\n\n"
            "उदाहरण: /search Garud Warrior"
        )

        return

    status = await update.message.reply_text(
        "🔍 कहानी की जानकारी खोजी जा रही है..."
    )

    try:

        details = await get_story_details(story_name)

        await status.edit_text(
            details[:4000],
            reply_markup=contact_button(),
            disable_web_page_preview=True
        )

    except Exception:

        logger.exception("Story search failed")

        await status.edit_text(
            "❌ अभी जानकारी प्राप्त नहीं हो सकी।"
        )


# ==============================
# DIRECT STORY NAME SEARCH
# ==============================

async def normal_message(update: Update, context: ContextTypes.DEFAULT_TYPE):

    story_name = (update.message.text or "").strip()

    if not story_name:
        return

    status = await update.message.reply_text(
        "🔍 कहानी खोजी जा रही है..."
    )

    try:

        details = await get_story_details(story_name)

        await status.edit_text(
            details[:4000],
            reply_markup=contact_button(),
            disable_web_page_preview=True
        )

    except Exception:

        logger.exception("Story search failed")

        await status.edit_text(
            "❌ जानकारी प्राप्त नहीं हो सकी।"
        )


# ==============================
# RENDER HEALTH CHECK
# ==============================

async def health(request):

    return web.Response(text="Story Bot is Online")


async def start_web_server():

    app = web.Application()

    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    runner = web.AppRunner(app)

    await runner.setup()

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        int(os.getenv("PORT", "10000"))
    )

    await site.start()

    return runner


# ==============================
# MAIN
# ==============================

async def main():

    await client.start()

    logger.info("Old Telegram Bot connected")

    runner = await start_web_server()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("search", search_story))

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            normal_message
        )
    )

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    logger.info("Story Details Bot started")

    try:

        await asyncio.Event().wait()

    finally:

        await app.updater.stop()
        await app.stop()
        await app.shutdown()

        await runner.cleanup()

        await client.disconnect()


if __name__ == "__main__":

    asyncio.run(main())
