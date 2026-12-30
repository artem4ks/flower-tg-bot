
import asyncio
import math
import os
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiohttp import web
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
TOKEN = os.getenv("BOT_TOKEN")

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()

PHRASE = "ПОШЛИ В КС "

WIDTH = 43
HEIGHT = 21

def make_flower(phase):
    result = []

    for y in range(HEIGHT):
        line = ""

        for x in range(WIDTH):
            nx = (x - WIDTH / 2) / 9
            ny = (y - HEIGHT / 2) / 7

            angle = math.atan2(ny, nx)
            radius = math.sqrt(nx**2 + ny**2)

            flower_radius = (
                0.72 + 0.23 * math.cos(6 * angle)
            )

            if radius < flower_radius:
                index = (x + phase + y * 2) % len(PHRASE)
                line += PHRASE[index]
            else:
                line += " "

        result.append(line)

    return "\n".join(result)


@dp.message(Command("flower"))
async def flower(message: types.Message):
    animation = await message.answer("<pre>🌸</pre>")

    for frame in range(100):
        picture = make_flower(frame)

        try:
            await animation.edit_text(
                f"<pre>{picture}</pre>"
            )
        except Exception:
            pass

        await asyncio.sleep(0.8)


WEBHOOK_PATH = "/webhook"
BASE_URL = os.getenv("RENDER_EXTERNAL_URL", "https://flower-tg-bot.onrender.com")


async def on_startup(bot: Bot) -> None:
    await bot.set_webhook(f"{BASE_URL}{WEBHOOK_PATH}")


def main() -> None:
    dp.startup.register(on_startup)
    app = web.Application()
    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    port = int(os.getenv("PORT", "10000"))
    web.run_app(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
