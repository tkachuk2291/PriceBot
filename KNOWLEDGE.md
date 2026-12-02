# PriceBot

Агрегатор цен продуктових мереж України (як Hotline): Telegram-бот лише відкриває міні-застосунок, увесь пошук — у міні-застосунку. Без ШІ, тільки скрипти.

## Як працює
- `server.py` — aiohttp: `/` (index.html) і `/api/search?q=` під префіксами `""` і `/price`; кеш запиту 10 хв; фільтр релевантності `relevant()` (усі слова запиту мають бути в назві, з урахуванням закінчень і рос. літер ы/и/э); бот aiogram стартує лише коли є `BOT_TOKEN` і `WEBAPP_URL`.
- `sources.py` — паралельний пошук по всіх мережах, кожна мережа → `offer()` (ціна, стара ціна, знижка, наявність, об'єм, ціна за кг/л/шт, дата кінця акції).
- `units.py` — розбір об'єму з назви/поля («900г», «6х0,5 л», «1 кг»), ціна за одиницю.
- `index.html` — міні-застосунок: сортування (ціна, за кг/л/шт, знижка), фільтри (в наявності, лише акції, мережі, об'єм), останні запити в localStorage.

## Джерела (перевірено 2026-12-02, усе звичайними запитами без браузера)
- Сільпо: `GET sf-ecom-api.silpo.ua/v1/uk/branches/00000000-…/products?search=`; `displayRatio` = об'єм, `stock` = наявність, `ratio == "кг"` — ваговий. Фото: `images.silpo.ua/products/300x300/<icon>`.
- Фора: `POST api.catalog.ecom.fora.ua/api/2.0/exec/EcomCatalogGlobal`, метод `GetSimpleCatalogItems`, пошук у `customFilter`; об'єм у полі `unit` («900г»), наявність `quantity`. Акції: `GetPromotionCollection` + `Promos: [id]`.
- zakaz.ua (Novus, Metro, Ашан, Мегамаркет, Ultramarket, Cosmos, Екомаркет, За Раз): `GET stores-api.zakaz.ua/stores/<id>/products/search/?q=`; ціни в копійках; `weight` у грамах; `unit == "kg"` — ваговий; київські магазини в `ZAKAZ_STORES`. Акції: `categories/<id>/products/?promotion=1`.
- АТБ: HTML `atbmarket.com/sch?query=`; ціна `<data class="product-price__top">`, ціна з карткою `atbcard-sale__price-top`.
- Varus: `GET varus.ua/api/catalog/vue_storefront_catalog_2/product_v2/_search` з фільтром `{"attribute":"name","value":{"like":слово}}`; ціна/наявність у `sqpp_data_region_default` (регіон за замовчуванням), фото в цьому API немає. Пошуковий сервіс сайту (multisearch з ключем із коду сайту) НЕ використовуємо.

## Запуск
- Порт `127.0.0.1:8093`.
- `stack.env` (не в git): `BOT_TOKEN=…`, за потреби `WEBAPP_URL=…`.
- Публікація: `sudo tailscale funnel --bg --https=8443 --set-path /price http://127.0.0.1:8093` (публічно; робить власник).
- Захист: `/api/` відповідає лише на запити з Telegram — заголовок `X-Init-Data` перевіряється HMAC з `BOT_TOKEN` (TTL 24 год); `ALLOWED_IDS` — необов'язковий список Telegram id; `OPEN_ACCESS=1` вимикає перевірку (лише для тестів).

## Обмеження
- Наявність і ціни — для одного магазину/регіону за замовчуванням кожної мережі (переважно Київ, Varus — регіон за замовчуванням сайту).
- Доступ (2026-12-02): власник у `ALLOWED_IDS` (stack.env) пускається завжди; решта — зі списку AdminBot `/access/PriceBot.json` (том `~/.local/share/adminbot/access:/access:ro`, `access.py` перечитує за mtime). Незнайомий /start → лог `event: access_request` (не частіше 10 хв на людину) → AdminBot шле в канал картку з кнопками Пустить/Отказать.
- Логи — JSON (`JsonFormatter` у server.py), щоб їх розбирав сторож AdminBot.
- Стек живе в `/home/server/stacks/pricebot` (копія файлів репо + stack.env); деплой — AdminBot (`python -m adminbot.deploy PriceBot`) або вручну: синк файлів і `docker compose -p pricebot up -d --build` у папці стека.

## Инциденты
- 2026-12-02 (#49): /start від незнайомого користувача падав з `KeyError: "Attempt to overwrite 'name' in LogRecord"`, запит доступу не доходив до AdminBot. Причина: у `extra` логу `access_request` ключ `name` — зарезервований атрибут LogRecord. Фікс: передаємо `user_name`, `JsonFormatter` перейменовує його в `name` (контракт AdminBot збережено). Коміт 53a35ef.
- Очікування рішення (2026-12-02): /start від незнайомого → `/app/data/pending.json` (том `./data`) + повідомлення «⏳ чекаємо підтвердження»; цикл `announce` кожні 5 с дивиться `/access/PriceBot.json` (`allowed` / `denied`) і пише людині «✅ Доступ надано» з кнопкою або «❌ відмовлено». Старий відказ не рахується, якщо файл змінено раніше за новий запит.
- Екран доступу в міні-застосунку: `GET /api/access` → `allowed|pending|denied|none`, `POST /api/access/request` (обидва вимагають лише валідний initData, без дозволу). Без доступу пошук перекриває екран «🔒 Потрібен доступ» → «⏳ Чекаємо» (перевірка кожні 5 с) → відкривається сам або «❌ відмовлено» з кнопкою «Надіслати ще раз».
