"""Login da sua conta do Telegram (rode uma vez, no terminal do servidor).

Pede seu telefone, o código que chega no app do Telegram e, se tiver,
a senha de verificação em duas etapas. Cria o arquivo <SESSION_NAME>.session.
"""
import asyncio
import os

from dotenv import load_dotenv
from telethon import TelegramClient

os.chdir(os.path.dirname(os.path.abspath(__file__)))
load_dotenv()


async def main() -> None:
    client = TelegramClient(
        os.getenv("SESSION_NAME", "conta"), int(os.environ["API_ID"]), os.environ["API_HASH"]
    )
    await client.start()
    me = await client.get_me()
    print(f"\n✅ Logado como {me.first_name} (id {me.id}). Pode iniciar o bot.")
    await client.disconnect()


asyncio.run(main())
