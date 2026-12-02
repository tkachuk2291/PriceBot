import json
import os
import time
from pathlib import Path

FILE = Path(os.getenv("ACCESS_FILE", "/access/PriceBot.json"))
_cache: dict = {"mtime": -1.0, "ids": set()}
_asked: dict[int, float] = {}
ASK_EVERY = 600


def owners() -> set[int]:
    return {int(x) for x in os.getenv("ALLOWED_IDS", "").replace(" ", "").split(",") if x.isdigit()}


def granted() -> set[int]:
    try:
        mtime = FILE.stat().st_mtime
    except OSError:
        return set()
    if mtime != _cache["mtime"]:
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
            _cache["ids"] = {int(x) for x in data.get("allowed", [])}
        except (OSError, ValueError, TypeError):
            _cache["ids"] = set()
        _cache["mtime"] = mtime
    return _cache["ids"]


def allowed(user_id: int | None) -> bool:
    return bool(user_id) and (user_id in owners() or user_id in granted())


def should_ask(user_id: int) -> bool:
    now = time.time()
    if now - _asked.get(user_id, 0) < ASK_EVERY:
        return False
    _asked[user_id] = now
    return True
