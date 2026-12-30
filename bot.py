
import asyncio
import math
import os
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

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


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
