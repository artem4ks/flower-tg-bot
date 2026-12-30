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


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def curl(layer: int, bloom: float) -> float:
    return 0.14 * layer * bloom + 0.18 * math.sin(bloom * math.pi + layer * 0.55)


def rotate_yaw(x: float, z: float, yaw: float):
    ca, sa = math.cos(yaw), math.sin(yaw)
    return x * ca - z * sa, x * sa + z * ca


def petal(layer: int, i: int, u: float, v: float, bloom: float):
    k, length = LAYERS[layer]
    phi = 2.0 * math.pi * i / k + layer * 0.42
    # Раскрытие лепестков в чашу розы (как на видео)
    open_t = ease(min(1.0, bloom * 1.15))
    tilt = mix(0.18, 0.42 + layer * 0.14, open_t)
    a = tilt + curl(layer, open_t) * u

    width = length * (0.45 + 0.75 * math.sin(math.pi * u) ** 0.7)
    side = (v - 0.5) * 2.0  # -1..1
    cup = (1.0 - side * side) * 0.28 * length

    r = (0.12 + 0.95 * u) * length * (0.72 + 0.28 * math.cos(side * math.pi * 0.5))
    theta = phi + side * (0.78 / max(1.0, k * 0.26))

    x = math.cos(theta) * r * math.sin(a) * 1.55
    z = math.sin(theta) * r * math.sin(a) * 1.55
    y = (
        -0.38 * open_t
        + (u ** 1.25) * length * math.cos(a) * 1.15
        - cup * (1.0 - u * 0.4)
        + 0.08 * math.sin(u * math.pi * 2.0) * open_t
    )

    # Нормаль для объёмного освещения лепестка
    nx = math.cos(theta) * 0.55 + side * 0.35
    ny = max(0.15, math.cos(a) * 0.75 + (1.0 - abs(side)) * 0.35)
    nz = math.sin(theta) * 0.55
    norm = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    return (x, y, z), (nx / norm, ny / norm, nz / norm)


def shade_normal(normal, light=(-0.45, -0.70, 0.55)) -> float:
    nx, ny, nz = normal
    lx, ly, lz = light
    diffuse = max(0.0, nx * lx + ny * ly + nz * lz)
    rim = ((1.0 - abs(ny)) ** 2) * 0.45
    return min(1.35, 0.22 + 0.85 * diffuse + rim)


def pink_shade(val: float):
    v = max(0.0, min(1.35, val))
    if v < 0.55:
        t = v / 0.55
        return (int(mix(95, 235, t)), int(mix(12, 55, t)), int(mix(70, 155, t)))
    if v < 0.95:
        t = (v - 0.55) / 0.40
        return (int(mix(235, 255, t)), int(mix(55, 165, t)), int(mix(155, 225, t)))
    t = (v - 0.95) / 0.40
    return (255, int(mix(165, 252, t)), int(mix(225, 255, t)))


def project(pt, yaw: float, cols: int, rows: int):
    x, y, z = pt
    rx, rz = rotate_yaw(x, z, yaw)
    pitch = 0.62
    cp, sp = math.cos(pitch), math.sin(pitch)
    ry = y * cp - rz * sp
    rz2 = y * sp + rz * cp
    dist = 2.55 + rz2 * 0.35
    if dist <= 0.3:
        return None
    # Крупный масштаб: роза занимает ~65–75% ширины кадра
    scale = min(cols, rows) * 0.62 / dist
    gx = cols * 0.5 + rx * scale
    gy = rows * 0.56 - ry * scale
    return gx, gy, rz2


def render_bloom_frame(t: float, width: int = 640, height: int = 640) -> Image.Image:
    cell_w, cell_h = 9, 12
    cols = width // cell_w
    rows = height // cell_h

    font = load_font(12)
    title_font = load_font(24)

    base = Image.new("RGB", (width, height), (5, 3, 8))
    draw = ImageDraw.Draw(base)

    title = "для тебя:"
    bbox = draw.textbbox((0, 0), title, font=title_font)
    tw = bbox[2] - bbox[0]
    draw.text(((width - tw) * 0.5, 36), title, fill=(248, 242, 248), font=title_font)

    bloom = ease(min(1.0, t / 8.5))
    yaw = t * 0.22 + 0.45

    # Собираем плотный облачный массив точек для каждого слоя
    zbuf = [[math.inf for _ in range(cols)] for _ in range(rows)]
    cells = {}

    for layer_idx, (k, _) in enumerate(LAYERS):
        layer_bloom = ease(max(0.0, min(1.0, bloom * 1.25 - layer_idx * 0.07)))
        if layer_bloom <= 0.02:
            continue
        for i in range(k):
            for iu in range(18):
                u = iu / 17.0
                for iv in range(15):
                    v = iv / 14.0
                    p, normal = petal(layer_idx, i, u, v, layer_bloom)
                    proj = project(p, yaw=yaw, cols=cols, rows=rows)
                    if proj is None:
                        continue
                    fx, fy, depth = proj
                    x = int(fx)
                    y = int(fy)
                    if not (2 <= x < cols - 2 and 6 <= y < rows - 2):
                        continue
                    if depth < zbuf[y][x]:
                        zbuf[y][x] = depth
                        ch = WORD[(x + y * 3) % len(WORD)]
                        val = shade_normal(normal) + (layer_idx / len(LAYERS)) * 0.15
                        cells[(x, y)] = (ch, val, depth)

    # Распад на частицы после t > 10.6 (как на видео)
    dissolve = max(0.0, (t - 10.6) / (15.0 - 10.6))
    rng = random.Random(int(t * 1000))

    items = sorted(cells.items(), key=lambda kv: kv[1][2], reverse=True)
    for (x, y), (ch, val, _) in items:
        if ch == " ":
            continue
        px = x * cell_w
        py = y * cell_h
        shade = val
        if dissolve > 0.0:
            fade = dissolve ** 1.7
            if rng.random() < min(0.96, fade * 0.95):
                continue
            dt = dissolve * 2.2
            vx = 60.0 * dt
            px += vx * 0.45 + (x - cols * 0.5) * dissolve * 16.0
            py += math.sin(t * 3.0 + (x + y) * 0.2) * 18.0 * dt + dissolve * 28.0
            shade = max(0.18, val * (1.0 - fade * 0.7))
        draw.text((px, py), ch, fill=pink_shade(shade), font=font)

    # Glow как на видео: radius=5, strength=0.55 поверх базового слоя
    glow = base.filter(ImageFilter.GaussianBlur(radius=5))
    glow_mix = glow.point(lambda p: int(p * 0.55))
    return ImageChops.lighter(base, glow_mix)


def build_bloom_gif() -> bytes:
    frames = []
    total_frames = 18
    for i in range(total_frames):
        t = (i / (total_frames - 1)) * 15.0
        frame = render_bloom_frame(t=t, width=640, height=640)
        frames.append(frame.convert("P", palette=Image.ADAPTIVE, colors=256))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=110,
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
