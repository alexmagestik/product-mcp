#!/usr/bin/env python3
"""product-mcp — MCP-сервер каталога товаров на SQLite.

Запуск:
    python mcp_server/server.py

Сервер поднимает Streamable HTTP транспорт MCP по адресу http://127.0.0.1:8000/mcp
и служебный health-check http://127.0.0.1:8000/health.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# .env лежит в корне проекта (на уровень выше mcp_server/).
ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

from mcp.server.mcpserver import MCPServer  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402

import tools as product_tools  # noqa: E402
from db import DB_PATH, get_connection, init_db  # noqa: E402

logger = logging.getLogger("product-mcp")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"Переменная окружения {name} должна быть целым числом, получено: {raw!r}") from exc


HOST = os.getenv("MCP_HOST", "127.0.0.1").strip() or "127.0.0.1"
PORT = _env_int("MCP_PORT", 8000)
MCP_PATH = os.getenv("MCP_PATH", "/mcp").strip() or "/mcp"
if not MCP_PATH.startswith("/"):
    MCP_PATH = "/" + MCP_PATH

SERVER_NAME = "product-mcp"
SERVER_VERSION = "1.0.0"

INSTRUCTIONS = """\
Ты подключён к каталогу товаров магазина «Product MCP».

Доступные инструменты:
- list_products — весь каталог товаров;
- find_product — поиск товара по части названия;
- add_product — добавление товара (название, категория, цена);
- calculate — безопасный калькулятор выражений.

Правила: не выдумывай товары, всегда получай данные через инструменты.
Для добавления товара нужны название, категория и цена — уточняй недостающее.
Цены указывай в рублях.
"""

mcp = MCPServer(
    name=SERVER_NAME,
    title="Product MCP — каталог товаров",
    description="MCP-сервер с каталогом из 100 товаров в SQLite и безопасным калькулятором.",
    instructions=INSTRUCTIONS,
    version=SERVER_VERSION,
)

# Регистрируем инструменты: MCP SDK сам строит для них JSON Schema.
product_tools.register_tools(mcp)


@mcp.custom_route("/health", methods=["GET"])
async def health_check(request: Request) -> JSONResponse:
    """Простой health-check: удобно проверить, что сервер и БД живы."""
    try:
        with get_connection() as conn:
            products_count = int(conn.execute("SELECT COUNT(*) AS c FROM products").fetchone()["c"])
        return JSONResponse(
            {
                "status": "ok",
                "service": SERVER_NAME,
                "version": SERVER_VERSION,
                "transport": "streamable-http",
                "endpoint": MCP_PATH,
                "database": str(DB_PATH),
                "products": products_count,
            }
        )
    except Exception as exc:  # pragma: no cover - диагностика на живой системе
        logger.exception("Health-check упал")
        return JSONResponse({"status": "error", "detail": str(exc)}, status_code=500)


@mcp.custom_route("/", methods=["GET"])
async def index(request: Request) -> JSONResponse:
    """Короткая справка для открытия в браузере."""
    return JSONResponse(
        {
            "service": SERVER_NAME,
            "version": SERVER_VERSION,
            "description": "MCP-сервер каталога товаров (SQLite + безопасный калькулятор).",
            "mcp_endpoint": MCP_PATH,
            "health": "/health",
            "tools": ["list_products", "find_product", "add_product", "calculate"],
        }
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    products_count = init_db()

    print("=" * 68)
    print(f"  {SERVER_NAME} v{SERVER_VERSION}")
    print("=" * 68)
    print(f"  MCP endpoint : http://{HOST}:{PORT}{MCP_PATH}")
    print(f"  Health check : http://{HOST}:{PORT}/health")
    print(f"  База данных  : {DB_PATH}")
    print(f"  Товаров в БД : {products_count}")
    print("  Инструменты  : list_products, find_product, add_product, calculate")
    print("=" * 68)
    print("  Остановка: Ctrl+C")
    print()
    sys.stdout.flush()

    mcp.run(
        "streamable-http",
        host=HOST,
        port=PORT,
        streamable_http_path=MCP_PATH,
    )


if __name__ == "__main__":
    main()
