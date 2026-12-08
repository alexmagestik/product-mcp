# Product MCP + Telegram-бот

Полностью готовый к запуску проект из двух компонентов:

1. **`mcp_server`** — MCP-сервер каталога товаров на SQLite с 100 тестовыми товарами,
   безопасным калькулятором и Streamable HTTP транспортом.
2. **`telegram_bot`** — Telegram-бот, который понимает обычный язык, через OpenAI
   `gpt-4o-mini` решает, какой MCP-инструмент вызвать, получает данные и красиво
   отвечает пользователю.

```
Пользователь Telegram
        │  текст
        ▼
telegram_bot/bot.py ──► OpenAI gpt-4o-mini (tools)
        ▲                      │ tool_call
        │ финальный ответ      ▼
        └──────────── telegram_bot/mcp_client.py
                               │ MCP Streamable HTTP (JSON-RPC)
                               ▼
                        mcp_server/server.py
                               │
                               ▼
                        mcp_server/tools.py
                               │
                               ▼
                        mcp_server/db.py ──► products.db (SQLite)
```

---

## Что умеет

- **Каталог товаров** — 100 товаров в 13 категориях, база создаётся и заполняется
  автоматически при первом запуске.
- **Поиск** по части названия без учёта регистра (включая кириллицу).
- **Добавление товара** с валидацией названия, категории и цены.
- **Безопасный калькулятор** на `ast` — без `eval`/`exec`, с белым списком операций
  и защитой от деления на ноль и огромных степеней.
- **Диалог с LLM** — бот сам выбирает инструмент, уточняет недостающие данные,
  помнит контекст последних сообщений и умеет очищать историю командой `/reset`.
- **MCP JSON Schema** — схемы инструментов генерируются официальным MCP SDK
  автоматически и доступны любому MCP-клиенту.
- **Аккуратные ответы** — эмодзи, структура, рубли с копейками, разбиение длинных
  сообщений на части (лимит Telegram 4096 символов).

---

## Структура проекта

```
product-mcp/
├── .env                      # ваши секреты (не коммитится)
├── .env.example              # шаблон переменных окружения
├── .gitignore
├── README.md
├── requirements.txt          # агрегированные зависимости (оба компонента)
│
├── mcp_server/
│   ├── server.py             # запуск MCP-сервера (Streamable HTTP)
│   ├── db.py                 # SQLite: схема, подключение, 100 тестовых товаров
│   ├── tools.py              # list_products / find_product / add_product / calculate
│   ├── products.db           # создаётся автоматически при первом запуске
│   └── requirements.txt
│
└── telegram_bot/
    ├── bot.py                # Telegram-бот + agent loop (LLM ↔ MCP)
    ├── config.py             # чтение BOT_TOKEN и OPENAI_API_KEY из .env
    ├── mcp_client.py         # вызовы MCP-инструментов по HTTP
    └── requirements.txt
```

---

## Требования

- Python **3.10+** (проверено на 3.12)
- Токен Telegram-бота от [@BotFather](https://t.me/BotFather)
- API-ключ OpenAI с доступом к `gpt-4o-mini`
- macOS / Linux / Windows

---

## Быстрый старт

### 1. Создать и активировать виртуальное окружение

Из корня проекта:

```bash
python3 -m venv .venv
source .venv/bin/activate          # macOS / Linux
# .venv\Scripts\activate           # Windows PowerShell
```

### 2. Установить зависимости

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

Либо по отдельности:

```bash
pip install -r mcp_server/requirements.txt
pip install -r telegram_bot/requirements.txt
```

### 3. Заполнить `.env`

Создайте `.env` в корне проекта (или отредактируйте существующий) по образцу
`.env.example`:

```dotenv
BOT_TOKEN=123456789:AAExampleExampleExampleExampleExample
OPENAI_API_KEY=sk-proj-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
OPENAI_MODEL=gpt-4o-mini

MCP_SERVER_URL=http://127.0.0.1:8000/mcp
MCP_HOST=127.0.0.1
MCP_PORT=8000
MCP_PATH=/mcp
```

> `.env` уже добавлен в `.gitignore`. Не публикуйте его и не пересылайте ключи.

### 4. Запустить MCP-сервер

В первом терминале (из корня проекта, с активированным `.venv`):

```bash
python mcp_server/server.py
```

Можно и из папки сервера — команда из задания тоже работает:

```bash
cd mcp_server
python server.py
```

Ожидаемый вывод:

```
====================================================================
  product-mcp v1.0.0
====================================================================
  MCP endpoint : http://127.0.0.1:8000/mcp
  Health check : http://127.0.0.1:8000/health
  База данных  : /.../mcp_server/products.db
  Товаров в БД : 100
  Инструменты  : list_products, find_product, add_product, calculate
====================================================================
  Остановка: Ctrl+C
```

При первом запуске `products.db` создаётся автоматически и заполняется
100 товарами. При следующих запусках данные сохраняются, повторного
заполнения не происходит.

Проверка в другом терминале:

```bash
curl http://127.0.0.1:8000/health
```

```json
{
  "status": "ok",
  "service": "product-mcp",
  "version": "1.0.0",
  "transport": "streamable-http",
  "endpoint": "/mcp",
  "database": "/.../mcp_server/products.db",
  "products": 100
}
```

### 5. Запустить Telegram-бота

Во втором терминале (из корня проекта):

```bash
source .venv/bin/activate
python telegram_bot/bot.py
```

Бот начнёт polling. Откройте своего бота в Telegram и отправьте `/start`.

---

## Переменные окружения

| Переменная | Обязательна | По умолчанию | Назначение |
|---|---:|---|---|
| `BOT_TOKEN` | да | — | токен Telegram-бота |
| `OPENAI_API_KEY` | да | — | ключ OpenAI |
| `OPENAI_MODEL` | нет | `gpt-4o-mini` | модель OpenAI |
| `OPENAI_BASE_URL` | нет | официальный API | адрес OpenAI-совместимого API/прокси |
| `MCP_SERVER_URL` | нет | `http://127.0.0.1:8000/mcp` | адрес MCP-сервера для бота |
| `MCP_HOST` | нет | `127.0.0.1` | хост MCP-сервера |
| `MCP_PORT` | нет | `8000` | порт MCP-сервера |
| `MCP_PATH` | нет | `/mcp` | путь MCP endpoint |
| `MAX_HISTORY_MESSAGES` | нет | `12` | сколько сообщений диалога помнить |
| `MAX_TOOL_ROUNDS` | нет | `5` | максимум раундов LLM ↔ инструмент |
| `MAX_TOOL_RESULT_CHARS` | нет | `20000` | лимит результата инструмента для LLM |

Если изменить `MCP_PORT` или `MCP_PATH`, поменяйте и `MCP_SERVER_URL`,
иначе бот не найдёт сервер.

---

## MCP-инструменты

| Инструмент | Аргументы | Что возвращает |
|---|---|---|
| `list_products` | — | массив всех товаров `{id, name, category, price}` |
| `find_product` | `name: string` | массив товаров, в названии которых есть подстрока |
| `add_product` | `name: string`, `category: string`, `price: number` | созданный товар с `id` |
| `calculate` | `expression: string` | `{expression, result}` |

JSON Schema для каждого инструмента строится MCP SDK из аннотаций типов,
описаний `pydantic.Field` и docstring — вручную ничего описывать не нужно.
Клиенты получают её методом `tools/list`.

Примеры вызова из Python-клиента (файл `telegram_bot/mcp_client.py`):

```python
import asyncio
import mcp_client

async def main():
    tools = await mcp_client.list_tools()
    print([t["name"] for t in tools])

    print(await mcp_client.call_tool("find_product", {"name": "чай"}))
    print(await mcp_client.call_tool("add_product", {
        "name": "Манго", "category": "Фрукты", "price": 199.90,
    }))
    print(await mcp_client.call_tool("calculate", {"expression": "2400 * 15 / 100"}))

asyncio.run(main())
```

Запускать из папки `telegram_bot`, чтобы импорты `config` и `mcp_client`
работали:

```bash
cd telegram_bot
../.venv/bin/python - <<'PY'
import asyncio, mcp_client
print(asyncio.run(mcp_client.list_tools()))
PY
```

### Транспорт и совместимость

- Протокол: **MCP Streamable HTTP** (JSON-RPC 2.0).
- Endpoint: `POST http://127.0.0.1:8000/mcp`.
- Сервер реализован на официальном SDK `mcp` (пакет `mcp`, версия 2.x),
  поэтому совместим с MCP-клиентами, поддерживающими Streamable HTTP.
- Для ручной проверки удобно использовать MCP Inspector:

```bash
npx @modelcontextprotocol/inspector
```

В Inspector выберите транспорт **Streamable HTTP** и укажите
`http://127.0.0.1:8000/mcp`.

---

## Примеры запросов боту

| Вы пишете | Что происходит |
|---|---|
| «Покажи все товары» | `list_products`, вывод до 15 позиций + общее количество |
| «Какие есть напитки?» | `list_products`, фильтрация по категории |
| «Найди чай» | `find_product("чай")` → 3 вида чая |
| «Добавь товар яблоки 120 фрукт» | `add_product` + подтверждение с id |
| «Добавь товар» | бот задаёт уточняющий вопрос (нет названия/категории/цены) |
| «Сколько будет 15% от 2400?» | `calculate("2400 * 15 / 100")` → 360 ₽ |
| «Посчитай (120 + 80) * 2» | `calculate` → 400 |

Команды бота:

- `/start` — приветствие и примеры;
- `/help` — подробная справка;
- `/reset` — очистить историю диалога;
- `/status` — проверить доступность MCP-сервера и список инструментов.

---

## Как работает бот

1. Пользователь отправляет текст.
2. Бот подгружает список MCP-инструментов (`tools/list`) и преобразует их
   JSON Schema в формат OpenAI `tools`.
3. Отправляет диалог в `gpt-4o-mini` с `tool_choice="auto"`.
4. Если модель вернула `tool_calls`, бот вызывает соответствующие MCP-инструменты
   через Streamable HTTP, кладёт результаты в сообщения с ролью `tool`
   и снова спрашивает модель.
5. Цикл повторяется до финального текстового ответа (не более `MAX_TOOL_ROUNDS`).
6. Ответ отправляется в Telegram; ошибки инструментов передаются модели,
   чтобы она объяснила их пользователю.
7. В историю попадают только реплики пользователя и финальный ответ —
   без тяжёлых JSON-результатов.

---

## Безопасность

- **Нет `eval`/`exec`.** Калькулятор разбирает выражение в AST и выполняет только
  `+ - * / // % **`, скобки, унарный минус и функции `abs`, `round`, `min`, `max`,
  `sqrt`, `pow`. Длина выражения, степень и результат ограничены.
- **Параметризованный SQL** — все запросы к SQLite используют `?`, SQL-инъекции
  через поиск/добавление невозможны.
- **Валидация** названия, категории и цены (включая `NaN`/`inf` и отрицательные цены).
- **Секреты только в `.env`**, который исключён из git.
- **Сервер слушает `127.0.0.1`** по умолчанию — снаружи недоступен.
- **HTML экранируется** перед отправкой в Telegram; при ошибке разметки бот
  автоматически отправляет обычный текст.

---

## Решение проблем

### `ModuleNotFoundError: No module named 'mcp'`

Не активировано виртуальное окружение или не установлены зависимости:

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

### `address already in use` / порт 8000 занят

```bash
lsof -i :8000
```

Остановите старый процесс либо измените `MCP_PORT` **и** `MCP_SERVER_URL`
в `.env` (например, на 8001) и перезапустите оба компонента.

### Бот пишет «MCP-сервер недоступен»

Проверьте, что сервер запущен и health-check отвечает:

```bash
curl http://127.0.0.1:8000/health
```

Убедитесь, что `MCP_SERVER_URL` совпадает с `MCP_HOST`, `MCP_PORT` и `MCP_PATH`.

### OpenAI: `401 Unauthorized`

Неверный или просроченный `OPENAI_API_KEY`. Обновите ключ в `.env`
и перезапустите бота.

### OpenAI: `403 Country, region, or territory not supported`

OpenAI недоступен из вашего региона/сети. Нужен доступный регион,
VPN/прокси или другой провайдер, совместимый с OpenAI API:

```dotenv
OPENAI_BASE_URL=https://ваш-прокси-или-шлюз/v1
```

После изменения `.env` перезапустите бота.

### Telegram: `Conflict: terminated by other getUpdates request`

Запущено два экземпляра бота с одним токеном. Остановите лишний процесс.

### Telegram: `Flood control exceeded`

Слишком много запросов к Bot API. Подождите указанное в ошибке время.

### «Ничего не найдено», хотя товар есть

Поиск ищет подстроку в названии (не по категории). Попробуйте часть названия,
например «чай» вместо «чай чёрный индийский». Полный каталог — «Покажи все товары».

### Сбросить базу к 100 тестовым товарам

Остановите сервер, удалите файлы базы и запустите его снова:

```bash
rm -f mcp_server/products.db mcp_server/products.db-wal mcp_server/products.db-shm
python mcp_server/server.py
```

---

## Примечания по зависимостям

В задании упоминались `sqlite3`, `flask`/`fastapi`, `python-multipart` и `mcp-spec`.
В проекте они не нужны по техническим причинам:

- `sqlite3` — **стандартная библиотека Python**, отдельный пакет не существует;
- `flask`/`fastapi` — MCP SDK для Streamable HTTP уже использует
  **Starlette + Uvicorn**, отдельный веб-фреймворк не требуется;
- `python-multipart` — нужен только для form-data в FastAPI, здесь не используется;
- `mcp-spec` — такого пакета нет; официальный SDK называется **`mcp`**
  (он и указан в requirements);
- `openai` нужен только боту; MCP-сервер сам LLM не вызывает.

Зависимости разделены по компонентам и объединены в корневом `requirements.txt`.

---

## Остановка

- Бот: `Ctrl+C` в его терминале.
- MCP-сервер: `Ctrl+C` в его терминале.

База данных сохраняется между запусками.
