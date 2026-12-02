import asyncio
import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path

log = logging.getLogger("llm")
BRIDGE = Path(os.getenv("CLAUDE_BRIDGE", "/bridge"))
MODEL = os.getenv("LLM_MODEL", "sonnet")
WAIT = 90
CACHE_FILE = Path(os.getenv("LLM_CACHE_FILE", "/app/data/llm_cache.json"))
SYSTEM = (
    "You fix shopper search queries for Ukrainian grocery and household chains (Сільпо, АТБ, Novus, Фора, Varus...). "
    "The query may have typos, be in Russian or surzhyk, use slang or a brand written in Cyrillic. "
    "Return only the corrected query on one line, the way the product is named on the shelf: product words in "
    "Ukrainian, brand names in their original Latin spelling as on the package. Keep numbers, volumes and fat "
    "percentages. Do not add words the shopper did not mean, do not explain. If the query is already fine, return it "
    "unchanged. Words that really occur in product titles are given as hints; prefer them when they fit.\n"
    "Examples: коферр -> кава; семки султн -> насіння Sultan; фуз ти персик -> Fuze Tea персик; "
    "нести лимон -> Nestea лимон; малако 2,5 -> молоко 2,5%; водка хортица -> горілка Хортиця; "
    "памперсы 4 -> підгузки Pampers 4"
)
_lock = threading.Lock()
_cache: dict[str, str] = {}
_running: dict[str, asyncio.Task] = {}


def enabled() -> bool:
    return (BRIDGE / "req").is_dir() and (BRIDGE / "resp").is_dir()


def key_of(query: str) -> str:
    return re.sub(r"\s+", " ", query.strip().lower())


def load_cache() -> None:
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    with _lock:
        _cache.update({str(k): str(v) for k, v in data.items()})


def save_cache() -> None:
    try:
        stored = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    with _lock:
        for key, value in stored.items():
            _cache.setdefault(str(key), str(value))
        data = dict(list(_cache.items())[-20000:])
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = CACHE_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.replace(CACHE_FILE)


def cached(query: str) -> str | None:
    with _lock:
        return _cache.get(key_of(query))


def pending(query: str) -> bool:
    task = _running.get(key_of(query))
    return bool(task and not task.done())


async def ask_bridge(prompt: str) -> str:
    name = f"price-{int(time.time())}-{uuid.uuid4().hex[:8]}.json"
    request = {"prompt": prompt, "system": SYSTEM, "model": MODEL, "timeout": WAIT}
    temp = BRIDGE / "req" / f".{name}.tmp"
    temp.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    temp.replace(BRIDGE / "req" / name)
    answer = BRIDGE / "resp" / name
    deadline = time.time() + WAIT + 30
    while time.time() < deadline:
        if answer.exists():
            try:
                data = json.loads(answer.read_text(encoding="utf-8"))
            except ValueError:
                await asyncio.sleep(0.5)
                continue
            answer.unlink(missing_ok=True)
            if not data.get("ok"):
                raise RuntimeError(str(data.get("error"))[:200])
            return str(data.get("text") or "")
        await asyncio.sleep(0.5)
    (BRIDGE / "req" / name).unlink(missing_ok=True)
    raise TimeoutError("Claude did not answer in time")


async def _fix(query: str, hints: list[str]) -> str:
    key = key_of(query)
    started = time.time()
    try:
        answer = await ask_bridge(f"Query: {query}\nWords from real product titles: {', '.join(hints[:40]) or '-'}")
    except Exception as error:
        log.warning("Claude query fix failed", extra={"query": query, "error": repr(error)[:200]})
        return ""
    line = answer.strip().splitlines()[0] if answer.strip() else ""
    result = re.sub(r"\s+", " ", line).strip(" .\"'«»`")[:80]
    if "->" in result:
        result = result.split("->")[-1].strip()
    if key_of(result) == key:
        result = ""
    with _lock:
        _cache[key] = result
    await asyncio.to_thread(save_cache)
    log.info("Claude fixed query", extra={"query": query, "fixed": result or "-", "seconds": round(time.time() - started, 1)})
    return result


def start(query: str, hints: list[str]) -> bool:
    key = key_of(query)
    if not enabled() or cached(query) is not None or pending(query):
        return pending(query)
    _running[key] = asyncio.create_task(_fix(query, hints))
    _running[key].add_done_callback(lambda _: _running.pop(key, None))
    return True
