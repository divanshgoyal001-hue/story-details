from telethon import TelegramClient
from telethon.sessions import StringSession
import asyncio

async def main():

    api_id = int(input("Enter API ID: "))
    api_hash = input("Enter API HASH: ")

    phone = input("Enter Telegram Number (+91...): ")

    client = TelegramClient(
        StringSession(),
        api_id,
        api_hash
    )

    await client.start(phone=phone)

    print("\nYOUR SESSION STRING:\n")
    print(client.session.save())

    print("\nKeep this SESSION private!")

    await client.disconnect()


asyncio.run(main())
