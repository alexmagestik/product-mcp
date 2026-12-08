"""Клиент MCP-сервера product-mcp по протоколу Streamable HTTP.

Каждый вызов открывает короткую MCP-сессию: initialize → операция → закрытие.
Это надёжно для локального сервера и не требует держать долгоживущее
соединение в event loop Telegram-бота.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from config import MCP_SERVER_URL

logger = logging.getLogger(__name__)


class MCPClientError(RuntimeError):
    """Не удалось подключиться к MCP-серверу или выполнить запрос."""


class MCPToolError(MCPClientError):
    """Инструмент MCP вернул ошибку выполнения."""


@asynccontextmanager
async def _open_session() -> AsyncIterator[ClientSession]:
    try:
        async with streamable_http_client(MCP_SERVER_URL) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield session
    except MCPClientError:
        raise
    except Exception as exc:
        raise MCPClientError(
            f"Не удалось подключиться к MCP-серверу {MCP_SERVER_URL}. "
            f"Проверьте, что запущен `python mcp_server/server.py`. Детали: {exc}"
        ) from exc


async def list_tools() -> list[dict[str, Any]]:
    """Получить описания MCP-инструментов (name, description, inputSchema)."""
    async with _open_session() as session:
        result = await session.list_tools()

    tools: list[dict[str, Any]] = []
    for tool in result.tools:
        schema = tool.input_schema or {"type": "object", "properties": {}}
        tools.append(
            {
                "name": tool.name,
                "description": tool.description or "",
                "inputSchema": schema,
            }
        )
    return tools


def _result_to_text(result: Any) -> str:
    """Превратить CallToolResult в строку, понятную LLM."""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return json.dumps(structured, ensure_ascii=False, default=str)

    parts: list[str] = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
    if parts:
        return "\n".join(parts)
    return json.dumps({"result": None}, ensure_ascii=False)


async def call_tool(name: str, arguments: dict[str, Any] | None = None) -> str:
    """Вызвать MCP-инструмент и вернуть его результат строкой (JSON)."""
    async with _open_session() as session:
        result = await session.call_tool(name, arguments or {})

    text = _result_to_text(result)
    if getattr(result, "is_error", False):
        raise MCPToolError(text)
    return text
