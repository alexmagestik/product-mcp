#!/usr/bin/env python3
"""Telegram-бот каталога товаров поверх MCP-сервера product-mcp.

Схема работы:
    сообщение пользователя
        → OpenAI gpt-4o-mini (tools = MCP-инструменты)
        → при необходимости бот вызывает MCP tool по HTTP
        → результат возвращается в LLM
        → финальный красивый ответ отправляется в Telegram

Запуск:
    python telegram_bot/bot.py
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from collections import defaultdict, deque
from datetime import date
from typing import Any

from openai import (
    APIConnectionError,
    APIError,
    AsyncOpenAI,
    AuthenticationError,
    PermissionDeniedError,
)
from telegram import BotCommand, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import config
import mcp_client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
logger = logging.getLogger("product-bot")

SYSTEM_PROMPT = """\
Ты — вежливый универсальный ассистент проекта «Product MCP». Сегодня {today}.
Помогаешь с каталогом товаров, поиском и добавлением, расчётами, курсами
криптовалют, играми и переводом текста.

ПРАВИЛА РАБОТЫ С ИНСТРУМЕНТАМИ (обязательно):
1. Любые данные о товарах бери ТОЛЬКО через инструменты. Никогда не придумывай
   названия, цены, категории и количество товаров.
2. «Покажи все товары», «что есть в каталоге», «товары категории X» →
   вызови list_products и отфильтруй/покажи нужное.
3. «Найди …», «есть ли …» → вызови find_product с частью названия.
4. «Добавь …» → вызови add_product. Для добавления нужны название, категория
   и цена. Если пользователь не указал хотя бы одно поле (например, категорию),
   НЕ вызывай инструмент, а задай один короткий уточняющий вопрос.
5. Любая арифметика, проценты, скидки, суммы → вызови calculate.
6. Если инструмент вернул пустой список — скажи, что ничего не найдено,
   и предложи посмотреть весь каталог.
7. Если запрос непонятен или допускает несколько трактовок — задай
   один короткий уточняющий вопрос, не выдумывай ответ.
8. Курсы криптовалют («сколько стоит биткоин», «курс эфира в рублях») →
   вызови get_crypto_price. Если валюта не указана, используй usd и явно
   подпиши валюту. Никогда не называй курс без вызова инструмента.
9. Игры («найди игру», «что за игра») → вызови search_games. Покажи название,
   дату выхода, рейтинг, жанры, платформы и ссылку, если они есть. Если источник
   CheapShark — честно скажи, что это минимальные цены в магазинах в USD.
10. Перевод («переведи на английский», «как будет по-русски») → вызови
    translate_text. Если целевой язык не указан, уточни его. Исходный язык
    обычно можно оставить auto. Верни перевод и при желании исходный язык.
11. Если внешний API вернул ошибку или пустой результат — честно сообщи об этом,
    не придумывай данные. Для игр без ключа RAWG используй доступный fallback.

ФОРМАТ ОТВЕТА:
- Отвечай по-русски, дружелюбно и структурированно.
- Используй эмодзи, короткие заголовки и маркеры «•».
- Цены — в рублях, с двумя знаками после запятой и символом ₽
  (например, 129,90 ₽). Не используй Markdown-таблицы.
- Если товаров много, покажи не больше 15 позиций и укажи общее количество.
- Курсы криптовалют показывай с валютой и изменением за 24 часа, если оно есть.
- Игры оформляй коротким списком: название, год/дата, рейтинг, платформы.
- В переводе явно отдели переведённый текст от комментария.
- После добавления товара подтверди название, категорию, цену и id.
- Не упоминай названия инструментов, MCP, JSON и технические подробности.
- Не используй символы ** и # в ответе — только обычный текст, эмодзи и «•».
"""

# ---------------------------------------------------------------------------
# Состояние бота
# ---------------------------------------------------------------------------

_histories: dict[int, deque[dict[str, str]]] = defaultdict(
    lambda: deque(maxlen=config.MAX_HISTORY_MESSAGES)
)
_openai_client: AsyncOpenAI | None = None
_tools_cache: list[dict[str, Any]] | None = None


def get_openai() -> AsyncOpenAI:
    global _openai_client
    if _openai_client is None:
        options: dict[str, Any] = {"api_key": config.OPENAI_API_KEY}
        if config.OPENAI_BASE_URL:
            options["base_url"] = config.OPENAI_BASE_URL
        _openai_client = AsyncOpenAI(**options)
    return _openai_client


async def get_openai_tools() -> list[dict[str, Any]]:
    """Получить MCP-инструменты и преобразовать их в формат OpenAI tools."""
    global _tools_cache
    if _tools_cache is None:
        mcp_tools = await mcp_client.list_tools()
        _tools_cache = [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool.get("inputSchema")
                    or {"type": "object", "properties": {}},
                },
            }
            for tool in mcp_tools
        ]
        logger.info(
            "Загружены MCP-инструменты: %s",
            ", ".join(tool["name"] for tool in mcp_tools),
        )
    return _tools_cache


def remember(chat_id: int, user_text: str, answer: str) -> None:
    _histories[chat_id].append({"role": "user", "content": user_text})
    _histories[chat_id].append({"role": "assistant", "content": answer})


# ---------------------------------------------------------------------------
# LLM + MCP agent loop
# ---------------------------------------------------------------------------


async def ask_assistant(chat_id: int, user_text: str) -> str:
    """Прогнать запрос через LLM и MCP-инструменты, вернуть финальный ответ."""
    tools = await get_openai_tools()

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(today=date.today().isoformat())},
        *list(_histories[chat_id]),
        {"role": "user", "content": user_text},
    ]

    for round_index in range(config.MAX_TOOL_ROUNDS + 1):
        allow_tools = round_index < config.MAX_TOOL_ROUNDS and bool(tools)
        request: dict[str, Any] = {
            "model": config.OPENAI_MODEL,
            "messages": messages,
            "temperature": 0.3,
        }
        if allow_tools:
            request["tools"] = tools
            request["tool_choice"] = "auto"

        response = await get_openai().chat.completions.create(**request)
        message = response.choices[0].message
        tool_calls = list(message.tool_calls or [])

        if not tool_calls:
            answer = (message.content or "").strip()
            if not answer:
                answer = (
                    "🤔 Не получилось сформулировать ответ. "
                    "Попробуйте переформулировать запрос."
                )
            remember(chat_id, user_text, answer)
            return answer

        # Добавляем в историю запрос модели с выбранными инструментами.
        messages.append(
            {
                "role": "assistant",
                "content": message.content or None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    }
                    for call in tool_calls
                ],
            }
        )

        for call in tool_calls:
            tool_name = call.function.name
            try:
                arguments = json.loads(call.function.arguments or "{}")
                if not isinstance(arguments, dict):
                    raise ValueError("Аргументы инструмента должны быть объектом JSON.")
            except (json.JSONDecodeError, ValueError) as exc:
                logger.warning("Некорректные аргументы для %s: %s", tool_name, exc)
                tool_result = json.dumps(
                    {"error": f"Некорректные аргументы: {exc}"}, ensure_ascii=False
                )
            else:
                logger.info("MCP tool call: %s(%s)", tool_name, json.dumps(arguments, ensure_ascii=False))
                try:
                    tool_result = await mcp_client.call_tool(tool_name, arguments)
                except Exception as exc:
                    logger.exception("Ошибка MCP-инструмента %s", tool_name)
                    tool_result = json.dumps(
                        {"error": f"Ошибка инструмента {tool_name}: {exc}"},
                        ensure_ascii=False,
                    )

            if len(tool_result) > config.MAX_TOOL_RESULT_CHARS:
                tool_result = (
                    tool_result[: config.MAX_TOOL_RESULT_CHARS]
                    + "\n… (результат обрезан, данных слишком много)"
                )

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": tool_result,
                }
            )

    # Сюда попасть нельзя: на последнем раунде инструменты не передаются.
    raise RuntimeError("Не удалось получить финальный ответ от модели.")


# ---------------------------------------------------------------------------
# Форматирование и отправка сообщений
# ---------------------------------------------------------------------------

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_HEADING_RE = re.compile(r"(?m)^#{1,6}\s*(.+)$")
_CODE_RE = re.compile(r"`([^`\n]+)`")


def to_telegram_html(text: str) -> str:
    """Аккуратно преобразовать простой Markdown модели в безопасный HTML."""
    escaped = html.escape(text, quote=False)
    escaped = _BOLD_RE.sub(r"<b>\1</b>", escaped)
    escaped = _HEADING_RE.sub(r"<b>\1</b>", escaped)
    escaped = _CODE_RE.sub(r"<code>\1</code>", escaped)
    return escaped


def split_text(text: str, limit: int = config.TELEGRAM_MESSAGE_LIMIT) -> list[str]:
    """Разбить длинный текст на части по границам строк."""
    text = (text or "").strip()
    if not text:
        return ["Пустой ответ."]
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current.strip():
                chunks.append(current.rstrip())
                current = ""
            chunks.append(line[:limit].rstrip())
            line = line[limit:]

        if len(current) + len(line) > limit:
            if current.strip():
                chunks.append(current.rstrip())
            current = line
        else:
            current += line

    if current.strip():
        chunks.append(current.rstrip())
    return chunks or [text[:limit]]


async def send_long_message(message, text: str) -> None:
    """Отправить текст в Telegram, разбив его на допустимые по длине части."""
    chunks = split_text(text)
    for index, chunk in enumerate(chunks):
        try:
            await message.reply_text(
                to_telegram_html(chunk),
                parse_mode=ParseMode.HTML,
            )
        except BadRequest:
            # Если HTML не распарсился (например, из-за непарного **),
            # отправляем тот же текст без разметки.
            logger.warning("HTML-разметка не принята Telegram, отправляю как текст")
            try:
                await message.reply_text(chunk)
            except TelegramError:
                logger.exception("Не удалось отправить часть сообщения")
                return
        except TelegramError:
            logger.exception("Не удалось отправить часть сообщения")
            return

        if index < len(chunks) - 1:
            await asyncio.sleep(0.5)


async def keep_typing(bot, chat_id: int, stop: asyncio.Event) -> None:
    """Держать индикатор «печатает…», пока бот думает."""
    while not stop.is_set():
        try:
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
        except TelegramError:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=4.0)
        except asyncio.TimeoutError:
            continue


# ---------------------------------------------------------------------------
# Telegram handlers
# ---------------------------------------------------------------------------

START_TEXT = (
    "👋 Привет! Я ассистент проекта «Product MCP».\n\n"
    "Умею:\n"
    "• показывать товары и искать их по названию\n"
    "• добавлять новые товары\n"
    "• считать суммы, скидки и проценты\n"
    "• показывать курсы криптовалют\n"
    "• искать игры и цены на них\n"
    "• переводить текст на другие языки\n\n"
    "Попробуйте написать:\n"
    "• «Покажи все товары»\n"
    "• «Найди чай»\n"
    "• «Добавь товар яблоки 120 фрукт»\n"
    "• «Сколько будет 15% от 2400?»\n"
    "• «Курс биткоина в рублях»\n"
    "• «Найди игру Ведьмак»\n"
    "• «Переведи на английский: добро пожаловать»\n\n"
    "Команды: /help, /reset, /status"
)

HELP_TEXT = (
    "📖 Как со мной общаться\n\n"
    "Пишите обычным языком — я сам выберу нужное действие и инструмент.\n\n"
    "Примеры:\n"
    "• «Покажи все товары»\n"
    "• «Какие есть напитки?»\n"
    "• «Найди чай»\n"
    "• «Добавь товар груши 180 фрукты»\n"
    "• «Посчитай 1250 * 3 + 50»\n"
    "• «Курс биткоина и эфира в долларах»\n"
    "• «Найди игру The Witcher»\n"
    "• «Переведи на испанский: где ближайший магазин?»\n\n"
    "Команды:\n"
    "/start — приветствие\n"
    "/help — эта справка\n"
    "/reset — очистить историю диалога\n"
    "/status — состояние подключения"
)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(START_TEXT)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(HELP_TEXT)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat and update.message:
        _histories.pop(update.effective_chat.id, None)
        await update.message.reply_text("🧹 История диалога очищена. Начнём заново!")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        tools = await mcp_client.list_tools()
    except Exception as exc:
        await update.message.reply_text(
            "⚠️ MCP-сервер недоступен.\n\n"
            f"Адрес: {config.MCP_SERVER_URL}\n"
            "Запустите его командой:\n"
            "python mcp_server/server.py\n\n"
            f"Детали: {exc}"
        )
        return

    names = "\n".join(f"• {tool['name']}" for tool in tools)
    await update.message.reply_text(
        "✅ Всё работает\n\n"
        f"🤖 Модель: {config.OPENAI_MODEL}\n"
        f"🔌 MCP-сервер: {config.MCP_SERVER_URL}\n\n"
        f"Доступные действия:\n{names}"
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    if not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    user_text = update.message.text.strip()
    if not user_text:
        return

    stop_event = asyncio.Event()
    typing_task = asyncio.create_task(keep_typing(context.bot, chat_id, stop_event))

    try:
        answer = await ask_assistant(chat_id, user_text)
    except AuthenticationError:
        logger.exception("OpenAI отклонил API-ключ")
        answer = (
            "🔑 OpenAI отклонил API-ключ.\n"
            "Проверьте значение OPENAI_API_KEY в файле .env и перезапустите бота."
        )
    except PermissionDeniedError:
        logger.exception("OpenAI запретил запрос (регион/модель)")
        answer = (
            "🌍 OpenAI отклонил запрос: регион или модель недоступны.\n"
            "Проверьте OPENAI_MODEL и доступность OpenAI в вашей стране."
        )
    except APIConnectionError:
        logger.exception("Нет соединения с OpenAI")
        answer = (
            "🌐 Не удалось связаться с OpenAI.\n"
            "Проверьте интернет-соединение и повторите запрос."
        )
    except APIError:
        logger.exception("Ошибка OpenAI API")
        answer = (
            "⚠️ OpenAI временно вернул ошибку.\n"
            "Попробуйте ещё раз через минуту."
        )
    except mcp_client.MCPClientError:
        logger.exception("MCP-сервер недоступен")
        answer = (
            "⚠️ Не удалось получить данные из каталога.\n\n"
            "Похоже, MCP-сервер не запущен. Запустите его в отдельном терминале:\n"
            "python mcp_server/server.py\n\n"
            "Затем повторите запрос."
        )
    except Exception:
        logger.exception("Непредвиденная ошибка при обработке сообщения")
        answer = (
            "😔 Что-то пошло не так при обработке запроса.\n"
            "Попробуйте ещё раз через минуту или переформулируйте вопрос."
        )
    finally:
        stop_event.set()
        typing_task.cancel()
        try:
            await typing_task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Ошибка в задаче индикатора набора текста")

    await send_long_message(update.message, answer)


async def handle_unsupported(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            "Пока я понимаю только текст 🙂\n"
            "Напишите, например: «Покажи все товары» или «Найди чай»."
        )


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------


async def post_init(application: Application) -> None:
    try:
        await application.bot.set_my_commands(
            [
                BotCommand("start", "Приветствие"),
                BotCommand("help", "Справка и примеры"),
                BotCommand("reset", "Очистить историю диалога"),
                BotCommand("status", "Проверить подключение"),
            ]
        )
    except TelegramError as exc:
        # Например, Flood control: бот всё равно должен запуститься.
        logger.warning("Не удалось установить список команд: %s", exc)

    try:
        tools = await get_openai_tools()
        logger.info("MCP-сервер доступен. Инструментов: %d", len(tools))
    except Exception as exc:
        logger.warning("MCP-сервер пока недоступен: %s", exc)


def main() -> None:
    missing = config.missing_settings()
    if missing:
        raise SystemExit(
            "Не заданы обязательные переменные окружения: "
            + ", ".join(missing)
            + "\nЗаполните .env в корне проекта (пример — .env.example)."
        )

    application = (
        Application.builder()
        .token(config.BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("help", cmd_help))
    application.add_handler(CommandHandler("reset", cmd_reset))
    application.add_handler(CommandHandler("status", cmd_status))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_unsupported))

    logger.info("Модель: %s", config.OPENAI_MODEL)
    logger.info("MCP-сервер: %s", config.MCP_SERVER_URL)
    logger.info("Бот запущен. Остановка: Ctrl+C")

    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
