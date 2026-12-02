import asyncio
import html
import json
import logging
import os
import re
import sqlite3
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp

import categories
import smart
import sources

log = logging.getLogger("catalog")
DB = Path(os.getenv("CATALOG_DB", "/app/data/catalog.db"))
PAUSE = 0.4
ZAKAZ_PAUSE = 1.5
MAX_PAGES = 400
COLUMNS = ("chain", "url", "title", "price", "old_price", "discount", "card_price", "in_stock", "image", "size", "unit",
           "size_label", "unit_price", "until", "weighted")
state = {"running": False, "last": 0.0, "counts": {}, "errors": {}}
KYIV = ZoneInfo("Europe/Kyiv")
DAILY = ((6, 0),)
START_SLOT = (0, 20)
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "нд"]


def connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS offers (
            chain TEXT, url TEXT, title TEXT, price REAL, old_price REAL, discount INTEGER, card_price REAL,
            in_stock INTEGER, image TEXT, size REAL, unit TEXT, size_label TEXT, unit_price REAL, until TEXT,
            weighted INTEGER, seen REAL, first_seen REAL, PRIMARY KEY (chain, url));
        CREATE TABLE IF NOT EXISTS history (chain TEXT, url TEXT, price REAL, old_price REAL, at REAL);
        CREATE INDEX IF NOT EXISTS history_item ON history (chain, url, at);
        CREATE TABLE IF NOT EXISTS runs (chain TEXT PRIMARY KEY, at REAL, count INTEGER, error TEXT);
    """)
    return db


def save(chain: str, items: list[dict], error: str = "") -> int:
    now = time.time()
    db = connect()
    with db:
        seen = set()
        for item in items:
            if not item.get("url") or not item.get("price") or item["url"] in seen:
                continue
            seen.add(item["url"])
            old = db.execute("SELECT price, old_price, first_seen FROM offers WHERE chain = ? AND url = ?",
                             (chain, item["url"])).fetchone()
            values = [item.get(column) for column in COLUMNS]
            values[COLUMNS.index("chain")] = chain
            db.execute(f"INSERT OR REPLACE INTO offers ({', '.join(COLUMNS)}, seen, first_seen) "
                       f"VALUES ({', '.join('?' * len(COLUMNS))}, ?, ?)", (*values, now, old["first_seen"] if old else now))
            if not old or old["price"] != item["price"] or old["old_price"] != item.get("old_price"):
                db.execute("INSERT INTO history VALUES (?, ?, ?, ?, ?)",
                           (chain, item["url"], item["price"], item.get("old_price"), now))
        if items:
            db.execute("DELETE FROM offers WHERE chain = ? AND seen < ?", (chain, now - 60))
        db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)", (chain, now, len(seen), error[:300]))
    db.close()
    smart.learn([item["title"] for item in items])
    return len(seen)


RETRY_STATUS = {429, 500, 502, 503, 504}
ZAKAZ_LOCK = asyncio.Lock()


async def fetch(session: aiohttp.ClientSession, url: str, as_json: bool, **kwargs):
    for attempt in range(5):
        try:
            async with session.get(url, **kwargs) as response:
                if response.status in RETRY_STATUS and attempt < 4:
                    await asyncio.sleep(5 * 2 ** attempt)
                    continue
                response.raise_for_status()
                return await response.json(content_type=None) if as_json else await response.text()
        except (aiohttp.ClientConnectionError, asyncio.TimeoutError):
            if attempt == 4:
                raise
            await asyncio.sleep(5 * 2 ** attempt)


async def get_text(session: aiohttp.ClientSession, url: str, **kwargs) -> str:
    return await fetch(session, url, False, **kwargs)


async def get_json(session: aiohttp.ClientSession, url: str, **kwargs):
    return await fetch(session, url, True, **kwargs)


async def crawl_silpo(session: aiohttp.ClientSession) -> list[dict]:
    items, offset = [], 0
    while offset < 40000:
        data = await get_json(session, sources.SILPO, params={
            "limit": 100, "offset": offset, "mustHavePromotion": "true", "deliveryType": "DeliveryHome",
            "includeChildCategories": "true", "sortBy": "popularity", "sortDirection": "desc"})
        batch = data.get("items", [])
        for item in batch:
            weighted = (item.get("ratio") or "") == "кг"
            items.append(sources.offer(
                "silpo", item.get("title", ""), float(item.get("price") or item.get("displayPrice") or 0),
                item.get("oldPrice") or item.get("displayOldPrice"), (item.get("stock") or 0) > 0,
                f"https://silpo.ua/product/{item.get('slug', '')}",
                f"https://images.silpo.ua/products/300x300/{item['icon']}" if item.get("icon") else "",
                smart_size(item.get("displayRatio") or "", item.get("title", "")), per_kg=weighted))
        offset += len(batch)
        if not batch or offset >= int(data.get("total") or 0):
            break
        await asyncio.sleep(PAUSE)
    return [i for i in items if i["old_price"]]


def smart_size(label: str, title: str):
    from units import parse_size
    return parse_size(label) or parse_size(title)


async def crawl_zakaz(session: aiohttp.ClientSession, chain: str, store: str) -> list[dict]:
    async with ZAKAZ_LOCK:
        return await crawl_zakaz_store(session, chain, store)


async def crawl_zakaz_store(session: aiohttp.ClientSession, chain: str, store: str) -> list[dict]:
    base = f"https://stores-api.zakaz.ua/stores/{store}"
    categories = await get_json(session, base + "/categories/")
    items = []
    for category in categories:
        page = 1
        while page <= 60:
            try:
                data = await get_json(session, f"{base}/categories/{category['id']}/products/",
                                      params={"promotion": 1, "per_page": 30, "page": page})
            except aiohttp.ClientResponseError as error:
                log.warning("Category skipped", extra={"chain": chain, "category": category["id"], "error": str(error)[:120]})
                break
            batch = data.get("results", [])
            for item in batch:
                items.append(sources.zakaz_item(chain, item))
            if len(batch) < 30:
                break
            page += 1
            await asyncio.sleep(ZAKAZ_PAUSE)
        await asyncio.sleep(ZAKAZ_PAUSE)
    return [i for i in items if i["old_price"]]


async def crawl_fora(session: aiohttp.ClientSession) -> list[dict]:
    base = {"deliveryType": 2, "filialId": 3805, "merchantId": 2, "businessId": 4, "basketGuid": ""}

    async def call(method: str, data: dict) -> dict:
        body = json.dumps({"method": method, "data": {**base, **data}})
        async with session.post(sources.FORA, data=body, headers={"Content-Type": "application/json"}) as response:
            response.raise_for_status()
            return await response.json(content_type=None)

    promos = (await call("GetPromotionCollection", {"memberId": ""})).get("items", [])
    items = []
    for promo in promos:
        start = 1
        while start < 20000:
            data = await call("GetSimpleCatalogItems", {
                "From": start, "To": start + 99, "sortBy": "default", "RangeFilters": {}, "MultiFilters": {},
                "UniversalFilters": [], "CategoryFilter": [], "Promos": [promo["id"]]})
            batch = data.get("items", [])
            items += [sources.fora_item(item) for item in batch]
            if len(batch) < 100:
                break
            start += 100
            await asyncio.sleep(PAUSE)
    return [i for i in items if i["old_price"]]


async def crawl_pages(session: aiohttp.ClientSession, url, parse) -> list[dict]:
    items, seen_first = [], None
    for page in range(1, MAX_PAGES):
        text = await get_text(session, url(page))
        batch = parse(text)
        if not batch or (seen_first and batch[0]["url"] == seen_first):
            break
        seen_first = batch[0]["url"]
        items += batch
        await asyncio.sleep(PAUSE)
    return items


async def crawl_atb(session: aiohttp.ClientSession) -> list[dict]:
    overview = await get_text(session, f"{sources.ATB}/promo/all")
    sections = sorted(set(re.findall(r'href="/promo/([A-Za-z0-9_-]+)"', overview)) - {"all"})
    items, seen = [], set()
    for section in sections:
        try:
            found = await crawl_pages(session, lambda n, s=section: f"{sources.ATB}/promo/{s}?page={n}", sources.parse_atb)
        except aiohttp.ClientResponseError as error:
            log.warning("ATB section skipped", extra={"section": section, "error": str(error)[:120]})
            continue
        for item in found:
            if item["url"] not in seen:
                seen.add(item["url"])
                items.append(item)
    return items


VARUS_PRODUCT = re.compile(r'"url_key":"([^"]+)","url_path":"[^"]*","type_id":"simple"')


def parse_varus(text: str) -> list[dict]:
    result, seen = [], set()
    for match in VARUS_PRODUCT.finditer(text):
        key = match.group(1)
        if key in seen:
            continue
        seen.add(key)
        head = text[max(0, match.start() - 4000):match.start()]
        tail = text[match.end():match.end() + 2500]
        names = re.findall(r'"name":"((?:[^"\\]|\\.){3,200})"', head)
        regular = re.search(r'"regular_price":([0-9.]+)', tail)
        final = re.search(r'"final_price":([0-9.]+)', tail)
        until = re.search(r'"special_price_to_date":"([0-9-]+)"', tail)
        stock = re.search(r'"in_stock":(true|false)', tail)
        if not names or not regular or not final:
            continue
        title = json.loads(f'"{names[-1]}"')
        result.append(sources.offer(
            "varus", title, float(final.group(1)), float(regular.group(1)), stock.group(1) == "true" if stock else None,
            f"https://varus.ua/{key}", "", until=until.group(1) if until else "",
            per_kg="ваговий" in title.lower() or "вагова" in title.lower()))
    return result


VELMART_CARD = re.compile(r'<a class="product-card" href="([^"]+)">(.*?)</a>', re.S)


def parse_velmart(text: str) -> list[dict]:
    result = []
    for url, body in VELMART_CARD.findall(text):
        title = re.search(r"<h3>(.*?)</h3>", body, re.S)
        main = re.search(r'class="uah-main">(\d+)<', body)
        kop = re.search(r'class="uah-kop">(\d+)<', body)
        if not title or not main:
            continue
        name = html.unescape(re.sub(r"<[^>]+>", "", title.group(1)))
        period = re.search(r"по(?:&nbsp;|\s)*(\d{2}\.\d{2})", body)
        image = re.search(r'<noscript><img src="([^"]+)"', body)
        result.append(sources.offer(
            "velmart", name, float(f"{main.group(1)}.{kop.group(1) if kop else '00'}"), None, None, url,
            image.group(1) if image else "", until=period.group(1) if period else "",
            per_kg="вагов" in name.lower()))
    return result


def jobs(session: aiohttp.ClientSession) -> dict:
    tasks = {
        "silpo": lambda: crawl_silpo(session),
        "fora": lambda: crawl_fora(session),
        "atb": lambda: crawl_atb(session),
        "varus": lambda: crawl_pages(session, lambda n: f"https://varus.ua/rasprodazha?page={n}", parse_varus),
        "velmart": lambda: crawl_pages(session, lambda n: "https://velmart.ua/aktsijni-propozytsiyi/" +
                                       (f"page/{n}/" if n > 1 else ""), parse_velmart),
    }
    for chain, (_, store) in sources.ZAKAZ_STORES.items():
        tasks[chain] = lambda chain=chain, store=store: crawl_zakaz(session, chain, store)
    return tasks


CRAWLED = ("silpo", "fora", "atb", "varus", "velmart", *sources.ZAKAZ_STORES)


async def crawl_one(chain: str, job) -> None:
    started = time.time()
    try:
        items = await job
        count = save(chain, items)
        state["counts"][chain] = count
        state["errors"].pop(chain, None)
        log.info("Catalog crawled", extra={"chain": chain, "offers": count, "seconds": round(time.time() - started)})
    except Exception as error:
        state["errors"][chain] = repr(error)[:200]
        save(chain, [], repr(error))
        log.warning("Catalog crawl failed", extra={"chain": chain, "error": repr(error)[:200]})


async def crawl_all(chains: tuple[str, ...] | None = None) -> None:
    if state["running"]:
        return
    state["running"] = True
    try:
        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=timeout, headers=sources.UA) as session:
            await asyncio.gather(*(crawl_one(chain, make()) for chain, make in jobs(session).items()
                                   if not chains or chain in chains))
        smart.save_vocab()
        state["last"] = time.time()
    finally:
        state["running"] = False


def parse_until(text: str, today: date) -> date | None:
    text = (text or "").strip()
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text[:10], pattern).date()
        except ValueError:
            pass
    try:
        day = datetime.strptime(text[:5], "%d.%m").date().replace(year=today.year)
    except ValueError:
        return None
    return day.replace(year=today.year + 1) if day < today - timedelta(days=180) else day


def promo_days() -> dict[str, dict]:
    today = datetime.now(KYIV).date()
    db = connect()
    rows = db.execute("SELECT chain, until FROM offers WHERE until != ''").fetchall()
    db.close()
    starts: dict[str, Counter] = {}
    for row in rows:
        until = parse_until(row["until"], today)
        if until:
            starts.setdefault(row["chain"], Counter())[(until.weekday() + 1) % 7] += 1
    result = {}
    for chain, counter in starts.items():
        total = sum(counter.values())
        day, hits = counter.most_common(1)[0]
        result[chain] = {"weekday": day, "share": round(hits / total, 2), "sample": total,
                         "spread": {WEEKDAYS[d]: n for d, n in sorted(counter.items())}}
    return result


def last_runs(with_errors: bool = False) -> dict:
    db = connect()
    rows = db.execute("SELECT chain, at, error FROM runs").fetchall()
    db.close()
    if with_errors:
        return {row["chain"]: (row["at"], row["error"] or "") for row in rows}
    return {row["chain"]: row["at"] for row in rows}


RETRY_AFTER = 1800


def slots(chain: str, day: date, starts: dict) -> list[datetime]:
    times = [datetime(day.year, day.month, day.day, h, m, tzinfo=KYIV) for h, m in DAILY]
    start = starts.get(chain)
    if start and start["share"] >= 0.4 and start["weekday"] == day.weekday():
        times.append(datetime(day.year, day.month, day.day, *START_SLOT, tzinfo=KYIV))
    return times


def due_chains(now: datetime) -> tuple[str, ...]:
    starts, runs = promo_days(), last_runs(with_errors=True)
    due = []
    for chain in CRAWLED:
        last, error = runs.get(chain, (0.0, ""))
        if not last or (error and now.timestamp() - last > RETRY_AFTER):
            due.append(chain)
            continue
        if any(slot <= now and slot.timestamp() > last for slot in slots(chain, now.date(), starts)):
            due.append(chain)
    return tuple(due)


async def loop() -> None:
    while True:
        try:
            due = due_chains(datetime.now(KYIV))
            if due:
                log.info("Catalog sync started", extra={"chains": ",".join(due)})
                await crawl_all(due)
        except Exception as error:
            log.warning("Catalog scheduler error", extra={"error": repr(error)[:200]})
        await asyncio.sleep(300)


def schedule() -> list[dict]:
    starts, runs = promo_days(), last_runs()
    result = []
    for chain in CRAWLED:
        start = starts.get(chain)
        extra = start and start["share"] >= 0.4
        result.append({
            "chain": chain, "name": sources.CHAINS.get(chain, chain),
            "start_day": WEEKDAYS[start["weekday"]] if start else "",
            "confidence": start["share"] if start else 0, "spread": start["spread"] if start else {},
            "plan": "щодня 06:00" + (f" + {WEEKDAYS[start['weekday']]} 00:20" if extra else ""),
            "last": runs.get(chain, 0.0),
        })
    return result


def find(query: str, chains: tuple[str, ...] | None = None, limit: int = 300) -> list[dict]:
    asked = smart.query_words(query)
    if not asked:
        return []
    db = connect()
    clause = " AND ".join("lower(title) LIKE ?" for _ in asked[:1])
    args = [f"%{smart.stem(asked[0])}%"]
    if chains:
        clause += f" AND chain IN ({', '.join('?' * len(chains))})"
        args += list(chains)
    rows = db.execute(f"SELECT * FROM offers WHERE {clause} LIMIT 3000", args).fetchall()
    db.close()
    result = []
    for row in rows:
        item = {column: row[column] for column in COLUMNS}
        item["in_stock"] = None if row["in_stock"] is None else bool(row["in_stock"])
        item["weighted"] = bool(row["weighted"])
        item["chain_name"] = sources.CHAINS.get(row["chain"], row["chain"])
        item["category"], item["sub"] = categories.classify(item["title"])
        item["part"] = categories.part(item["title"], item["category"])
        if smart.relevant(query, item["title"]):
            result.append(item)
        if len(result) >= limit:
            break
    return result


def summary() -> dict:
    db = connect()
    runs = {row["chain"]: {"at": row["at"], "count": row["count"], "error": row["error"]}
            for row in db.execute("SELECT * FROM runs")}
    total = db.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
    db.close()
    return {"total": total, "runs": runs, "running": state["running"]}
