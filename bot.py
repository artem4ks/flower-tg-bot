import io
import math
import os
from aiohttp import web
from aiogram import Bot, Dispatcher, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import BufferedInputFile
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from PIL import Image, ImageDraw, ImageFilter, ImageFont

TOKEN = os.getenv("BOT_TOKEN")
WEBHOOK_PATH = "/webhook"
BASE_URL = os.getenv("RENDER_EXTERNAL_URL", "https://flower-tg-bot.onrender.com")

PHRASE = "ПОШЛИ В КС "
LAYERS = [
    (3, 0.30),
    (4, 0.42),
    (5, 0.55),
    (5, 0.67),
    (6, 0.78),
    (6, 0.89),
    (7, 1.00),
]

bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def mix(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def rotate_xy(x: float, y: float, angle: float):
    ca, sa = math.cos(angle), math.sin(angle)
    return x * ca - y * sa, x * sa + y * ca


def project_point(x: float, y: float, z: float, yaw: float, scale: float, cx: float, cy: float):
    rx, rz = rotate_xy(x, z, yaw)
    # Лёгкий наклон камеры сверху для объёма цветка
    pitch = 0.45
    ry, rz2 = rotate_xy(y, rz, pitch)
    dist = 3.4 + rz2
    if dist <= 0.2:
        return None
    f = scale / dist
    return cx + rx * f, cy - ry * f, rz2


def shade_color(brightness: float):
    b = max(0.0, min(1.0, brightness))
    # От тёмно-бордового к ярко-розовому и белому блику в центре
    if b < 0.65:
        t = b / 0.65
        r = int(mix(45, 255, t))
        g = int(mix(6, 70, t))
        b_ch = int(mix(32, 165, t))
    else:
        t = (b - 0.65) / 0.35
        r = 255
        g = int(mix(70, 245, t))
        b_ch = int(mix(165, 250, t))
    return (r, g, b_ch)


def render_bloom_frame(t: float, width: int = 720, height: int = 720, yaw: float = 0.0) -> Image.Image:
    bloom = ease_out_cubic(t / 0.75)
    img = Image.new("RGB", (width, height), (5, 3, 7))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    cx, cy = width * 0.5, height * 0.54
    scale = min(width, height) * 0.62

    points = []
    phrase_len = len(PHRASE)
    idx = 0

    for layer_idx, (petals, radius_factor) in enumerate(LAYERS):
        layer_bloom = ease_out_cubic((bloom * 1.25) - layer_idx * 0.09)
        if layer_bloom <= 0.01:
            continue

        for p in range(petals):
            base_angle = (2.0 * math.pi * p) / petals + layer_idx * 0.35 + yaw * 0.35
            for u_step in range(14):
                u = u_step / 13.0
                for v_step in range(8):
                    v = v_step / 7.0

                    # Форма лепестка с чашевидным подъёмом
                    petal_curve = math.sin(u * math.pi) ** 0.75
                    r = radius_factor * layer_bloom * (0.22 + 0.78 * u) * (0.65 + 0.35 * math.cos((v - 0.5) * math.pi))
                    theta = base_angle + (v - 0.5) * (1.15 / max(1, petals * 0.35))

                    px = math.cos(theta) * r
                    pz = math.sin(theta) * r
                    py = (
                        -0.45 * layer_bloom
                        + (u ** 1.45) * 0.95 * layer_bloom
                        - 0.28 * petal_curve * (1.0 - v)
                        + 0.12 * math.sin(u * math.pi * 2.0) * layer_bloom
                    )

                    proj = project_point(px, py, pz, yaw, scale, cx, cy)
                    if proj is None:
                        continue
                    sx, sy, depth = proj

                    # Нормаль/освещение
                    normal_y = max(0.0, min(1.0, 0.5 + 0.5 * math.cos((v - 0.5) * math.pi)))
                    rim = (1.0 - abs(v - 0.5) * 2.0) ** 2 * 0.35
                    brightness = 0.25 + 0.75 * (0.65 * normal_y + rim + 0.2 * u)

                    ch = PHRASE[(idx + int(u_step * 2 + v_step)) % phrase_len]
                    idx += 1
                    points.append((depth, sx, sy, ch, brightness))

    # Сортировка от дальних точек к ближним (z-buffer по глубине)
    points.sort(key=lambda item: item[0], reverse=True)

    for _, sx, sy, ch, brightness in points:
        if 0 <= sx < width - 10 and 0 <= sy < height - 12:
            color = shade_color(brightness)
            draw.text((sx, sy), ch, fill=color, font=font)

    # Неоновый bloom как на видео
    glow = img.filter(ImageFilter.GaussianBlur(radius=7))
    result = Image.blend(img, glow, alpha=0.45)
    return result


def build_bloom_gif() -> bytes:
    frames = []
    total_frames = 14
    for i in range(total_frames):
        progress = i / (total_frames - 1)
        yaw = progress * 0.9
        frame = render_bloom_frame(t=progress, width=540, height=540, yaw=yaw)
        frames.append(frame.convert("P", palette=Image.ADAPTIVE, colors=128))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=110,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()


async def send_bloom_animation(message: types.Message) -> None:
    status_msg = await message.answer("Раскрываю цветок…")
    gif_bytes = build_bloom_gif()
    file = BufferedInputFile(gif_bytes, filename="flower.gif")
    await message.answer_animation(animation=file, caption="для тебя:")
    try:
        await status_msg.delete()
    except Exception:
        pass


@dp.message(Command("start"))
async def cmd_start(message: types.Message) -> None:
    await send_bloom_animation(message)


@dp.message(Command("flower"))
async def cmd_flower(message: types.Message) -> None:
    await send_bloom_animation(message)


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
