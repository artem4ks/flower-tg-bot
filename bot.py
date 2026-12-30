import asyncio
import io
import math
import os
import random
from aiohttp import web
from aiogram import Bot, Dispatcher, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import BufferedInputFile
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

TOKEN = os.getenv("BOT_TOKEN")
WEBHOOK_PATH = "/webhook"
BASE_URL = os.getenv("RENDER_EXTERNAL_URL", "https://flower-tg-bot.onrender.com")

WORD = "ПОШЛИ В КС "
LAYERS = [
    (3, 0.30),
    (4, 0.42),
    (5, 0.55),
    (5, 0.67),
    (6, 0.78),
    (6, 0.89),
    (7, 1.00),
]

FONT_CANDIDATES = [
    "DejaVuSansMono-Bold.ttf",
    "DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
]

bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def load_font(size: int) -> ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def mix(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def curl(layer: int, bloom: float) -> float:
    return 0.08 * layer * bloom + 0.14 * math.sin(bloom * math.pi + layer * 0.5)


def petal(layer: int, u: float, v: float, bloom: float, yaw: float):
    k, length = LAYERS[layer]
    phi = 2.0 * math.pi * (layer % k) / k + layer * 0.07
    tilt = mix(0.06, 0.30 + layer * 0.21, ease_out(bloom))
    a = tilt + curl(layer, bloom) * u
    width = length * math.sin(math.pi * u) ** 0.75
    angle = phi + (v - 0.5) * 1.15 + yaw * 0.45

    radius = (0.15 + 0.85 * u) * length * (0.65 + 0.35 * math.cos((v - 0.5) * math.pi))
    x = math.cos(angle) * radius
    z = math.sin(angle) * radius
    y = -0.35 * bloom + u * length * math.cos(a) * 1.15 - 0.22 * width * (1.0 - v)
    return (x, y, z), (math.cos(angle) * 0.3, max(0.2, math.cos(a)), math.sin(angle) * 0.3)


def shade_normal(normal) -> float:
    nx, ny, nz = normal
    lx, ly, lz = -0.45, -0.70, 0.55
    dot = nx * lx + ny * ly + nz * lz
    diffuse = max(0.0, dot)
    rim = (1.0 - abs(ny)) ** 2 * 0.35
    return 0.10 + 0.78 * diffuse + rim


def pink_shade(val: float):
    v = max(0.0, min(1.2, val))
    if v < 0.65:
        t = v / 0.65
        return (int(mix(55, 255, t)), int(mix(8, 95, t)), int(mix(42, 185, t)))
    t = min(1.0, (v - 0.65) / 0.55)
    return (255, int(mix(95, 250, t)), int(mix(185, 255, t)))


def project(pt, yaw: float, width: int, height: int):
    x, y, z = pt
    ca, sa = math.cos(yaw), math.sin(yaw)
    rx = x * ca - z * sa
    rz = x * sa + z * ca
    pitch = 0.48
    cp, sp = math.cos(pitch), math.sin(pitch)
    ry = y * cp - rz * sp
    rz2 = y * sp + rz * cp
    dist = 3.2 + rz2
    if dist <= 0.25:
        return None
    scale = min(width, height) * 0.58 / dist
    sx = width * 0.5 + rx * scale
    sy = height * 0.55 - ry * scale
    return sx, sy, rz2


def render_frame(t: float, width: int = 640, height: int = 640) -> Image.Image:
    font = load_font(15)
    base = Image.new("RGB", (width, height), (4, 2, 6))
    draw = ImageDraw.Draw(base)

    # Заголовок вверху, как в видео
    title_font = load_font(22)
    draw.text((width * 0.5 - 68, 22), "для тебя:", fill=(245, 235, 245), font=title_font)

    bloom = ease_out(t / 0.72)
    dissolve = max(0.0, (t - 0.78) / 0.22)
    yaw = t * 1.1

    cols = width // 12
    rows = height // 15
    zbuf = [[1e9 for _ in range(cols)] for _ in range(rows)]
    glyphs = []

    for layer_idx in range(len(LAYERS)):
        layer_bloom = ease_out(bloom * 1.2 - layer_idx * 0.08)
        if layer_bloom <= 0.01:
            continue
        for u_step in range(16):
            u = u_step / 15.0
            for v_step in range(13):
                v = v_step / 12.0
                pt, normal = petal(layer_idx, u, v, layer_bloom, yaw)
                proj = project(pt, yaw, width, height)
                if proj is None:
                    continue
                sx, sy, depth = proj
                gx = int(sx // 12)
                gy = int(sy // 15)
                if not (0 <= gx < cols and 0 <= gy < rows):
                    continue
                if depth < zbuf[gy][gx]:
                    zbuf[gy][gx] = depth
                    ch = WORD[(gx + gy * 3) % len(WORD)]
                    val = shade_normal(normal)
                    glyphs.append((depth, gx, gy, sx, sy, ch, val))

    glyphs.sort(key=lambda item: item[0], reverse=True)
    rng = random.Random(int(t * 100))

    for _, gx, gy, sx, sy, ch, val in glyphs:
        if ch == " ":
            continue
        if dissolve > 0.0:
            # Разлёт частиц в конце цикла (как в видео)
            if rng.random() < dissolve * 0.85:
                continue
            sx += (gx - cols * 0.5) * dissolve * 28.0 + rng.uniform(-10, 10) * dissolve
            sy += dissolve * 36.0 + math.sin(t * 12 + gx) * 14.0 * dissolve
            val *= max(0.2, 1.0 - dissolve * 0.7)
        color = pink_shade(val)
        draw.text((sx, sy), ch, fill=color, font=font)

    glow = base.filter(ImageFilter.GaussianBlur(radius=5))
    glow_dim = glow.point(lambda p: int(p * 0.55))
    return ImageChops.lighter(glow_dim, base)


def build_bloom_gif() -> bytes:
    frames = []
    total_frames = 14
    for i in range(total_frames):
        t = i / (total_frames - 1)
        frame = render_frame(t=t, width=640, height=640)
        frames.append(frame.convert("P", palette=Image.ADAPTIVE, colors=256))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=115,
        loop=0,
        optimize=False,
    )
    return buf.getvalue()


async def send_bloom_animation(message: types.Message) -> None:
    status_msg = await message.answer("Раскрываю цветок…")
    gif_bytes = await asyncio.to_thread(build_bloom_gif)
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
