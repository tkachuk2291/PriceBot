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

import access
import demo as demo_lib
import catalog
import categories
import history
import llm
import smart
import sources

log = logging.getLogger("pricebot")
PAGE = Path(__file__).with_name("index.html")
PORT = int(os.getenv("PORT", "8080"))
PREFIX = os.getenv("URL_PREFIX", "/price")
CACHE_TTL = 600
INIT_TTL = 24 * 3600
CACHE: dict[str, tuple[float, dict]] = {}
WARMUP = ["молоко", "хліб", "сир", "масло", "яйця", "кава", "чай", "цукор", "борошно", "гречка", "рис",
          "макарони", "олія", "ковбаса", "сосиски", "курка", "свинина", "риба", "пиво", "вода", "сік", "горілка",
          "вино", "шоколад", "цукерки", "печиво", "морозиво", "чипси", "насіння", "горіхи", "картопля", "яблука",
          "банани", "йогурт", "кефір", "сметана", "майонез", "кетчуп", "мило", "шампунь", "порошок", "підгузки", "корм"]


FRESH = {"🍖 М'ясо", "🐟 Риба і морепродукти", "🥦 Овочі", "🍎 Фрукти і ягоди"}


def kind_rank(item: dict, query_cat: str) -> int:
    category = item.get("category") or ""
    if not query_cat:
        return 0
    if category == query_cat:
        return 0 if (item.get("weighted") and query_cat in FRESH) else 1
    if category == "🐾 Для тварин":
        return 4
    if category == "🥫 Соуси і консерви":
        return 2
    return 3


async def run_search(query: str, ai: bool = False) -> dict:
    key = " ".join(smart.words(query))
    cached = CACHE.get(key)
    if cached and time.time() - cached[0] < CACHE_TTL:
        return cached[1]
    started = time.time()
    understood, variants = smart.understand(query)
    offers, errors, wider = [], {}, {}
    extra = categories.expansions(understood)
    results = await asyncio.gather(*(sources.search(v) for v in variants), *(sources.search(e, 20, with_zakaz=False) for e in extra))
    for found, failed in results[:len(variants)]:
        offers += found
        errors.update({k: v for k, v in failed.items() if k not in errors})
    for phrase, (found, _) in zip(extra, results[len(variants):]):
        for item in found:
            wider[id(item)] = phrase
        offers += found
    smart.learn([item["title"] for item in offers])
    try:
        offers += await asyncio.to_thread(catalog.find, understood, ("velmart",))
    except Exception as error:
        errors["velmart"] = repr(error)[:120]
    query_cat = categories.query_category(understood)
    seen, kept = set(), []
    for item in offers:
        if not item["price"] or not (smart.relevant(understood, item["title"])
                                     or (id(item) in wider and smart.relevant(wider[id(item)], item["title"]))):
            continue
        mark = (item["chain"], item["title"].lower(), item["price"])
        if mark in seen:
            continue
        seen.add(mark)
        item["match"] = max(smart.match_level(understood, item["title"]),
                            25 if id(item) in wider and smart.match_level(wider[id(item)], item["title"]) >= 20 else 0)
        item["in_query_cat"] = int(bool(query_cat) and item.get("category") == query_cat)
        item["rank"] = kind_rank(item, query_cat)
        kept.append(item)
    for chain in {item["chain"] for item in kept}:
        errors.pop(chain, None)
    data = {"query": query, "understood": understood if understood != key else "", "count": len(kept), "items": kept,
            "query_category": query_cat,
            "errors": errors, "chains": sources.CHAINS, "seconds": round(time.time() - started, 1), "at": int(time.time())}
    if not data.get("ai_pending"):
        CACHE[key] = (time.time(), data)
    if len(CACHE) > 300:
        for old in sorted(CACHE, key=lambda k: CACHE[k][0])[:100]:
            CACHE.pop(old, None)
    unknown = smart.unknown_words(query)
    if (unknown or len(kept) < 5) and not ai:
        fixed = llm.cached(query)
        if fixed and smart.words(fixed) != smart.words(understood) and not ai:
            better = await run_search(fixed, ai=True)
            if better["count"] >= len(kept):
                better = dict(better, query=query, understood=fixed, by_ai=True)
                CACHE[key] = (time.time(), better)
                return better
        elif fixed is None:
            data["ai_pending"] = llm.start(query, smart.neighbors(query) + unknown)
    log.info("Search", extra={"query": query, "understood": understood, "offers": len(kept),
                              "seconds": data["seconds"], "failed": ",".join(errors) or "-"})
    return data


async def warmup() -> None:
    if smart.vocab_size() > 3000:
        return
    for word in WARMUP:
        try:
            offers, _ = await sources.search(word)
            smart.learn([item["title"] for item in offers])
        except Exception as error:
            log.warning("Warmup search failed", extra={"word": word, "error": str(error)[:120]})
        await asyncio.sleep(3)
    smart.save_vocab()
    log.info("Vocabulary ready", extra={"words": smart.vocab_size()})


def telegram_identity(init_data: str) -> dict | None:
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
        user = json.loads(fields.get("user", "{}"))
    except json.JSONDecodeError:
        return None
    return user if isinstance(user, dict) and isinstance(user.get("id"), int) else None


def telegram_user(init_data: str) -> int | None:
    user = telegram_identity(init_data)
    return user["id"] if user and access.allowed(user["id"]) else None


def access_status(user_id: int) -> str:
    if access.allowed(user_id):
        return "allowed"
    if access.in_demo(user_id):
        return "demo"
    waiting = access.pending().get(user_id)
    if waiting:
        return "denied" if access.denied(user_id) and access.changed_after(waiting.get("at", 0)) else "pending"
    return "denied" if access.denied(user_id) else "none"


@web.middleware
async def guard(request: web.Request, handler):
    if "/api/" not in request.path or os.getenv("OPEN_ACCESS") == "1":
        return await handler(request)
    user = telegram_identity(request.headers.get("X-Init-Data", ""))
    if user is None:
        return web.json_response({"error": "forbidden"}, status=403)
    request["tg_user"] = user
    if "/api/access" not in request.path and not access.can_use(user["id"]):
        return web.json_response({"error": "forbidden", "status": access_status(user["id"])}, status=403)
    return await handler(request)


def request_access(user: dict, chat_id: int) -> bool:
    fresh = access.wait_for(user["id"], chat_id)
    if fresh or access.should_ask(user["id"]):
        access.should_ask(user["id"])
        name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
        log.info("Access requested", extra={"event": "access_request", "user_id": user["id"],
                                            "user_name": name, "username": user.get("username") or ""})
    return fresh


async def access_state(request: web.Request) -> web.Response:
    user = request.get("tg_user")
    if not user:
        return web.json_response({"status": "allowed"})
    return web.json_response({"status": access_status(user["id"])})


async def access_request(request: web.Request) -> web.Response:
    user = request.get("tg_user")
    if not user:
        return web.json_response({"status": "allowed"})
    if not access.allowed(user["id"]):
        request_access(user, user["id"])
    return web.json_response({"status": access_status(user["id"])})


async def page(request: web.Request) -> web.Response:
    return web.Response(text=PAGE.read_text(encoding="utf-8"), content_type="text/html",
                        headers={"Cache-Control": "no-store"})


async def search(request: web.Request) -> web.Response:
    query = request.query.get("q", "").strip()[:80]
    if len(query) < 2:
        return web.json_response({"query": query, "count": 0, "items": [], "errors": {}, "chains": sources.CHAINS})
    user = request.get("tg_user") or {}
    if user and access.in_demo(user["id"]) and request.query.get("again") != "1":
        quota = access.DEMO.check(user["id"])
        name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
        if not quota.ok:
            if access.should_ask(user["id"]):
                log.info("Demo quota is over", extra={"event": "access_request", "demo": True, "user_id": user["id"],
                                                      "user_name": name, "username": user.get("username") or ""})
            return web.json_response({"error": "demo_limit", "message": demo_lib.exhausted_text(quota)}, status=429)
        log.info("Demo request", extra=demo_lib.log_fields(user["id"], name, user.get("username") or "", quota))
    data = await run_search(query)
    if request.query.get("again") != "1":
        try:
            await asyncio.to_thread(history.record, user, query, data)
        except Exception as error:
            log.warning("Search history not saved", extra={"error": repr(error)[:200]})
        log.info("User search", extra={"event": "stat", "stat": "search", "user_id": user.get("id"),
                                       "user_name": user.get("first_name", ""), "username": user.get("username", ""),
                                       "query": query, "understood": data.get("understood", ""),
                                       "result": "found" if data.get("count") else "empty"})
    return web.json_response(data, dumps=lambda d: json.dumps(d, ensure_ascii=False))


STOCK_CACHE: dict[tuple, tuple[float, dict]] = {}


async def stock(request: web.Request) -> web.Response:
    q = request.query
    chain, pid, title = q.get("chain", ""), q.get("id", "") or q.get("ean", ""), q.get("title", "")[:120]
    try:
        lat, lon = round(float(q["lat"]), 2), round(float(q["lon"]), 2)
    except (KeyError, ValueError):
        lat = lon = None
    key = (chain, pid, lat, lon)
    cached = STOCK_CACHE.get(key)
    if cached and time.time() - cached[0] < 600:
        data = cached[1]
    else:
        data = await sources.store_stock(chain, pid, title, lat, lon)
        if data.get("stores"):
            STOCK_CACHE[key] = (time.time(), data)
    return web.json_response(data, dumps=lambda d: json.dumps(d, ensure_ascii=False))


PLACES: dict = {"at": 0.0, "data": None}


async def place_list(request: web.Request) -> web.Response:
    if not PLACES["data"] or time.time() - PLACES["at"] > 86400:
        PLACES.update(at=time.time(), data=await sources.places())
    return web.json_response(PLACES["data"], dumps=lambda d: json.dumps(d, ensure_ascii=False))


async def ai_state(request: web.Request) -> web.Response:
    query = request.query.get("q", "").strip()[:80]
    fixed = llm.cached(query)
    status = "pending" if llm.pending(query) else ("done" if fixed is not None else "none")
    return web.json_response({"status": status, "fixed": fixed or ""}, dumps=lambda d: json.dumps(d, ensure_ascii=False))


async def suggest(request: web.Request) -> web.Response:
    text = request.query.get("q", "").strip()[:80]
    data = await asyncio.to_thread(smart.suggest, text) if len(text) >= 2 else {"fixed": "", "complete": []}
    return web.json_response(data, dumps=lambda d: json.dumps(d, ensure_ascii=False))


def build_app() -> web.Application:
    app = web.Application(middlewares=[guard])
    for prefix in ("", PREFIX):
        app.router.add_get(prefix + "/", page)
        app.router.add_get(prefix + "/api/search", search)
        app.router.add_get(prefix + "/api/suggest", suggest)
        app.router.add_get(prefix + "/api/stock", stock)
        app.router.add_get(prefix + "/api/places", place_list)
        app.router.add_get(prefix + "/api/ai", ai_state)
        app.router.add_get(prefix + "/api/access", access_state)
        app.router.add_post(prefix + "/api/access/request", access_request)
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
        user = message.from_user
        if access.allowed(user.id):
            await message.answer("Пошук товарів і акцій по всіх мережах — у міні-застосунку 👇", reply_markup=button)
            return
        fresh = request_access({"id": user.id, "first_name": user.first_name, "last_name": user.last_name,
                                "username": user.username}, message.chat.id)
        if fresh:
            await message.answer("⏳ Запит на доступ надіслано адміну. Чекаємо на підтвердження — я напишу, щойно буде рішення.")
        else:
            await message.answer("⏳ Ще чекаємо на підтвердження адміна. Я напишу, щойно він вирішить.")

    async def announce() -> None:
        while True:
            for user_id, chat_id, granted in access.decided():
                text = ("✅ Доступ надано! Відкривай пошук цін 👇" if granted
                        else "❌ На жаль, у доступі відмовлено.")
                try:
                    await bot.send_message(chat_id, text, reply_markup=button if granted else None)
                    access.forget(user_id)
                    log.info("Access decision sent", extra={"user_id": user_id, "granted": granted})
                except Exception as error:
                    log.warning("Access decision not sent", extra={"user_id": user_id, "error": str(error)[:200]})
                    if "blocked" in str(error).lower() or "not found" in str(error).lower():
                        access.forget(user_id)
            await asyncio.sleep(5)

    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Ціни", web_app=WebAppInfo(url=url)))
    notifier = asyncio.create_task(announce())
    try:
        await dispatcher.start_polling(bot)
    finally:
        notifier.cancel()


RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)), "level": record.levelname,
                "bot": "pricebot", "logger": record.name, "msg": record.getMessage()}
        data.update({k: v for k, v in vars(record).items() if k not in RESERVED})
        if "user_name" in data:
            data["name"] = data.pop("user_name")
        if record.exc_info:
            data["exc_type"] = record.exc_info[0].__name__
            data["exc_msg"] = str(record.exc_info[1])
            data["traceback"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


async def main() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    runner = web.AppRunner(build_app())
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    smart.load_vocab()
    llm.load_cache()
    background = [asyncio.create_task(warmup()), asyncio.create_task(catalog.loop())]
    url = os.getenv("WEBAPP_URL", "")
    log.info("Web app on port %s, public url %s", PORT, url or "-")
    if os.getenv("BOT_TOKEN") and url:
        await run_bot(url)
    else:
        log.warning("BOT_TOKEN or WEBAPP_URL not set: only the web app runs")
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
