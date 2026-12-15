# PriceBot

Price comparison for Ukrainian grocery chains, like Hotline but for food: one search shows the same product in Сільпо, АТБ, Фора, Varus, Novus, Metro, Ашан, Епіцентр, Rozetka, MAUDAU and more, sorted by price. The Telegram bot (@products_ukr_bot) only opens the Mini App; all the work happens there. No AI is needed for the search itself.

**Try it:** [@products_ukr_bot](https://t.me/products_ukr_bot) — open the Mini App and search any product. Demo mode gives new users a few free searches a day.

## What it does

- Searches all chains in parallel and shows price, old price and discount, availability, pack size and the price per kg / l / piece.
- Sorting by price, price per unit or discount; filters by chain, pack size, "in stock" and "only promotions".
- **Smart search without AI**: slang and Russian words (`семки` → насіння, `кофе` → кава), brands written in Cyrillic (`кока кола` → Coca-Cola), typo correction from a dictionary of real product names, suggestions while typing.
- **Promotions catalogue**: every chain is synced daily, with a price history of each product.
- Optional: Claude refines unclear queries in the background (the results appear without waiting for it).
- Recent searches are kept on the device.
- **Demo mode**: new users get a few searches a day, the whitelist has no limit (see below).

## How it works

```
Mini App (index.html) → GET /api/search?q=  (Telegram initData is checked)
   → smart.py: normalise the query → sources.py: all chains in parallel (plain HTTP APIs and HTML, no browser)
   → units.py: pack size and price per unit → relevance filter → JSON
catalog.py: daily sync of promotions into SQLite (06:00 Kyiv + on the day new promotions start)
```

The API answers only requests signed by Telegram (`X-Init-Data`, HMAC with the bot token), so the search can't be used from outside the Mini App.

## Stack

Python 3.12, aiohttp (server and HTTP client), aiogram 3, SQLite, vanilla JS Mini App, Docker Compose.

## Quick start

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the config:
   ```bash
   cp .env.example stack.env      # fill in BOT_TOKEN and your Telegram id in ALLOWED_IDS
   ```
2. Publish port `8093` over HTTPS (Telegram opens Mini Apps only over HTTPS), for example:
   ```bash
   tailscale funnel --bg --https=8443 --set-path /price http://127.0.0.1:8093
   ```
   and put the public address into `WEBAPP_URL` (e.g. `https://<host>:8443/price/`).
3. Start:
   ```bash
   docker compose --env-file stack.env up -d --build
   ```
4. Optional, AI refinement of unclear queries: log in to the [Claude Code CLI](https://docs.claude.com/en/docs/claude-code) and run `python3 tools/claude_bridge.py ./claude-bridge`.

Open the bot and press **/start**.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `BOT_TOKEN` | — | Telegram bot token |
| `ALLOWED_IDS` | — | Telegram ids with unlimited access (comma separated) |
| `WEBAPP_URL` | — | HTTPS address of the Mini App |
| `OPEN_ACCESS` | — | `1` turns off every access check (for local testing) |
| `ACCESS_DIR` | `./access` | Folder with `PriceBot.json`: whitelist and demo settings |

## Access and demo limits

Access is controlled by `access/PriceBot.json` (on the author's server AdminBot writes it from its Mini App):

```json
{"allowed": [123456789], "denied": [], "demo": {"enabled": true, "limit": 10}, "bonus": {}}
```

- Users from `ALLOWED_IDS` and `allowed` — no limits.
- `demo.enabled: true` — everyone else may make `limit` searches a day (Kyiv time). After that the Mini App shows
  "the demo limit for today is over" and the owner gets a request for unlimited access.
- `bonus` — extra searches for today: `{"123456789": {"day": "2026-12-16", "n": 10}}`.
- `demo.enabled: false` — strangers see "ask for access" and wait for the owner's decision.

## Project layout

```
server.py      aiohttp server, API, Telegram bot (/start opens the Mini App), access check
sources.py     one adapter per chain → unified offer
smart.py       query normalisation: slang, brands, typos, suggestions
units.py       pack size parsing and price per unit
catalog.py     daily promotions sync and price history
history.py     search history, llm.py — optional Claude refinement
access.py      whitelist, demo.py — daily demo quota
index.html     Mini App
```

## Notes

Prices and availability are for the default store or region of each chain (mostly Kyiv). The chains' sites change, so an adapter may need an update from time to time: a chain that fails is shown as an error, the others keep working.
