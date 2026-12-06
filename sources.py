import asyncio
import html
import json
import logging
import math
import re
import time
from urllib.parse import quote

import aiohttp

import categories
import units

log = logging.getLogger(__name__)

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "uk"}
TIMEOUT = aiohttp.ClientTimeout(total=15)

SILPO = "https://sf-ecom-api.silpo.ua/v1/uk/branches/00000000-0000-0000-0000-000000000000/products"
FORA = "https://api.catalog.ecom.fora.ua/api/2.0/exec/EcomCatalogGlobal"
VARUS = "https://varus.ua/api/catalog/vue_storefront_catalog_2/product_v2/_search"
ATB = "https://www.atbmarket.com"
ZAKAZ_STORES = {
    "novus": ("Novus", "482010105"),
    "metro": ("Metro", "48215610"),
    "auchan": ("Ашан", "48246401"),
    "megamarket": ("Мегамаркет", "48267601"),
    "ultramarket": ("Ultramarket", "48277601"),
    "cosmos": ("Cosmos", "48225531"),
    "ekomarket": ("Екомаркет", "482800030"),
    "zaraz": ("За Раз", "482778001"),
    "epicentr": ("Епіцентр", "482374007"),
}
AVRORA = "https://avrora.ua"
CHAINS = {"rozetka": "Rozetka", "maudau": "MAUDAU", "epicentrk": "Епіцентр (маркет)", "silpo": "Сільпо", "atb": "АТБ", "fora": "Фора", "varus": "Varus", "avrora": "Аврора", "velmart": "Велмарт",
          **{key: name for key, (name, _) in ZAKAZ_STORES.items()}}


def offer(chain: str, title: str, price: float, old_price: float | None, in_stock: bool | None, url: str,
          image: str = "", size: tuple[float, str] | None = None, until: str = "", per_kg: bool = False,
          card_price: float | None = None, store_category: str = "") -> dict:
    title = re.sub(r"\s+", " ", html.unescape(title or "")).strip()
    old = old_price if old_price and old_price > price else None
    if not per_kg and not size and re.search(r"(?<![a-zа-яіїєґ])ваг(ов|ою)", title.lower()) \
            and not units.parse_size(title):
        per_kg = True
    if per_kg:
        size = (1.0, "кг")
    size = size or units.parse_size(title)
    per_unit = units.unit_price(price, size)
    category, sub = categories.classify(title, store_category)
    return {
        "category": category, "sub": sub, "part": categories.part(title, category),
        "chain": chain, "chain_name": CHAINS.get(chain, chain), "title": title, "price": round(price, 2),
        "old_price": round(old, 2) if old else None,
        "discount": round((1 - price / old) * 100) if old else 0,
        "card_price": card_price, "in_stock": in_stock, "url": url, "image": image,
        "size": size[0] if size else None, "unit": size[1] if size else None,
        "size_label": ("за 1 кг" if per_kg else units.size_label(*size)) if size else "",
        "unit_price": per_unit[0] if per_unit else None, "until": until or "", "weighted": per_kg,
    }


async def silpo(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    params = {"limit": max(limit, 100), "offset": 0, "search": query, "deliveryType": "DeliveryHome", "includeChildCategories": "true"}
    async with session.get(SILPO, params=params) as response:
        data = await response.json(content_type=None)
    result = []
    for item in data.get("items", []):
        ratio = (item.get("displayRatio") or "").strip()
        weighted = (item.get("ratio") or "") == "кг"
        result.append(offer(
            "silpo", item.get("title", ""), float(item.get("price") or item.get("displayPrice") or 0),
            item.get("oldPrice") or item.get("displayOldPrice"), (item.get("stock") or 0) > 0,
            f"https://silpo.ua/product/{item.get('slug', '')}",
            f"https://images.silpo.ua/products/300x300/{item['icon']}" if item.get("icon") else "",
            units.parse_size(ratio) or units.parse_size(item.get("title", "")), per_kg=weighted,
        ))
        if item.get("slug"):
            result[-1]["pid"] = item["slug"]
    return result


def zakaz_item(chain: str, item: dict) -> dict:
    price = (item.get("price") or 0) / 100
    discount = item.get("discount") or {}
    old = (discount.get("old_price") or 0) / 100 if discount.get("status") else None
    weighted = item.get("unit") == "kg"
    size = None
    if not weighted:
        if item.get("volume"):
            size = (float(item["volume"]) / 1000, "л")
        elif item.get("weight"):
            size = (float(item["weight"]) / 1000, "кг")
        size = units.parse_size(item.get("title", "")) or size
    found = offer(chain, item.get("title", ""), price, old, bool(item.get("in_stock")), item.get("web_url", ""),
                  (item.get("img") or {}).get("s200x200", ""), size, discount.get("due_date") or "", per_kg=weighted,
                  store_category=str(item.get("category_id") or "").rsplit("-", 1)[0].replace("-", " "))
    if item.get("ean"):
        found["ean"] = item["ean"]
    return found


ZAKAZ_LIMIT = asyncio.Semaphore(3)
zakaz_pause = {"until": 0.0}


class ZakazBusy(Exception):
    pass


async def zakaz(session: aiohttp.ClientSession, chain: str, store: str, query: str, limit: int) -> list[dict]:
    if time.time() < zakaz_pause["until"]:
        raise ZakazBusy(f"zakaz.ua обмежив запити ще на {int(zakaz_pause['until'] - time.time())} с")
    url = f"https://stores-api.zakaz.ua/stores/{store}/products/search/"
    async with ZAKAZ_LIMIT:
        async with session.get(url, params={"q": query, "per_page": limit}) as response:
            if response.status == 429:
                wait = int(response.headers.get("Retry-After", "120") or 120)
                zakaz_pause["until"] = time.time() + min(max(wait, 30), 600)
                raise ZakazBusy(f"zakaz.ua обмежив запити на {wait} с")
            data = await response.json(content_type=None)
    return [zakaz_item(chain, item) for item in data.get("results", [])]


ZAKAZ_ALL_STORES: dict = {"at": 0.0, "stores": {}}


async def zakaz_stores(session: aiohttp.ClientSession) -> dict[str, list[dict]]:
    if time.time() - ZAKAZ_ALL_STORES["at"] < 86400 and ZAKAZ_ALL_STORES["stores"]:
        return ZAKAZ_ALL_STORES["stores"]
    async with session.get("https://stores-api.zakaz.ua/stores/", headers={"Accept-Language": "uk"}) as response:
        data = await response.json(content_type=None)
    stores: dict[str, list[dict]] = {}
    for store in data if isinstance(data, list) else []:
        if not store.get("is_active", True):
            continue
        address = store.get("address") or {}
        street = " ".join(x for x in (address.get("street"), address.get("building")) if x)
        coords = address.get("coords") or {}
        stores.setdefault(store.get("retail_chain", ""), []).append({
            "id": str(store.get("id")), "name": store.get("name", ""), "city": address.get("city") or store.get("city", ""),
            "address": street, "hours": "–".join(filter(None, ((store.get("opening_hours") or {}).get(k) for k in ("from", "to")))),
            "lat": coords.get("lat"), "lon": coords.get("lng")})
    ZAKAZ_ALL_STORES.update(at=time.time(), stores=stores)
    return stores


async def zakaz_store_stock(session: aiohttp.ClientSession, store: dict, ean: str) -> dict:
    row = {**store, "in_stock": None, "price": None, "old_price": None}
    async with ZAKAZ_LIMIT:
        async with session.get(f"https://stores-api.zakaz.ua/stores/{store['id']}/products/{ean}/") as response:
            if response.status == 404:
                row["in_stock"] = False
                return row
            if response.status == 429:
                raise ZakazBusy("zakaz.ua обмежив запити")
            data = await response.json(content_type=None)
    product = data.get("product", data) if isinstance(data, dict) else {}
    if product.get("price") is not None:
        row["price"] = product["price"] / 100
        discount = product.get("discount") or {}
        if discount.get("status") and (discount.get("old_price") or 0) > product["price"]:
            row["old_price"] = discount["old_price"] / 100
    row["in_stock"] = bool(product.get("in_stock"))
    return row


KYIV = (50.4501, 30.5234)
NEAREST = 15
BRANCHES: dict = {}
STOCK_LIMIT = asyncio.Semaphore(6)


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


async def cached_list(key: str, loader) -> list[dict]:
    at, items = BRANCHES.get(key, (0.0, []))
    if time.time() - at < 86400 and items:
        return items
    items = await loader()
    BRANCHES[key] = (time.time(), items)
    return items


async def silpo_branches(session: aiohttp.ClientSession) -> list[dict]:
    async def load() -> list[dict]:
        async with session.get("https://sf-ecom-api.silpo.ua/v1/uk/branches", params={"limit": 1000}) as response:
            data = await response.json(content_type=None)
        return [{"id": b["branchId"], "name": "Сільпо", "city": b.get("cityFull") or "", "address": b.get("addressFull") or "",
                 "hours": "", "lat": float(b["latitude"]), "lon": float(b["longitude"])}
                for b in data.get("items", []) if b.get("latitude") and b.get("longitude")]
    return await cached_list("silpo", load)


async def fora_branches(session: aiohttp.ClientSession) -> list[dict]:
    async def load() -> list[dict]:
        body = {"query": "{ stores { filialId title city { title } location { lat lng } } }"}
        async with session.post("https://api.fora.ua/graphql", json=body) as response:
            data = await response.json(content_type=None)
        return [{"id": str(s["filialId"]), "name": "Фора", "city": (s.get("city") or {}).get("title") or "",
                 "address": s.get("title") or "", "hours": "", "lat": s["location"]["lat"], "lon": s["location"]["lng"]}
                for s in (data.get("data") or {}).get("stores") or [] if s.get("filialId") and (s.get("location") or {}).get("lat")]
    return await cached_list("fora", load)


async def silpo_store_stock(session: aiohttp.ClientSession, store: dict, pid: str, title: str) -> dict:
    row = {**store, "in_stock": None, "price": None, "old_price": None}
    async with STOCK_LIMIT:
        async with session.get(f"https://sf-ecom-api.silpo.ua/v1/uk/branches/{store['id']}/products/{pid}") as response:
            if response.status == 404:
                row["in_stock"] = False
                return row
            data = await response.json(content_type=None)
    if data.get("price") is not None:
        row["price"] = float(data["price"])
        old = data.get("oldPrice")
        row["old_price"] = float(old) if old and float(old) > row["price"] else None
    row["in_stock"] = (data.get("stock") or 0) > 0
    return row


async def fora_store_stock(session: aiohttp.ClientSession, store: dict, pid: str, title: str) -> dict:
    row = {**store, "in_stock": None, "price": None, "old_price": None}
    body = {"method": "GetSimpleCatalogItems", "data": {
        "merchantId": 2, "deliveryType": 2, "filialId": int(store["id"]), "From": 1, "To": 30, "slug": "all", "businessId": 1,
        "customFilter": title, "RangeFilters": {}, "MultiFilters": {}, "UniversalFilters": [], "CategoryFilter": [], "Promos": []}}
    async with STOCK_LIMIT:
        async with session.post(FORA, data=json.dumps(body), headers={"Content-Type": "application/json"}) as response:
            data = await response.json(content_type=None)
    item = next((i for i in data.get("items") or [] if str(i.get("id")) == pid), None)
    if item is None:
        row["in_stock"] = False
        return row
    found = fora_offer(item)
    row.update(price=found["price"], old_price=found.get("old_price"), in_stock=(item.get("quantity") or 0) > 0)
    return row


DISTRICTS = {
    "Київ": [("Голосіївський", 50.39, 30.50), ("Дарницький", 50.41, 30.64), ("Деснянський", 50.51, 30.61),
             ("Дніпровський", 50.46, 30.61), ("Оболонський", 50.51, 30.50), ("Печерський", 50.43, 30.54),
             ("Подільський", 50.47, 30.47), ("Святошинський", 50.46, 30.37), ("Солом'янський", 50.43, 30.44),
             ("Шевченківський", 50.45, 30.49)],
    "Львів": [("Галицький", 49.84, 24.03), ("Залізничний", 49.84, 23.98), ("Личаківський", 49.83, 24.07),
              ("Сихівський", 49.80, 24.06), ("Франківський", 49.82, 24.00), ("Шевченківський", 49.87, 24.02)],
    "Харків": [("Шевченківський", 50.02, 36.22), ("Київський", 50.01, 36.27), ("Салтівський", 50.03, 36.30),
               ("Немишлянський", 49.99, 36.31), ("Холодногірський", 49.99, 36.19), ("Новобаварський", 49.96, 36.18),
               ("Основ'янський", 49.96, 36.24), ("Слобідський", 49.97, 36.27), ("Індустріальний", 49.95, 36.34)],
    "Одеса": [("Приморський", 46.46, 30.73), ("Київський", 46.40, 30.72), ("Малиновський", 46.44, 30.68),
              ("Пересипський", 46.52, 30.72)],
    "Дніпро": [("Центральний", 48.46, 35.04), ("Шевченківський", 48.47, 35.00), ("Соборний", 48.43, 35.03),
               ("Індустріальний", 48.50, 35.10), ("Самарський", 48.47, 35.15), ("Амур-Нижньодніпровський", 48.51, 35.07),
               ("Чечелівський", 48.45, 34.97), ("Новокодацький", 48.47, 34.90)],
}


async def places() -> dict:
    async with aiohttp.ClientSession(timeout=TIMEOUT, headers=UA) as session:
        lists = await asyncio.gather(silpo_branches(session), fora_branches(session), zakaz_stores(session), return_exceptions=True)
    stores = []
    for found in lists:
        if isinstance(found, dict):
            stores += [s for chain in found.values() for s in chain]
        elif isinstance(found, list):
            stores += found
    points: dict[str, list[tuple[float, float]]] = {}
    for store in stores:
        city = re.sub(r"\s+", " ", (store.get("city") or "").strip())
        if city and store.get("lat") and store.get("lon"):
            points.setdefault(city, []).append((float(store["lat"]), float(store["lon"])))
    for city in list(points):
        main = next((c for c in points if c != city and city.startswith(c + " ")), None)
        if main:
            points[main] += points.pop(city)
    cities = [{"name": city, "lat": round(sum(p[0] for p in pts) / len(pts), 4), "lon": round(sum(p[1] for p in pts) / len(pts), 4),
               "stores": len(pts)} for city, pts in points.items()]
    cities.sort(key=lambda c: (-c["stores"], c["name"]))
    return {"cities": cities, "districts": {city: [{"name": n, "lat": la, "lon": lo} for n, la, lo in rows]
                                            for city, rows in DISTRICTS.items()}}


async def store_stock(chain: str, pid: str, title: str = "", lat: float | None = None, lon: float | None = None) -> dict:
    if not re.fullmatch(r"[0-9A-Za-z-]{2,120}", pid or ""):
        return {"chain": chain, "stores": [], "error": "немає коду товару"}
    here = (lat, lon) if lat is not None and lon is not None else KYIV
    async with aiohttp.ClientSession(timeout=TIMEOUT, headers=UA) as session:
        if chain in ZAKAZ_STORES:
            stores, check = (await zakaz_stores(session)).get(chain, []), lambda s: zakaz_store_stock(session, s, pid)
        elif chain == "silpo":
            stores, check = await silpo_branches(session), lambda s: silpo_store_stock(session, s, pid, title)
        elif chain == "fora":
            stores, check = await fora_branches(session), lambda s: fora_store_stock(session, s, pid, title)
        else:
            return {"chain": chain, "stores": [], "error": "для цієї мережі наявність по магазинах поки недоступна"}
        stores = [{**store, "km": round(distance_km(here, (store["lat"], store["lon"])), 1)
                   if store.get("lat") and store.get("lon") else None} for store in stores]
        stores = sorted(stores, key=lambda s: s["km"] if s["km"] is not None else 1e9)[:NEAREST]
        results = await asyncio.gather(*(check(store) for store in stores), return_exceptions=True)
    rows = []
    for store, result in zip(stores, results):
        if isinstance(result, Exception):
            log.warning("Store stock failed", extra={"chain": chain, "store": store["id"], "error": repr(result)[:200]})
            rows.append({**store, "in_stock": None, "price": None, "old_price": None})
        else:
            rows.append(result)
    for row in rows:
        row.pop("lat", None), row.pop("lon", None)
    city = rows[0]["city"] if rows else ""
    return {"chain": chain, "stores": rows, "city": city, "geo": lat is not None}


async def fora(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    body = {"method": "GetSimpleCatalogItems", "data": {
        "merchantId": 2, "deliveryType": 2, "filialId": 3805, "From": 1, "To": limit, "slug": "all", "businessId": 1,
        "customFilter": query, "RangeFilters": {}, "MultiFilters": {}, "UniversalFilters": [], "CategoryFilter": [], "Promos": []}}
    async with session.post(FORA, data=json.dumps(body), headers={"Content-Type": "application/json"}) as response:
        data = await response.json(content_type=None)
    return [fora_item(item) for item in data.get("items", [])]


def fora_item(item: dict) -> dict:
    found = fora_offer(item)
    if item.get("id"):
        found["pid"] = str(item["id"])
    return found


def fora_offer(item: dict) -> dict:
    pack = (item.get("unit") or "").strip()
    weighted = bool(item.get("isWeightedProduct")) or pack.lower() in ("кг", "1кг", "1 кг")
    image = item.get("mainImage") or ""
    price, old = float(item.get("price") or 0), item.get("oldPrice")
    portion = units.parse_size(pack) if weighted else None
    if portion and portion[1] == "кг" and 0 < portion[0] < 1:
        price = round(price / portion[0], 2)
        old = round(float(old) / portion[0], 2) if old else old
    return offer(
        "fora", item.get("name", ""), price, old,
        (item.get("quantity") or 0) > 0, f"https://fora.ua/product/{item.get('slug', '')}",
        image if image.startswith("http") else (f"https://content.fora.ua/sku/ecommerce/{image}" if image else ""),
        units.parse_size(item.get("name", "")) or units.parse_size(pack), item.get("priceStopAfter") or "",
        per_kg=weighted,
    )


async def varus(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    words = [w for w in re.split(r"\s+", query.strip()) if w]
    request = {"_availableFilters": [], "_appliedSort": [], "_searchText": "",
               "_appliedFilters": [{"attribute": "name", "value": {"like": word}, "scope": "default"} for word in words[:3]]}
    params = {
        "_source_include": "name,url_key,image,volume,weight,productquantityunit,sqpp_data_region_default",
        "from": 0, "size": limit, "request": json.dumps(request, ensure_ascii=False),
        "request_format": "search-query", "response_format": "compact", "shop_id": 3,
    }
    async with session.get(VARUS, params=params) as response:
        data = await response.json(content_type=None)
    result = []
    for item in data.get("hits", []):
        shop = item.get("sqpp_data_region_default") or {}
        regular = float(shop.get("price") or 0)
        special = float(shop.get("special_price") or 0)
        if not regular:
            continue
        price = special if 0 < special < regular else regular
        size = None
        volume = float(item.get("volume") or 0)
        weight = float(item.get("weight") or 0)
        if volume:
            size = (volume / 1000, "л")
        elif weight:
            size = (weight / 1000, "кг")
        weighted = (item.get("productquantityunit") or "").lower() in ("кг", "kg")
        image = item.get("image") or ""
        result.append(offer(
            "varus", item.get("name", ""), price, regular if price < regular else None, bool(shop.get("in_stock")),
            f"https://varus.ua/{item.get('url_key', '')}",
            f"https://varus.ua/img/product/200/200{image}" if image.startswith("/") else "",
            units.parse_size(item.get("name", "")) or size, shop.get("special_price_to_date") or "", per_kg=weighted,
        ))
    return result


ATB_ITEM = re.compile(r'<article[^>]*catalog-item.*?</article>', re.S)


async def atb(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    async with session.get(f"{ATB}/sch", params={"query": query}) as response:
        text = await response.text()
    return parse_atb(text)[:limit]


def parse_atb(text: str) -> list[dict]:
    result = []
    for block in ATB_ITEM.findall(text):
        title = re.search(r'catalog-item__title[^>]*>\s*<a href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        price = re.search(r'<data value="([0-9.]+)" class="product-price__top"', block)
        if not title or not price:
            continue
        old = re.search(r'<data value="([0-9.]+)" class="product-price__bottom"', block)
        card = re.search(r'<data value="([0-9.]+)" class="atbcard-sale__price-top"', block)
        until = re.search(r"до\s*(\d{2}\.\d{2})", block)
        image = re.search(r'<img src="([^"]+)"', block)
        weighted = "/кг" in re.sub(r"<[^>]+>", "", block)
        result.append(offer(
            "atb", re.sub(r"<[^>]+>", "", title.group(2)), float(price.group(1)), float(old.group(1)) if old else None,
            "немає в наявності" not in block.lower(), ATB + title.group(1), image.group(1) if image else "",
            until=until.group(1) if until else "", per_kg=weighted, card_price=float(card.group(1)) if card else None,
        ))
    return result


MAUDAU = "https://maudau.com.ua"
NEXT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
MAUDAU_PRODUCT = re.compile(r'"product":\{"slug":"([^"]+)","id":(\d+),"title":"((?:[^"\\]|\\.)*)"')
MAUDAU_OFFER = re.compile(r'"offer":\{"price":(\d+),"old_price":(\d+|null),"stock":([0-9.]+|null),"available":(true|false)')


def next_payload(html_text: str) -> str:
    parts = []
    for chunk in NEXT_CHUNK.findall(html_text):
        try:
            parts.append(json.loads(f'"{chunk}"'))
        except ValueError:
            continue
    return "".join(parts)


def parse_maudau(html_text: str) -> list[dict]:
    text = next_payload(html_text)
    result, seen = [], set()
    for match in MAUDAU_PRODUCT.finditer(text):
        slug, pid = match.group(1), match.group(2)
        if pid in seen:
            continue
        seen.add(pid)
        tail = text[match.end():match.end() + 3000]
        offer_match = MAUDAU_OFFER.search(tail)
        if not offer_match:
            continue
        image = re.search(r'"md":"([^"]+)"', tail)
        status = re.search(r'"availability_status":"([a-z_]+)"', tail)
        old = int(offer_match.group(2)) / 100 if offer_match.group(2) != "null" else None
        result.append(offer(
            "maudau", json.loads(f'"{match.group(3)}"'), int(offer_match.group(1)) / 100, old,
            (status.group(1) == "available") if status else offer_match.group(4) == "true",
            f"{MAUDAU}/product/{slug}", image.group(1) if image else ""))
    return result


async def maudau(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    async with session.get(f"{MAUDAU}/search", params={"text": query}) as response:
        text = await response.text()
    return parse_maudau(text)[:limit]


EPICENTRK = "https://epicentrk.ua"
LD_JSON = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S)


def parse_epicentrk(html_text: str) -> list[dict]:
    result = []
    for block in LD_JSON.findall(html_text):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "ItemList":
            continue
        for element in data.get("itemListElement", []):
            item = element.get("item") or {}
            offers = item.get("offers") or {}
            price = offers.get("price")
            if not item.get("name") or not price:
                continue
            images = item.get("image") or []
            result.append(offer(
                "epicentrk", html.unescape(item["name"]), float(price), None,
                None if offers.get("availability") is None else "InStock" in str(offers.get("availability")),
                item.get("url", ""), images[0] if isinstance(images, list) and images else str(images or "")))
    return result


async def epicentrk(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    async with session.get(f"{EPICENTRK}/ua/search/", params={"q": query}) as response:
        text = await response.text()
    return parse_epicentrk(text)[:limit]


ROZETKA_SEARCH = "https://search.rozetka.com.ua/ua/search/api/v6/"
ROZETKA_DETAILS = "https://common-api.rozetka.com.ua/v1/api/product/details"


async def rozetka(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    params = {"front-type": "xl", "country": "UA", "lang": "ua", "text": query}
    async with session.get(ROZETKA_SEARCH, params=params) as response:
        data = await response.json(content_type=None)
    ids = [str(g["id"]) for g in (data.get("data") or {}).get("goods", [])][:limit]
    if not ids:
        return []
    async with session.get(ROZETKA_DETAILS, params={"country": "UA", "lang": "ua", "ids": ",".join(ids)}) as response:
        details = (await response.json(content_type=None)).get("data", [])
    result = []
    for item in details:
        if not item.get("price") or item.get("status") not in (None, "active"):
            continue
        category = item.get("category") or {}
        result.append(offer(
            "rozetka", item.get("title", ""), float(item["price"]), float(item.get("old_price") or 0) or None,
            item.get("sell_status") == "available", item.get("href", ""), (item.get("images") or {}).get("main", ""),
            store_category=category.get("title", "") if isinstance(category, dict) else "",
        ))
    return result


AVRORA_TITLE = re.compile(r'<a href="(https://avrora\.ua/[^"]+)" class="product-title" title="([^"]*)"')


def parse_avrora(text: str) -> list[dict]:
    result = []
    for match in AVRORA_TITLE.finditer(text):
        tail = text[match.end():match.end() + 6000]
        before = text[max(0, match.start() - 4000):match.start()]
        number = re.search(r'id="sec_discounted_price_(\d+)" class="ty-price-num">([0-9 .,]+)<', tail)
        if not number:
            continue
        old = re.search(rf'id="sec_list_price_{number.group(1)}"[^>]*>([0-9 .,]+)<', tail)
        image = re.findall(rf'id="det_img_{number.group(1)}"[^>]*data-src="([^"]+)"', before) or \
            re.findall(r'data-src="(https://images\.avrora\.ua/[^"]+)"', before[-1500:])
        price = float(number.group(2).replace(" ", "").replace(",", "."))
        result.append(offer(
            "avrora", html.unescape(match.group(2)), price,
            float(old.group(1).replace(" ", "").replace(",", ".")) if old else None,
            None, match.group(1), image[-1] if image else "",
        ))
    return result


async def avrora(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    params = {"subcats": "Y", "pcode_from_q": "Y", "pshort": "Y", "pfull": "Y", "pname": "Y", "pkeywords": "Y",
              "search_performed": "Y", "q": query, "dispatch": "products.search", "items_per_page": limit}
    async with session.get(AVRORA + "/", params=params) as response:
        text = await response.text()
    return parse_avrora(text)[:limit]


async def search(query: str, limit: int = 40, with_zakaz: bool = True) -> tuple[list[dict], dict[str, str]]:
    async with aiohttp.ClientSession(timeout=TIMEOUT, headers=UA) as session:
        jobs = {"silpo": silpo(session, query, limit), "fora": fora(session, query, limit),
                "varus": varus(session, query, limit), "atb": atb(session, query, limit),
                "avrora": avrora(session, query, limit), "rozetka": rozetka(session, query, limit),
                "maudau": maudau(session, query, limit), "epicentrk": epicentrk(session, query, limit)}
        if with_zakaz:
            jobs.update({chain: zakaz(session, chain, store, query, limit) for chain, (_, store) in ZAKAZ_STORES.items()})
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    offers, errors = [], {}
    for chain, result in zip(jobs, results):
        if isinstance(result, ZakazBusy):
            errors[chain] = str(result)
        elif isinstance(result, Exception):
            log.warning("Source failed", extra={"chain": chain, "error": repr(result)[:200]})
            errors[chain] = repr(result)[:120]
        else:
            offers += result
    return offers, errors
