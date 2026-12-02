import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

import sources

log = logging.getLogger("pricebot")
PAGE = Path(__file__).with_name("index.html")
PORT = int(os.getenv("PORT", "8080"))
PREFIX = os.getenv("URL_PREFIX", "/price")
CACHE_TTL = 600
INIT_TTL = 24 * 3600
CACHE: dict[str, tuple[float, dict]] = {}
RU_UA = str.maketrans({"ы": "и", "и": "і", "э": "е", "ё": "е", "ъ": "'"})
STOP = {"і", "й", "та", "з", "із", "для", "в", "у", "на", "и", "с"}


def fold(text: str) -> str:
    text = text.lower().replace("ʼ", "'").replace("’", "'")
    return re.sub(r"[^0-9a-zа-яіїєґ',.%]+", " ", text)


def stems(query: str) -> list[list[str]]:
    result = []
    for word in fold(query).split():
        if word in STOP:
            continue
        cut = word[:max(3, len(word) - 2)] if len(word) > 4 else word
        variants = {cut, cut.translate(RU_UA)}
        variants.add(cut.replace("и", "і").replace("ы", "и"))
        variants.add(cut.replace(",", "."))
        variants.add(cut.replace(".", ","))
        result.append(sorted(variants))
    return result


def relevant(query_stems: list[list[str]], title: str) -> bool:
    text = fold(title)
    return all(any(variant in text for variant in variants) for variants in query_stems)


async def run_search(query: str) -> dict:
    key = fold(query).strip()
    cached = CACHE.get(key)
    if cached and time.time() - cached[0] < CACHE_TTL:
        return cached[1]
    started = time.time()
    offers, errors = await sources.search(query)
    wanted = stems(query)
    seen, kept = set(), []
    for item in offers:
        if not item["price"] or not relevant(wanted, item["title"]):
            continue
        mark = (item["chain"], item["title"].lower(), item["price"])
        if mark in seen:
            continue
        seen.add(mark)
        kept.append(item)
    data = {"query": query, "count": len(kept), "items": kept, "errors": errors,
            "chains": sources.CHAINS, "seconds": round(time.time() - started, 1), "at": int(time.time())}
    CACHE[key] = (time.time(), data)
    if len(CACHE) > 300:
        for old in sorted(CACHE, key=lambda k: CACHE[k][0])[:100]:
            CACHE.pop(old, None)
    log.info("Search %r: %s offers in %ss, failed: %s", query, len(kept), data["seconds"], ",".join(errors) or "-")
    return data


def allowed_ids() -> set[int]:
    return {int(x) for x in os.getenv("ALLOWED_IDS", "").replace(" ", "").split(",") if x.isdigit()}


def telegram_user(init_data: str) -> int | None:
    token = os.getenv("BOT_TOKEN", "")
    if not token or not init_data:
        return None
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    received = fields.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), received):
        return None
    if time.time() - int(fields.get("auth_date", 0) or 0) > INIT_TTL:
        return None
    try:
        user = json.loads(fields.get("user", "{}")).get("id")
    except json.JSONDecodeError:
        return None
    ids = allowed_ids()
    return user if user and (not ids or user in ids) else None


@web.middleware
async def guard(request: web.Request, handler):
    if "/api/" in request.path and os.getenv("OPEN_ACCESS") != "1":
        if telegram_user(request.headers.get("X-Init-Data", "")) is None:
            return web.json_response({"error": "forbidden"}, status=403)
    return await handler(request)


async def page(request: web.Request) -> web.Response:
    return web.Response(text=PAGE.read_text(encoding="utf-8"), content_type="text/html",
                        headers={"Cache-Control": "no-store"})


async def search(request: web.Request) -> web.Response:
    query = request.query.get("q", "").strip()[:80]
    if len(query) < 2:
        return web.json_response({"query": query, "count": 0, "items": [], "errors": {}, "chains": sources.CHAINS})
    return web.json_response(await run_search(query), dumps=lambda d: json.dumps(d, ensure_ascii=False))


def build_app() -> web.Application:
    app = web.Application(middlewares=[guard])
    for prefix in ("", PREFIX):
        app.router.add_get(prefix + "/", page)
        app.router.add_get(prefix + "/api/search", search)
    return app


async def run_bot(url: str) -> None:
    from aiogram import Bot, Dispatcher, F
    from aiogram.filters import CommandStart
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Message, WebAppInfo

    bot = Bot(os.environ["BOT_TOKEN"])
    dispatcher = Dispatcher()
    button = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔎 Відкрити пошук цін", web_app=WebAppInfo(url=url))]])

    @dispatcher.message(CommandStart())
    @dispatcher.message(F.text)
    async def start(message: Message) -> None:
        await message.answer("Пошук товарів і акцій по всіх мережах — у міні-застосунку 👇", reply_markup=button)

    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Ціни", web_app=WebAppInfo(url=url)))
    await dispatcher.start_polling(bot)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    runner = web.AppRunner(build_app())
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    url = os.getenv("WEBAPP_URL", "")
    log.info("Web app on port %s, public url %s", PORT, url or "-")
    if os.getenv("BOT_TOKEN") and url:
        await run_bot(url)
    else:
        log.warning("BOT_TOKEN or WEBAPP_URL not set: only the web app runs")
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
