"""MCP-инструменты сервера product-mcp.

Здесь нет ни одного вызова eval/exec: калькулятор разбирает выражение
в AST и вычисляет только безопасный белый список операций.
"""

from __future__ import annotations

import ast
import math
import operator
from typing import Annotated, Any

from pydantic import Field

from db import get_connection, row_to_product

Product = dict[str, Any]

# ---------------------------------------------------------------------------
# Каталог товаров
# ---------------------------------------------------------------------------


def list_products() -> list[Product]:
    """Вернуть все товары каталога."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, category, price FROM products ORDER BY id"
        ).fetchall()
    return [row_to_product(row) for row in rows]


def find_product(
    name: Annotated[
        str,
        Field(
            description=(
                "Часть названия товара для поиска без учёта регистра. "
                "Например: «чай», «яблоки», «наушники»."
            ),
            min_length=1,
        ),
    ],
) -> list[Product]:
    """Найти товары, в названии которых есть указанный текст."""
    query = (name or "").strip()
    if not query:
        raise ValueError("Параметр name не может быть пустым.")

    # Сравнение в Python, а не через SQL LIKE: LIKE в SQLite не понимает
    # регистр кириллицы, а сравнение lower() в Python понимает.
    needle = query.casefold()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, category, price FROM products ORDER BY name"
        ).fetchall()

    products = [row_to_product(row) for row in rows]
    return [p for p in products if needle in p["name"].casefold()]


def add_product(
    name: Annotated[
        str,
        Field(description="Название нового товара, например «Яблоки».", min_length=1),
    ],
    category: Annotated[
        str,
        Field(
            description=(
                "Категория товара, например «Фрукты», «Напитки», «Электроника». "
                "Если пользователь не назвал категорию — уточни её у него."
            ),
            min_length=1,
        ),
    ],
    price: Annotated[
        float,
        Field(description="Цена товара в рублях, неотрицательное число.", ge=0),
    ],
) -> Product:
    """Добавить новый товар в каталог и вернуть созданную запись."""
    clean_name = (name or "").strip()
    clean_category = (category or "").strip()

    if not clean_name:
        raise ValueError("Название товара не может быть пустым.")
    if not clean_category:
        raise ValueError("Категория товара не может быть пустой.")

    try:
        clean_price = float(price)
    except (TypeError, ValueError) as exc:
        raise ValueError("Цена должна быть числом, например 120 или 99.90.") from exc

    if not math.isfinite(clean_price):
        raise ValueError("Цена должна быть конечным числом.")
    if clean_price < 0:
        raise ValueError("Цена не может быть отрицательной.")

    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO products (name, category, price) VALUES (?, ?, ?)",
            (clean_name, clean_category, clean_price),
        )
        product_id = cursor.lastrowid
        row = conn.execute(
            "SELECT id, name, category, price FROM products WHERE id = ?",
            (product_id,),
        ).fetchone()

    if row is None:  # pragma: no cover - защита от невероятного сбоя
        raise RuntimeError("Не удалось сохранить товар в базе данных.")
    return row_to_product(row)


# ---------------------------------------------------------------------------
# Безопасный калькулятор на AST
# ---------------------------------------------------------------------------

_MAX_EXPRESSION_LENGTH = 200
_MAX_EXPONENT = 100
_MAX_ABS_OPERAND = 10**15
_MAX_ABS_RESULT = 10**18

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_FUNCTIONS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "pow": math.pow,
}


def _is_finite_number(value: Any) -> bool:
    """Проверить, что значение — конечное число (без падения на огромных int)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _eval_node(node: ast.AST) -> float:
    """Рекурсивно вычислить узел AST, пропуская только безопасные операции."""
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)

    if isinstance(node, ast.Constant):
        value = node.value
        # bool — подкласс int, поэтому отсекаем его отдельно.
        if not _is_finite_number(value):
            raise ValueError("Разрешены только конечные числовые значения.")
        return value

    if isinstance(node, ast.BinOp):
        op_type = type(node.op)
        if op_type not in _BIN_OPS:
            raise ValueError("Такая математическая операция не поддерживается.")
        left = _eval_node(node.left)
        right = _eval_node(node.right)

        if op_type is ast.Pow:
            if abs(right) > _MAX_EXPONENT:
                raise ValueError("Слишком большая степень (максимум 100).")
            if abs(left) > _MAX_ABS_OPERAND:
                raise ValueError("Слишком большое основание степени.")
        if op_type in (ast.Div, ast.FloorDiv, ast.Mod) and right == 0:
            raise ValueError("Деление на ноль невозможно.")

        result = _BIN_OPS[op_type](left, right)
        return _check_result(result)

    if isinstance(node, ast.UnaryOp):
        op_type = type(node.op)
        if op_type not in _UNARY_OPS:
            raise ValueError("Такой унарный оператор не поддерживается.")
        return _check_result(_UNARY_OPS[op_type](_eval_node(node.operand)))

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise ValueError(
                "Разрешены только функции: " + ", ".join(sorted(_FUNCTIONS)) + "."
            )
        if node.keywords:
            raise ValueError("Именованные аргументы функций не поддерживаются.")
        args = [_eval_node(arg) for arg in node.args]
        if not args:
            raise ValueError("У функции должны быть аргументы.")
        try:
            return _check_result(_FUNCTIONS[node.func.id](*args))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Ошибка вычисления функции: {exc}") from exc

    raise ValueError(
        "Выражение содержит недопустимые элементы. "
        "Разрешены числа, + - * / // % **, скобки и функции abs, round, min, max, sqrt, pow."
    )


def _check_result(value: float) -> float:
    if not _is_finite_number(value):
        raise ValueError("Результат должен быть конечным числом.")
    try:
        if abs(value) > _MAX_ABS_RESULT:
            raise ValueError("Результат слишком большой для вычисления.")
    except OverflowError as exc:
        raise ValueError("Результат слишком большой для вычисления.") from exc
    return value


def calculate(
    expression: Annotated[
        str,
        Field(
            description=(
                "Математическое выражение для вычисления, например "
                "«(120 + 80) * 2» или «sqrt(144) + 10 % 3»."
            ),
            min_length=1,
            max_length=_MAX_EXPRESSION_LENGTH,
        ),
    ],
) -> dict[str, Any]:
    """Безопасно вычислить арифметическое выражение (без eval)."""
    expr = (expression or "").strip()
    if not expr:
        raise ValueError("Выражение не может быть пустым.")
    if len(expr) > _MAX_EXPRESSION_LENGTH:
        raise ValueError(f"Выражение длиннее {_MAX_EXPRESSION_LENGTH} символов.")

    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError("Не удалось разобрать выражение: проверьте синтаксис.") from exc

    result = _eval_node(tree)
    # Убираем хвостовые нули и артефакты плавающей точки при выводе.
    if isinstance(result, float) and result.is_integer():
        result = int(result)

    return {"expression": expr, "result": result}


# ---------------------------------------------------------------------------
# Регистрация инструментов на MCP-сервере
# ---------------------------------------------------------------------------


def register_tools(server: Any) -> None:
    """Зарегистрировать все инструменты на переданном MCPServer.

    Схемы JSON Schema (input schema) MCP SDK строит автоматически
    из аннотаций типов и описаний pydantic Field.
    """
    server.add_tool(
        list_products,
        name="list_products",
        title="Список товаров",
        description=(
            "Вернуть полный список товаров каталога. Используй, когда пользователь "
            "просит показать все товары, весь каталог или товары по категории."
        ),
    )
    server.add_tool(
        find_product,
        name="find_product",
        title="Поиск товара по названию",
        description=(
            "Найти товары по части названия без учёта регистра. Используй для "
            "запросов вида «найди чай», «есть ли у вас наушники». "
            "Если ничего не найдено — предложи посмотреть весь каталог."
        ),
    )
    server.add_tool(
        add_product,
        name="add_product",
        title="Добавить товар",
        description=(
            "Добавить новый товар в каталог. Нужны название, категория и цена. "
            "Если пользователь не указал что-то из этого — сначала уточни."
        ),
    )
    server.add_tool(
        calculate,
        name="calculate",
        title="Калькулятор",
        description=(
            "Безопасно вычислить арифметическое выражение. Используй для любых "
            "математических запросов, например «сколько будет 15% от 2400» "
            "(выражение: 2400 * 15 / 100)."
        ),
    )
