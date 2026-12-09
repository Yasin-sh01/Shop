import json
import logging
import os
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_MODEL = "gemini-3.5-flash-lite"
RATE_CACHE_KEY = "store:gemini:usd_exchange_rates"
LAST_GOOD_CACHE_KEY = "store:gemini:usd_exchange_rates:last_good"
RETRY_CACHE_KEY = "store:gemini:usd_exchange_rates:retry"
RATE_CACHE_SECONDS = 60 * 60
LAST_GOOD_CACHE_SECONDS = 7 * 24 * 60 * 60
RETRY_CACHE_SECONDS = 5 * 60
MAX_RATE_AGE = timedelta(hours=1, minutes=5)
RATE_CURRENCIES = ("EUR", "JPY", "CNY", "RUB", "IRT")


def _is_fresh(rates):
    updated_at = rates.get("updated_at")
    if updated_at is None:
        return False
    age = timezone.now() - updated_at
    return timedelta(minutes=-5) <= age <= MAX_RATE_AGE


def _is_secure_source_url(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
    )


def _parse_model_output(text):
    stripped = text.strip()
    candidates = [stripped]
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            candidates.append("\n".join(lines[1:-1]).strip())

    for candidate in candidates:
        try:
            result = json.loads(candidate)
        except json.JSONDecodeError:
            start = candidate.find("{")
            end = candidate.rfind("}")
            if start < 0 or end <= start:
                continue
            try:
                result = json.loads(candidate[start:end + 1])
            except json.JSONDecodeError:
                continue
        if isinstance(result, dict):
            rates = result.get("rates")
            if not isinstance(rates, dict):
                rates = {
                    str(key).upper(): value
                    for key, value in result.items()
                    if str(key).upper() in RATE_CURRENCIES
                }
            else:
                rates = {str(key).upper(): value for key, value in rates.items()}
            sources = result.get("sources")
            if isinstance(sources, dict):
                sources = {str(key).upper(): value for key, value in sources.items()}
            else:
                sources = {}
            return rates, sources

    extracted_rates = {
        currency: value
        for currency, value in re.findall(
            r"\b(EUR|JPY|CNY|RUB|IRT)\b(?:\s*\([^)]*\))?\s*[:=]\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
            stripped,
            flags=re.IGNORECASE,
        )
    }
    if extracted_rates:
        return {key.upper(): value for key, value in extracted_rates.items()}, {}
    raise ValueError("Gemini returned no parseable exchange-rate values.")


def _fetch_rates(api_key):
    prompt = (
        "Use Google Search to find current online exchange quotes for 1 USD. "
        "Return EUR, JPY, CNY, and RUB as the latest commonly quoted exchange "
        "rate. For IRT, return the Tehran open-market USD selling price in toman "
        "(not rial). If a current quote cannot be found, provide your best "
        "reasonable approximate estimate instead of omitting the currency. "
        "Return only a JSON object with a numeric 'rates' object. Include a "
        "optional 'sources' object mapping currencies supported by a Google "
        "Search citation to that exact HTTPS URL; do not invent source URLs. "
        "Currency codes: "
        f"{', '.join(RATE_CURRENCIES)}."
    )
    request_payload = {
        "model": GEMINI_MODEL,
        "input": prompt,
        "tools": [{"type": "google_search"}],
        "store": False,
    }
    request = Request(
        GEMINI_API_URL,
        data=json.dumps(request_payload).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "Morrow Marketplace",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        payload = json.loads(response.read(1024 * 1024).decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("status", "completed") != "completed":
        raise ValueError("Gemini returned an incomplete exchange-rate response.")

    steps = payload.get("steps")
    if not isinstance(steps, list):
        steps = []

    text_parts = []
    grounded_urls = set()
    for step in steps:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        content = step.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "text":
                continue
            text = part.get("text")
            if isinstance(text, str):
                text_parts.append(text)
            annotations = part.get("annotations")
            if not isinstance(annotations, list):
                continue
            for annotation in annotations:
                if (
                    isinstance(annotation, dict)
                    and annotation.get("type") == "url_citation"
                    and _is_secure_source_url(annotation.get("url"))
                ):
                    grounded_urls.add(annotation["url"])

    if not text_parts and isinstance(payload.get("output_text"), str):
        text_parts.append(payload["output_text"])
    if not text_parts:
        raise ValueError("Gemini returned an empty exchange-rate response.")
    raw_rates, raw_sources = _parse_model_output("".join(text_parts))

    rates = {"USD": Decimal("1")}
    source_urls = {}
    for currency in RATE_CURRENCIES:
        if currency not in raw_rates:
            continue
        try:
            rate = Decimal(str(raw_rates[currency]).replace(",", ""))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if rate.is_finite() and rate > 0:
            rates[currency] = rate
            source_url = raw_sources.get(currency)
            if (
                _is_secure_source_url(source_url)
                and source_url in grounded_urls
            ):
                source_urls[currency] = source_url

    if len(rates) == 1:
        raise ValueError("Gemini returned no valid exchange rates.")
    missing_currencies = [currency for currency in RATE_CURRENCIES if currency not in rates]
    if missing_currencies:
        available_currencies = [currency for currency in RATE_CURRENCIES if currency in rates]
        logger.warning(
            "Gemini returned partial currency rates; missing: %s; available: %s.",
            ", ".join(missing_currencies),
            ", ".join(available_currencies) or "none",
        )
    return {
        "rates": rates,
        "source_urls": source_urls,
        "updated_at": timezone.now(),
    }


def get_usd_exchange_rates():
    cached_rates = cache.get(RATE_CACHE_KEY)
    if cached_rates is not None and _is_fresh(cached_rates):
        return cached_rates, "online"
    if cached_rates is not None:
        cache.delete(RATE_CACHE_KEY)

    last_good_rates = cache.get(LAST_GOOD_CACHE_KEY)
    if cache.get(RETRY_CACHE_KEY):
        if last_good_rates is not None:
            return last_good_rates, "stale"
        return {"rates": {}, "source_urls": {}, "updated_at": None}, "unavailable"

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.warning(
            "Currency conversion is unavailable because GEMINI_API_KEY is not set in this Django process."
        )
        cache.set(RETRY_CACHE_KEY, True, RETRY_CACHE_SECONDS)
        return {"rates": {}, "source_urls": {}, "updated_at": None}, "unavailable"

    try:
        rates = _fetch_rates(api_key)
    except (OSError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        if isinstance(error, HTTPError):
            logger.warning("Gemini currency search request failed (HTTP %s).", error.code)
        elif isinstance(error, ValueError):
            logger.warning("Gemini currency search response could not be parsed: %s", error)
        else:
            logger.warning("Gemini currency search request failed (%s).", type(error).__name__)
        cache.set(RETRY_CACHE_KEY, True, RETRY_CACHE_SECONDS)
        if last_good_rates is not None:
            return last_good_rates, "stale"
        return {"rates": {}, "source_urls": {}, "updated_at": None}, "unavailable"

    cache.set(RATE_CACHE_KEY, rates, RATE_CACHE_SECONDS)
    cache.set(LAST_GOOD_CACHE_KEY, rates, LAST_GOOD_CACHE_SECONDS)
    cache.delete(RETRY_CACHE_KEY)
    return rates, "online"
