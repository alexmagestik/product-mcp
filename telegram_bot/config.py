"""Конфигурация Telegram-бота.

Все секреты читаются из .env в корне проекта. Значения по умолчанию
подходят для локального запуска MCP-сервера без дополнительных настроек.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


def _get(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip() if value else ""


def _get_int(name: str, default: int) -> int:
    try:
        return int(_get(name, str(default)))
    except ValueError:
        return default


BOT_TOKEN: str = _get("BOT_TOKEN")
OPENAI_API_KEY: str = _get("OPENAI_API_KEY")
OPENAI_MODEL: str = _get("OPENAI_MODEL", "gpt-4o-mini") or "gpt-4o-mini"

# Необязательный адрес OpenAI-совместимого API (прокси, шлюз, другой провайдер).
# Пустое значение = официальный https://api.openai.com/v1.
OPENAI_BASE_URL: str = _get("OPENAI_BASE_URL")

# Адрес MCP-сервера (Streamable HTTP). Должен совпадать с MCP_PATH в server.py.
MCP_SERVER_URL: str = _get("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp") or "http://127.0.0.1:8000/mcp"

# Сколько последних сообщений диалога (user + assistant) помнить.
MAX_HISTORY_MESSAGES: int = _get_int("MAX_HISTORY_MESSAGES", 12)

# Максимум раундов «модель → инструмент → модель» на один запрос.
MAX_TOOL_ROUNDS: int = _get_int("MAX_TOOL_ROUNDS", 5)

# Ограничение размера результата инструмента, отправляемого в LLM.
MAX_TOOL_RESULT_CHARS: int = _get_int("MAX_TOOL_RESULT_CHARS", 20000)

# Telegram не принимает сообщения длиннее 4096 символов.
TELEGRAM_MESSAGE_LIMIT: int = 4000


def missing_settings() -> list[str]:
    """Вернуть список обязательных переменных, которых не хватает."""
    required = {
        "BOT_TOKEN": BOT_TOKEN,
        "OPENAI_API_KEY": OPENAI_API_KEY,
    }
    return [name for name, value in required.items() if not value]
