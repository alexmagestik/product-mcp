"""MCP-инструменты для открытых внешних API.

Реализованы три инструмента:
1. get_crypto_price — курсы криптовалют через CoinGecko (без API-ключа).
2. search_games     — поиск игр через RAWG (нужен бесплатный ключ) с
                      автоматическим fallback на CheapShark (без ключа).
3. translate_text   — перевод через LibreTranslate (свой инстанс) с
                      автоматическим fallback на MyMemory (без ключа).

Все запросы идут по HTTPS, таймауты ограничены, ошибки внешних сервисов
возвращаются как структурированный JSON, чтобы LLM мог объяснить их человеку.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Annotated, Any

import httpx
from pydantic import Field

logger = logging.getLogger("product-mcp.api")

_TIMEOUT = httpx.Timeout(15.0, connect=6.0)
_USER_AGENT = "product-mcp/1.1 (+https://github.com/alexmagestik/product-mcp)"
_HEADERS = {"User-Agent": _USER_AGENT, "Accept": "application/json"}

# ---------------------------------------------------------------------------
# Общий HTTP-клиент
# ---------------------------------------------------------------------------


class ExternalAPIError(RuntimeError):
    """Внешний API недоступен или вернул ошибку."""


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip() if value else ""


def _request_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> Any:
    """Выполнить GET (или POST с JSON) и вернуть разобранный JSON."""
    try:
        with httpx.Client(
            timeout=_TIMEOUT,
            follow_redirects=True,
            headers=_HEADERS,
        ) as client:
            if json_body is not None:
                response = client.post(url, json=json_body)
            else:
                response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()
    except httpx.TimeoutException as exc:
        raise ExternalAPIError("сервис не ответил вовремя") from exc
    except httpx.HTTPStatusError as exc:
        detail = ""
        try:
            payload = exc.response.json()
            if isinstance(payload, dict):
                detail = str(payload.get("error") or payload.get("detail") or "")
        except Exception:
            detail = exc.response.text[:160]
        message = f"HTTP {exc.response.status_code}"
        if detail:
            message += f": {detail}"
        raise ExternalAPIError(message) from exc
    except httpx.HTTPError as exc:
        raise ExternalAPIError(f"ошибка сети ({exc.__class__.__name__})") from exc
    except ValueError as exc:
        raise ExternalAPIError("сервис вернул некорректный JSON") from exc


def _error(service: str, exc: Exception, hint: str = "") -> dict[str, Any]:
    logger.warning("%s: %s", service, exc)
    payload: dict[str, Any] = {
        "error": f"{service}: {exc}",
        "source": service,
    }
    if hint:
        payload["hint"] = hint
    return payload


def _round_or_none(value: Any, digits: int = 2) -> float | None:
    if isinstance(value, (int, float)):
        return round(float(value), digits)
    return None


# ---------------------------------------------------------------------------
# 1. Криптовалюты — CoinGecko (полностью открытый, без ключа)
# ---------------------------------------------------------------------------

_COINGECKO_DEFAULT_URL = "https://api.coingecko.com/api/v3"

_COIN_ALIASES: dict[str, str] = {
    "btc": "bitcoin",
    "bitcoin": "bitcoin",
    "биткоин": "bitcoin",
    "биткойн": "bitcoin",
    "eth": "ethereum",
    "ethereum": "ethereum",
    "ether": "ethereum",
    "эфир": "ethereum",
    "эфириум": "ethereum",
    "ton": "the-open-network",
    "toncoin": "the-open-network",
    "gram": "the-open-network",
    "тон": "the-open-network",
    "тонкоин": "the-open-network",
    "sol": "solana",
    "solana": "solana",
    "солана": "solana",
    "doge": "dogecoin",
    "dogecoin": "dogecoin",
    "догикоин": "dogecoin",
    "доджкоин": "dogecoin",
    "xrp": "ripple",
    "ripple": "ripple",
    "рипл": "ripple",
    "ada": "cardano",
    "cardano": "cardano",
    "кардано": "cardano",
    "dot": "polkadot",
    "polkadot": "polkadot",
    "полкадот": "polkadot",
    "ltc": "litecoin",
    "litecoin": "litecoin",
    "лайткоин": "litecoin",
    "bnb": "binancecoin",
    "binancecoin": "binancecoin",
    "trx": "tron",
    "tron": "tron",
    "трон": "tron",
    "shib": "shiba-inu",
    "shiba": "shiba-inu",
    "шиба": "shiba-inu",
    "pepe": "pepe",
    "пеппе": "pepe",
    "usdt": "tether",
    "tether": "tether",
    "юсдт": "tether",
    "usdc": "usd-coin",
    "dai": "dai",
    "matic": "matic-network",
    "polygon": "matic-network",
    "avax": "avalanche-2",
    "avalanche": "avalanche-2",
    "link": "chainlink",
    "chainlink": "chainlink",
    "xlm": "stellar",
    "stellar": "stellar",
    "xmr": "monero",
    "monero": "monero",
    "near": "near",
    "apt": "aptos",
    "aptos": "aptos",
    "sui": "sui",
    "arb": "arbitrum",
    "arbitrum": "arbitrum",
    "op": "optimism",
    "optimism": "optimism",
    "atom": "cosmos",
    "cosmos": "cosmos",
    "bch": "bitcoin-cash",
    "bitcoin-cash": "bitcoin-cash",
    "etc": "ethereum-classic",
    "ethereum-classic": "ethereum-classic",
    "dash": "dash",
    "uni": "uniswap",
    "uniswap": "uniswap",
}

_CURRENCY_ALIASES: dict[str, str] = {
    "usd": "usd",
    "доллар": "usd",
    "доллары": "usd",
    "$": "usd",
    "eur": "eur",
    "евро": "eur",
    "€": "eur",
    "rub": "rub",
    "руб": "rub",
    "рубль": "rub",
    "рубли": "rub",
    "₽": "rub",
    "gbp": "gbp",
    "фунт": "gbp",
    "£": "gbp",
    "cny": "cny",
    "юань": "cny",
    "jpy": "jpy",
    "иена": "jpy",
    "kzt": "kzt",
    "тенге": "kzt",
    "uah": "uah",
    "гривна": "uah",
    "try": "try",
    "лира": "try",
}


def _coingecko_base() -> str:
    return _env("COINGECKO_API_URL", _COINGECKO_DEFAULT_URL).rstrip("/")


def _resolve_coin_id(raw: str) -> str:
    key = raw.strip().casefold()
    return _COIN_ALIASES.get(key, key)


def _normalize_currency(raw: str) -> str:
    key = (raw or "usd").strip().casefold()
    return _CURRENCY_ALIASES.get(key, key)


def _fetch_markets(ids: list[str], currency: str) -> list[dict[str, Any]]:
    data = _request_json(
        f"{_coingecko_base()}/coins/markets",
        params={
            "vs_currency": currency,
            "ids": ",".join(ids),
            "price_change_percentage": "24h",
            "per_page": len(ids),
            "page": 1,
            "sparkline": "false",
        },
    )
    if not isinstance(data, list):
        raise ExternalAPIError("CoinGecko вернул неожиданный формат ответа")
    return data


def _search_coingecko_id(query: str) -> str | None:
    data = _request_json(
        f"{_coingecko_base()}/search",
        params={"query": query},
    )
    coins = data.get("coins") if isinstance(data, dict) else None
    if not coins:
        return None
    needle = query.casefold()
    for coin in coins:
        if needle in {
            str(coin.get("id", "")).casefold(),
            str(coin.get("symbol", "")).casefold(),
            str(coin.get("name", "")).casefold(),
        }:
            return coin.get("id")
    return coins[0].get("id")


def get_crypto_price(
    coins: Annotated[
        list[str],
        Field(
            description=(
                "Список криптовалют: id, тикер или название. "
                "Например: ['bitcoin'], ['btc', 'eth'], ['солана']."
            ),
            min_length=1,
            max_length=10,
        ),
    ],
    currency: Annotated[
        str,
        Field(
            description=(
                "Валюта цены: usd, rub, eur, gbp и т.п. "
                "Можно по-русски: «руб», «доллар», «евро»."
            ),
            min_length=1,
            max_length=20,
        ),
    ] = "usd",
) -> dict[str, Any]:
    """Узнать текущий курс криптовалют (CoinGecko, без API-ключа)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in coins:
        raw = str(item).strip()
        if raw and raw.casefold() not in seen:
            seen.add(raw.casefold())
            cleaned.append(raw)

    if not cleaned:
        return {"error": "Укажите хотя бы одну криптовалюту, например ['bitcoin']."}

    currency_code = _normalize_currency(currency)

    ids: list[str] = [_resolve_coin_id(raw) for raw in cleaned]
    unique_ids = list(dict.fromkeys(ids))

    try:
        rows = _fetch_markets(unique_ids, currency_code)
    except ExternalAPIError as exc:
        hint = ""
        if "429" in str(exc):
            hint = "CoinGecko ограничил частоту запросов, попробуйте через минуту."
        return _error("CoinGecko", exc, hint)

    rows_by_id = {
        str(row.get("id")): row
        for row in rows
        if isinstance(row, dict) and row.get("id")
    }

    # Неизвестные id пробуем найти через поиск CoinGecko.
    resolved: dict[str, str] = {}
    for raw, coin_id in zip(cleaned, ids):
        if coin_id in rows_by_id:
            continue
        try:
            found = _search_coingecko_id(raw)
        except ExternalAPIError as exc:
            logger.warning("CoinGecko search (%s): %s", raw, exc)
            found = None
        if found and found not in rows_by_id:
            resolved[coin_id] = found

    if resolved:
        try:
            extra_rows = _fetch_markets(list(resolved.values()), currency_code)
            for row in extra_rows:
                if isinstance(row, dict) and row.get("id"):
                    rows_by_id[str(row["id"])] = row
        except ExternalAPIError as exc:
            logger.warning("CoinGecko повторный запрос: %s", exc)

    results: list[dict[str, Any]] = []
    not_found: list[str] = []
    for raw, coin_id in zip(cleaned, ids):
        actual_id = coin_id if coin_id in rows_by_id else resolved.get(coin_id)
        row = rows_by_id.get(actual_id) if actual_id else None
        if not row:
            not_found.append(raw)
            continue
        results.append(
            {
                "requested": raw,
                "id": row.get("id"),
                "name": row.get("name"),
                "symbol": str(row.get("symbol") or "").upper(),
                "currency": currency_code,
                "price": row.get("current_price"),
                "change_24h_percent": _round_or_none(
                    row.get("price_change_percentage_24h")
                ),
                "last_updated": row.get("last_updated"),
            }
        )

    response: dict[str, Any] = {
        "source": "CoinGecko",
        "currency": currency_code,
        "results": results,
        "not_found": not_found,
    }
    if not results:
        response["hint"] = (
            "Проверьте название или тикер монеты. "
            "Примеры: bitcoin, ethereum, solana, ton, usdt."
        )
    elif not_found:
        response["hint"] = "Некоторые монеты не найдены — проверьте их названия."
    return response


# ---------------------------------------------------------------------------
# 2. Игры — RAWG (бесплатный ключ) + CheapShark (без ключа)
# ---------------------------------------------------------------------------

_RAWG_DEFAULT_URL = "https://api.rawg.io/api"
_CHEAPSHARK_URL = "https://www.cheapshark.com/api/1.0/games"

# Популярные русские названия игр: CheapShark и RAWG лучше ищут по-английски.
_GAME_ALIASES: dict[str, str] = {
    "ведьмак": "The Witcher",
    "ведьмак 3": "The Witcher 3: Wild Hunt",
    "киберпанк": "Cyberpunk 2077",
    "киберпанк 2077": "Cyberpunk 2077",
    "гта": "Grand Theft Auto",
    "гта 5": "Grand Theft Auto V",
    "скайрим": "The Elder Scrolls V: Skyrim",
    "майнкрафт": "Minecraft",
    "дум": "DOOM",
    "дуна": "Dune",
    "сталкер": "S.T.A.L.K.E.R.",
    "бог войны": "God of War",
    "человек-паук": "Spider-Man",
    "паук": "Spider-Man",
    "тетрис": "Tetris",
    "симс": "The Sims",
    "фифа": "FIFA",
    "фар край": "Far Cry",
    "ассасин": "Assassin's Creed",
    "ассасин крид": "Assassin's Creed",
    "резидент": "Resident Evil",
    "халф лайф": "Half-Life",
    "портал": "Portal",
    "марио": "Mario",
    "соник": "Sonic",
    "роблокс": "Roblox",
    "фортнайт": "Fortnite",
    "дота": "Dota 2",
    "дота 2": "Dota 2",
    "контрстрайк": "Counter-Strike",
    "кс": "Counter-Strike",
}


def _search_rawg(query: str, limit: int, api_key: str) -> dict[str, Any]:
    base = _env("RAWG_API_URL", _RAWG_DEFAULT_URL).rstrip("/")
    data = _request_json(
        f"{base}/games",
        params={"key": api_key, "search": query, "page_size": limit},
    )
    if not isinstance(data, dict):
        raise ExternalAPIError("RAWG вернул неожиданный формат ответа")

    results: list[dict[str, Any]] = []
    for game in data.get("results") or []:
        platforms = [
            str(item.get("platform", {}).get("name"))
            for item in game.get("platforms") or []
            if item.get("platform", {}).get("name")
        ]
        genres = [
            str(item.get("name"))
            for item in game.get("genres") or []
            if item.get("name")
        ]
        slug = game.get("slug")
        results.append(
            {
                "name": game.get("name"),
                "released": game.get("released"),
                "rating": _round_or_none(game.get("rating"), 2),
                "metacritic": game.get("metacritic"),
                "genres": genres,
                "platforms": platforms[:6],
                "url": f"https://rawg.io/games/{slug}" if slug else None,
            }
        )

    return {
        "source": "RAWG",
        "query": query,
        "count": data.get("count"),
        "results": results,
    }


def _search_cheapshark(query: str, limit: int) -> dict[str, Any]:
    data = _request_json(
        _CHEAPSHARK_URL,
        params={"title": query, "limit": limit},
    )
    if isinstance(data, dict) and data.get("error"):
        raise ExternalAPIError(str(data["error"]))
    if not isinstance(data, list):
        raise ExternalAPIError("CheapShark вернул неожиданный формат ответа")

    results: list[dict[str, Any]] = []
    for game in data[:limit]:
        cheapest = game.get("cheapest")
        try:
            price = round(float(cheapest), 2)
        except (TypeError, ValueError):
            price = None

        steam_app_id = game.get("steamAppID")
        deal_id = game.get("cheapestDealID")
        if steam_app_id:
            url = f"https://store.steampowered.com/app/{steam_app_id}/"
        elif deal_id:
            url = f"https://www.cheapshark.com/redirect?dealID={deal_id}"
        else:
            url = None

        results.append(
            {
                "name": game.get("external"),
                "cheapest_price": price,
                "currency": "USD",
                "steam_app_id": steam_app_id,
                "url": url,
            }
        )

    return {
        "source": "CheapShark",
        "query": query,
        "count": len(results),
        "results": results,
    }


def search_games(
    query: Annotated[
        str,
        Field(
            description="Название игры для поиска, например «Ведьмак», «The Witcher», «Dune».",
            min_length=1,
            max_length=200,
        ),
    ],
    limit: Annotated[
        int,
        Field(description="Сколько результатов вернуть (1–10).", ge=1, le=10),
    ] = 5,
) -> dict[str, Any]:
    """Найти игры: RAWG при наличии ключа, иначе CheapShark (без ключа)."""
    clean_query = (query or "").strip()
    if not clean_query:
        return {"error": "Укажите название игры для поиска."}

    api_query = _GAME_ALIASES.get(clean_query.casefold(), clean_query)
    rawg_key = _env("RAWG_API_KEY")
    errors: list[str] = []

    if rawg_key:
        try:
            result = _search_rawg(api_query, limit, rawg_key)
            result["query"] = clean_query
            if api_query != clean_query:
                result["query_used"] = api_query
            if not result["results"]:
                result["hint"] = "Попробуйте другое название или английский вариант."
            return result
        except ExternalAPIError as exc:
            errors.append(f"RAWG: {exc}")
            logger.warning("RAWG недоступен, пробуем CheapShark: %s", exc)

    try:
        result = _search_cheapshark(api_query, limit)
    except ExternalAPIError as exc:
        errors.append(f"CheapShark: {exc}")
        hint = (
            "Для RAWG получите бесплатный ключ на https://rawg.io/apidocs "
            "и добавьте RAWG_API_KEY в .env."
        )
        return _error("Games API", RuntimeError("; ".join(errors)), hint)

    result["query"] = clean_query
    if api_query != clean_query:
        result["query_used"] = api_query
    if not result["results"]:
        result["hint"] = "Попробуйте другое название или английский вариант."
    if errors:
        result["warning"] = (
            "RAWG недоступен, показаны данные CheapShark: " + "; ".join(errors)
        )
    elif not rawg_key:
        result["warning"] = (
            "RAWG_API_KEY не задан, поэтому использован открытый CheapShark. "
            "Бесплатный ключ RAWG: https://rawg.io/apidocs"
        )
    result["note"] = (
        "CheapShark показывает название игры и минимальную цену в магазинах (USD), "
        "без рейтинга и даты выхода."
    )
    return result


# ---------------------------------------------------------------------------
# 3. Перевод — LibreTranslate (свой инстанс) + MyMemory (без ключа)
# ---------------------------------------------------------------------------

_MYMEMORY_URL = "https://api.mymemory.translated.net/get"

_LANGUAGE_ALIASES: dict[str, str] = {
    "auto": "auto",
    "авто": "auto",
    "автоматически": "auto",
    "ru": "ru",
    "русский": "ru",
    "russian": "ru",
    "en": "en",
    "английский": "en",
    "english": "en",
    "es": "es",
    "испанский": "es",
    "spanish": "es",
    "de": "de",
    "немецкий": "de",
    "german": "de",
    "fr": "fr",
    "французский": "fr",
    "french": "fr",
    "it": "it",
    "итальянский": "it",
    "italian": "it",
    "pt": "pt",
    "португальский": "pt",
    "portuguese": "pt",
    "zh": "zh",
    "китайский": "zh",
    "chinese": "zh",
    "ja": "ja",
    "японский": "ja",
    "japanese": "ja",
    "ko": "ko",
    "корейский": "ko",
    "korean": "ko",
    "ar": "ar",
    "арабский": "ar",
    "arabic": "ar",
    "tr": "tr",
    "турецкий": "tr",
    "turkish": "tr",
    "uk": "uk",
    "украинский": "uk",
    "ukrainian": "uk",
    "pl": "pl",
    "польский": "pl",
    "polish": "pl",
    "nl": "nl",
    "нидерландский": "nl",
    "голландский": "nl",
    "dutch": "nl",
}


def _normalize_language(raw: str, default: str = "auto") -> str:
    value = (raw or default).strip().casefold()
    return _LANGUAGE_ALIASES.get(value, value)


def _libretranslate_url() -> str:
    url = _env("LIBRETRANSLATE_URL").rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "http://" + url
    return url


def _translate_libretranslate(
    text: str,
    source: str,
    target: str,
    url: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "q": text,
        "source": source,
        "target": target,
        "format": "text",
    }
    api_key = _env("LIBRETRANSLATE_API_KEY")
    if api_key:
        payload["api_key"] = api_key

    data = _request_json(f"{url}/translate", json_body=payload)
    if not isinstance(data, dict):
        raise ExternalAPIError("LibreTranslate вернул неожиданный формат ответа")

    translated = data.get("translatedText")
    if not isinstance(translated, str) or not translated:
        raise ExternalAPIError("LibreTranslate не вернул перевод")

    detected = data.get("detectedLanguage")
    if isinstance(detected, dict):
        detected = detected.get("language")

    return {
        "provider": "LibreTranslate",
        "source_language": detected or (source if source != "auto" else "auto"),
        "target_language": target,
        "translated_text": translated,
    }


def _chunk_text(text: str, limit: int = 450) -> list[str]:
    """Разбить длинный текст на части для MyMemory (ограничение длины запроса)."""
    text = text.strip()
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for part in re.split(r"(?<=[.!?…])\s+|\n+", text):
        part = part.strip()
        if not part:
            continue
        if len(part) > limit:
            for word in part.split():
                candidate = f"{current} {word}".strip()
                if len(candidate) > limit:
                    if current:
                        chunks.append(current)
                    current = word
                else:
                    current = candidate
        elif len(current) + len(part) + 1 > limit:
            if current:
                chunks.append(current)
            current = part
        else:
            current = f"{current} {part}".strip()

    if current:
        chunks.append(current)
    return chunks or [text[:limit]]


def _translate_mymemory(
    text: str,
    source: str,
    target: str,
    *,
    chunk_limit: int = 450,
) -> dict[str, Any]:
    source_param = "Autodetect" if source == "auto" else source
    translated_parts: list[str] = []
    detected_language: str | None = None

    for chunk in _chunk_text(text, chunk_limit):
        params: dict[str, Any] = {
            "q": chunk,
            "langpair": f"{source_param}|{target}",
        }
        email = _env("MYMEMORY_EMAIL")
        if email:
            params["de"] = email

        data = _request_json(_MYMEMORY_URL, params=params)
        if not isinstance(data, dict):
            raise ExternalAPIError("MyMemory вернул неожиданный формат ответа")

        status = str(data.get("responseStatus", ""))
        response_data = data.get("responseData") or {}
        if status != "200":
            detail = data.get("responseDetails") or response_data.get("translatedText")
            raise ExternalAPIError(str(detail or f"статус {status}"))

        translated = response_data.get("translatedText")
        if not isinstance(translated, str) or not translated:
            raise ExternalAPIError("MyMemory не вернул перевод")

        translated_parts.append(translated)
        if not detected_language:
            detected_language = response_data.get("detectedLanguage")

    return {
        "provider": "MyMemory",
        "source_language": detected_language or (source if source != "auto" else "auto"),
        "target_language": target,
        "translated_text": " ".join(translated_parts),
    }


def translate_text(
    text: Annotated[
        str,
        Field(
            description="Текст для перевода (до 2000 символов).",
            min_length=1,
            max_length=2000,
        ),
    ],
    target_language: Annotated[
        str,
        Field(
            description=(
                "Язык перевода: ISO-код или название, например ru, en, es, "
                "«русский», «английский»."
            ),
            min_length=2,
            max_length=32,
        ),
    ],
    source_language: Annotated[
        str,
        Field(
            description=(
                "Исходный язык: ISO-код или «auto» для автоопределения. "
                "По умолчанию auto."
            ),
            min_length=2,
            max_length=32,
        ),
    ] = "auto",
) -> dict[str, Any]:
    """Перевести текст через LibreTranslate (если настроен) или MyMemory."""
    clean_text = (text or "").strip()
    target = _normalize_language(target_language, "en")
    source = _normalize_language(source_language, "auto")

    if not clean_text:
        return {"error": "Текст для перевода пуст."}
    if not target or target == "auto":
        return {"error": "Укажите язык перевода, например ru или en."}

    if source != "auto" and source == target:
        return {
            "provider": "none",
            "source_language": source,
            "target_language": target,
            "translated_text": clean_text,
            "note": "Исходный и целевой языки совпадают — перевод не требуется.",
        }

    errors: list[str] = []
    lt_url = _libretranslate_url()
    if lt_url:
        try:
            return _translate_libretranslate(clean_text, source, target, lt_url)
        except ExternalAPIError as exc:
            errors.append(f"LibreTranslate: {exc}")
            logger.warning("LibreTranslate недоступен, пробуем MyMemory: %s", exc)

    try:
        result = _translate_mymemory(clean_text, source, target)
    except ExternalAPIError as exc:
        errors.append(f"MyMemory: {exc}")
        hint = (
            "Бесплатные публичные инстансы LibreTranslate нестабильны. "
            "Запустите свой: docker run -d -p 5000:5000 libretranslate/libretranslate "
            "и укажите LIBRETRANSLATE_URL=http://127.0.0.1:5000 в .env."
        )
        return _error("Translate API", RuntimeError("; ".join(errors)), hint)

    if errors:
        result["warning"] = (
            "LibreTranslate недоступен, использован MyMemory: " + "; ".join(errors)
        )
    if len(clean_text) > 450:
        result["note"] = "Длинный текст переведён по частям."
    return result


# ---------------------------------------------------------------------------
# Регистрация инструментов
# ---------------------------------------------------------------------------


def register_tools(server: Any) -> None:
    """Зарегистрировать внешние API-инструменты на MCP-сервере."""
    server.add_tool(
        get_crypto_price,
        name="get_crypto_price",
        title="Курс криптовалют",
        description=(
            "Текущий курс криптовалют через открытый CoinGecko API (без ключа). "
            "Принимает список монет (id/тикер/название) и валюту (usd, rub, eur). "
            "Возвращает цену, изменение за 24 часа и время обновления. "
            "Используй для вопросов «сколько стоит биткоин», «курс эфира в рублях» и т.п."
        ),
    )
    server.add_tool(
        search_games,
        name="search_games",
        title="Поиск игр",
        description=(
            "Поиск игр по названию. Основной источник — RAWG API (нужен бесплатный "
            "ключ RAWG_API_KEY), без ключа автоматически используется открытый "
            "CheapShark с минимальными ценами в магазинах. Возвращает название, "
            "дату выхода, рейтинг, жанры, платформы и ссылку."
        ),
    )
    server.add_tool(
        translate_text,
        name="translate_text",
        title="Перевод текста",
        description=(
            "Перевод текста на другой язык. Использует LibreTranslate, если задан "
            "LIBRETRANSLATE_URL, иначе открытый MyMemory (без ключа). Поддерживает "
            "автоопределение языка (source_language='auto')."
        ),
    )
