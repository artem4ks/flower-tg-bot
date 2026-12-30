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
    return 0.08 * layer * bloom + 0.14 * math.sin(bloom * math.pi + layer * 0.5)


def rotate_yaw(x: float, z: float, yaw: float):
    ca, sa = math.cos(yaw), math.sin(yaw)
    return x * ca - z * sa, x * sa + z * ca


def along(dist: float, angle: float):
    return math.sin(angle) * dist, math.cos(angle) * dist


def petal(layer: int, i: int, u: float, v: float, bloom: float):
    k, length = LAYERS[layer]
    phi = 2.0 * math.pi * i / k + layer * 0.07
    tilt = mix(0.06, 0.30 + layer * 0.21, ease(bloom))
    a = tilt + curl(layer, bloom) * u
    width = length * (math.sin(math.pi * u) ** 0.75)

    r_along, y_along = along(u * length, a)
    offset_v = (v - 0.5) * width
    x_local = r_along + offset_v * 0.35
    z_local = offset_v
    x, z = rotate_yaw(x_local, z_local, phi)
    y = -0.35 * bloom + y_along - 0.18 * width * (1.0 - v)

    # Приблизительная нормаль поверхности лепестка
    nx = math.cos(phi) * 0.35 + (v - 0.5) * 0.4
    ny = max(0.15, math.cos(a))
    nz = math.sin(phi) * 0.35
    norm = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    return (x, y, z), (nx / norm, ny / norm, nz / norm)


def shade_normal(normal, light=(-0.45, -0.70, 0.55)) -> float:
    nx, ny, nz = normal
    lx, ly, lz = light
    diffuse = max(0.0, nx * lx + ny * ly + nz * lz)
    rim = ((1.0 - abs(ny)) ** 2) * 0.35
    return 0.10 + 0.78 * diffuse + rim


def pink_shade(val: float):
    v = max(0.0, min(1.25, val))
    if v < 0.65:
        t = v / 0.65
        return (int(mix(55, 255, t)), int(mix(8, 95, t)), int(mix(42, 185, t)))
    t = min(1.0, (v - 0.65) / 0.60)
    return (255, int(mix(95, 252, t)), int(mix(185, 255, t)))


def project(pt, yaw: float, cols: int, rows: int):
    x, y, z = pt
    rx, rz = rotate_yaw(x, z, yaw)
    pitch = 0.46
    cp, sp = math.cos(pitch), math.sin(pitch)
    ry = y * cp - rz * sp
    rz2 = y * sp + rz * cp
    dist = 3.1 + rz2
    if dist <= 0.25:
        return None
    scale = min(cols * 0.55, rows * 0.48) / dist
    gx = cols * 0.5 + rx * scale
    gy = rows * 0.56 - ry * scale
    return gx, gy, rz2


def grid_16x13():
    for iu in range(16):
        u = iu / 15.0
        for iv in range(13):
            v = iv / 12.0
            yield u, v


def render_bloom_frame(t: float, width: int = 640, height: int = 640) -> Image.Image:
    cell_w, cell_h = 12, 15
    cols = width // cell_w
    rows = height // cell_h

    font = load_font(14)
    title_font = load_font(22)

    base = Image.new("RGB", (width, height), (4, 2, 6))
    draw = ImageDraw.Draw(base)
    draw.text((width * 0.5 - 64, 20), "для тебя:", fill=(242, 236, 244), font=title_font)

    bloom = ease(t / 0.7) / 4.3
    zbuf = [[math.inf for _ in range(cols)] for _ in range(rows)]
    cells = {}

    for layer_idx, (k, _) in enumerate(LAYERS):
        for i in range(k):
            for u, v in grid_16x13():
                p, normal = petal(layer_idx, i, u, v, bloom)
                proj = project(p, yaw=t + 0.45, cols=cols, rows=rows)
                if proj is None:
                    continue
                fx, fy, depth = proj
                x = int(fx)
                y = int(fy)
                if not (0 <= x < cols and 0 <= y < rows):
                    continue
                if depth < zbuf[y][x]:
                    zbuf[y][x] = depth
                    ch = WORD[(x + y * 3) % len(WORD)]
                    val = shade_normal(normal)
                    cells[(x, y)] = (ch, val, depth)

    # Фаза распада после t > 10.6 (как в видео)
    dissolve = max(0.0, (t - 10.6) / (15.0 - 10.6))
    rng = random.Random(int(t * 100))

    items = sorted(cells.items(), key=lambda kv: kv[1][2], reverse=True)
    for (x, y), (ch, val, _) in items:
        if ch == " ":
            continue
        px = x * cell_w
        py = y * cell_h
        shade = val
        if dissolve > 0.0:
            if rng.random() < dissolve * 0.85:
                continue
            dt = dissolve * 1.7
            vx = 60.0 * dt
            px += vx * 0.35 + (x - cols * 0.5) * dissolve * 18.0
            py += math.sin(t * 3.0 + (x + y) * 0.2) * 18.0 * dt + dissolve * 24.0
            shade = max(0.15, val * (1.0 - dissolve * 0.75))
        draw.text((px, py), ch, fill=pink_shade(shade), font=font)

    glow = base.filter(ImageFilter.GaussianBlur(radius=5))
    glow_mix = glow.point(lambda p: int(p * 0.55))
    return ImageChops.lighter(glow_mix, base)


def build_bloom_gif() -> bytes:
    frames = []
    total_frames = 16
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
        duration=120,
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
