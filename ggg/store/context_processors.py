from decimal import Decimal

from .currency import get_usd_exchange_rates

CURRENCIES = {
    "en": ("USD", "$"),
    "fa": ("IRT", ""),
    "de": ("EUR", "€"),
    "ja": ("JPY", "¥"),
    "zh-hans": ("CNY", "¥"),
    "fr": ("EUR", "€"),
    "ru": ("RUB", "₽"),
}


def store_settings(request):
    language = request.session.get("site_language", "en")
    currency, symbol = CURRENCIES.get(language, CURRENCIES["en"])
    if currency == "USD":
        exchange_data = {"rates": {"USD": Decimal("1")}, "source_urls": {}, "updated_at": None}
        exchange_status = "online"
    else:
        exchange_data, exchange_status = get_usd_exchange_rates()
    rate = exchange_data["rates"].get(currency)
    if currency != "USD" and (exchange_status != "online" or rate is None):
        exchange_status = "unavailable" if exchange_status == "online" else exchange_status
        rate = None
    if currency == "USD":
        rate_note_key = "currency_usd_note"
    elif exchange_status == "online":
        rate_note_key = "currency_note"
    elif exchange_status == "stale":
        rate_note_key = "currency_stale_note"
    else:
        rate_note_key = "currency_unavailable_note"
    from .models import Category

    return {
        "site_language": language,
        "site_locale": {
            "fa": "fa-IR",
            "de": "de-DE",
            "ja": "ja-JP",
            "zh-hans": "zh-CN",
            "fr": "fr-FR",
            "ru": "ru-RU",
        }.get(language, "en-US"),
        "currency_code": currency,
        "currency_display_code": "تومان" if currency == "IRT" else currency,
        "currency_rate": rate or Decimal("1"),
        "currency_conversion_available": currency == "USD" or exchange_status == "online",
        "currency_symbol": symbol,
        "currency_rate_status": exchange_status,
        "currency_rate_note_key": rate_note_key,
        "currency_rates_updated_at": exchange_data["updated_at"],
        "currency_rate_source_url": exchange_data.get("source_urls", {}).get(currency, ""),
        "product_translation_unavailable": getattr(request, "product_translation_unavailable", False),
        "nav_categories": Category.objects.all()[:5],
    }
