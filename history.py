import os
import sqlite3
import time
from pathlib import Path

DB = Path(os.getenv("HISTORY_DB", "/app/data/searches.db"))


def connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS searches (
        at REAL, user_id INTEGER, name TEXT, username TEXT, query TEXT, understood TEXT, offers INTEGER, by_ai INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS searches_at ON searches (at)")
    return db


def record(user: dict | None, query: str, data: dict) -> None:
    user = user or {}
    name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
    db = connect()
    with db:
        db.execute("INSERT INTO searches VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (time.time(), user.get("id"), name, user.get("username") or "", query,
                    data.get("understood") or "", data.get("count", 0), int(bool(data.get("by_ai")))))
    db.close()


def recent(limit: int = 30) -> list[dict]:
    db = connect()
    rows = [dict(row) for row in db.execute("SELECT * FROM searches ORDER BY at DESC LIMIT ?", (limit,))]
    db.close()
    return rows


def users(days: int = 7) -> list[dict]:
    db = connect()
    rows = [dict(row) for row in db.execute(
        "SELECT user_id, MAX(name) AS name, MAX(username) AS username, COUNT(*) AS searches, MAX(at) AS last "
        "FROM searches WHERE at > ? GROUP BY user_id ORDER BY searches DESC", (time.time() - days * 86400,))]
    db.close()
    return rows
