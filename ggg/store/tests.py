from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO
import json
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import URLError

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from PIL import Image

from .context_processors import CURRENCIES
from .currency import RATE_CACHE_KEY, get_usd_exchange_rates
from .models import Category, Order, OrderItem, Product, ProductTranslation, SellerProfile, User


class ExchangeRateTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def _provider_payload(self):
        rates = {
            "EUR": 0.92,
            "JPY": 150.25,
            "CNY": 7.12,
            "RUB": 91.5,
            "IRT": "1,200,000",
        }
        sources = {
            currency: f"https://rates.example/{currency.lower()}"
            for currency in rates
        }
        return {
            "status": "completed",
            "steps": [
                {"type": "google_search_call", "arguments": {"queries": ["USD exchange rates"]}},
                {
                    "type": "model_output",
                    "content": [{
                        "type": "text",
                        "text": json.dumps({"rates": rates, "sources": sources}),
                        "annotations": [
                            {"type": "url_citation", "url": url}
                            for url in sources.values()
                        ],
                    }],
                },
            ],
        }

    def test_gemini_search_returns_cited_rates_and_caches_them(self):
        payload = self._provider_payload()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch(
                "store.currency.urlopen",
                return_value=BytesIO(json.dumps(payload).encode()),
            ) as mocked:
                rates, status = get_usd_exchange_rates()
                cached_rates, cached_status = get_usd_exchange_rates()

        self.assertEqual(status, "online")
        self.assertEqual(cached_status, "online")
        self.assertEqual(rates["rates"]["EUR"], Decimal("0.92"))
        self.assertEqual(rates["rates"]["IRT"], Decimal("1200000"))
        self.assertEqual(
            rates["source_urls"]["IRT"],
            "https://rates.example/irt",
        )
        self.assertLessEqual(rates["updated_at"], datetime.now(timezone.utc))
        self.assertEqual(cached_rates, rates)
        mocked.assert_called_once()
        request = mocked.call_args.args[0]
        request_payload = json.loads(request.data.decode("utf-8"))
        self.assertIn("generativelanguage.googleapis.com/v1beta/interactions", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "test-key")
        self.assertNotIn("test-key", request.full_url)
        self.assertEqual(request_payload["model"], "gemini-3.5-flash-lite")
        self.assertEqual(request_payload["tools"], [{"type": "google_search"}])
        self.assertFalse(request_payload["store"])
        self.assertIn("Tehran open-market", request_payload["input"])

    def test_provider_failure_does_not_show_approximate_rates(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch("store.currency.urlopen", side_effect=URLError("offline")):
                rates, status = get_usd_exchange_rates()
                retry_rates, retry_status = get_usd_exchange_rates()

        self.assertEqual(status, "unavailable")
        self.assertEqual(retry_status, "unavailable")
        self.assertEqual(rates["rates"], {})
        self.assertEqual(retry_rates, rates)

    def test_uncited_estimates_are_accepted_without_source_links(self):
        payload = self._provider_payload()
        result = json.loads(payload["steps"][1]["content"][0]["text"])
        result.pop("sources")
        payload["steps"][1]["content"][0]["text"] = json.dumps(result)
        payload["steps"][1]["content"][0].pop("annotations")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch(
                "store.currency.urlopen",
                return_value=BytesIO(json.dumps(payload).encode()),
            ):
                rates, status = get_usd_exchange_rates()

        self.assertEqual(status, "online")
        self.assertEqual(rates["rates"]["IRT"], Decimal("1200000"))
        self.assertEqual(rates["source_urls"], {})

    def test_fenced_json_with_unexpected_sources_shape_keeps_estimated_rates(self):
        payload = self._provider_payload()
        result = json.loads(payload["steps"][1]["content"][0]["text"])
        result["sources"] = []
        part = payload["steps"][1]["content"][0]
        part["text"] = f"```json\n{json.dumps(result)}\n```"
        part.pop("annotations")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch(
                "store.currency.urlopen",
                return_value=BytesIO(json.dumps(payload).encode()),
            ):
                rates, status = get_usd_exchange_rates()

        self.assertEqual(status, "online")
        self.assertEqual(rates["rates"]["EUR"], Decimal("0.92"))
        self.assertEqual(rates["rates"]["IRT"], Decimal("1200000"))
        self.assertEqual(rates["source_urls"], {})

    def test_partial_provider_rates_log_missing_currency_codes(self):
        payload = self._provider_payload()
        result = json.loads(payload["steps"][1]["content"][0]["text"])
        result["rates"].pop("IRT")
        payload["steps"][1]["content"][0]["text"] = json.dumps(result)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch(
                "store.currency.urlopen",
                return_value=BytesIO(json.dumps(payload).encode()),
            ):
                with self.assertLogs("store.currency", level="WARNING") as logged:
                    rates, status = get_usd_exchange_rates()

        self.assertEqual(status, "online")
        self.assertNotIn("IRT", rates["rates"])
        self.assertIn("missing: IRT", logged.output[0])

    def test_missing_gemini_key_does_not_call_the_api(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            with self.assertLogs("store.currency", level="WARNING") as logged:
                with patch("store.currency.urlopen") as mocked:
                    rates, status = get_usd_exchange_rates()

        self.assertEqual(status, "unavailable")
        self.assertEqual(rates["rates"], {})
        mocked.assert_not_called()
        self.assertIn("GEMINI_API_KEY", logged.output[0])

    def test_provider_failure_uses_last_successful_rates(self):
        payload = self._provider_payload()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch("store.currency.urlopen", return_value=BytesIO(json.dumps(payload).encode())):
                rates, status = get_usd_exchange_rates()
        cache.delete(RATE_CACHE_KEY)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch("store.currency.urlopen", side_effect=URLError("offline")):
                stale_rates, stale_status = get_usd_exchange_rates()

        self.assertEqual(status, "online")
        self.assertEqual(stale_status, "stale")
        self.assertEqual(stale_rates, rates)

class MarketplaceFlowTests(TestCase):
    def setUp(self):
        gemini_key_patch = patch.dict(os.environ, {"GEMINI_API_KEY": ""})
        gemini_key_patch.start()
        self.addCleanup(gemini_key_patch.stop)
        cache.set(
            RATE_CACHE_KEY,
            {
                "rates": {
                    "USD": Decimal("1"),
                    "EUR": Decimal("0.95"),
                    "JPY": Decimal("150"),
                    "CNY": Decimal("7.1"),
                    "RUB": Decimal("90"),
                    "IRT": Decimal("700000"),
                },
                "source_urls": {
                    "EUR": "https://rates.example/eur",
                    "JPY": "https://rates.example/jpy",
                    "CNY": "https://rates.example/cny",
                    "RUB": "https://rates.example/rub",
                    "IRT": "https://rates.example/irt",
                },
                "updated_at": datetime.now(timezone.utc),
            },
            3600,
        )
        self.category = Category.objects.create(name="Home", slug="home")
        self.seller = User.objects.create_user(
            username="maker",
            password="secure-pass-123",
            role=User.Role.SELLER,
            seller_verified=True,
        )
        SellerProfile.objects.create(
            user=self.seller,
            payout_method=SellerProfile.PayoutMethod.BANK_CARD,
            card_last_four="1234",
        )
        self.product = Product.objects.create(
            seller=self.seller,
            category=self.category,
            name="Ceramic cup",
            description="A handmade cup.",
            price="20.00",
            stock=3,
        )

    def test_home_showcases_an_image_backed_product(self):
        self.product.image = "https://example.com/cup.jpg"
        self.product.save(update_fields=["image"])
        Product.objects.create(
            seller=self.seller,
            category=self.category,
            name="New text-only listing",
            description="A newer item without a photo.",
            price="15.00",
            stock=1,
        )

        response = self.client.get(reverse("home"))

        self.assertEqual(response.context["showcase_product"], self.product)

    def test_only_verified_sellers_can_open_listing_form(self):
        unverified = User.objects.create_user(
            username="waiting",
            password="secure-pass-123",
            role=User.Role.SELLER,
        )
        self.client.force_login(unverified)

        response = self.client.get(reverse("upload_product"))

        self.assertRedirects(response, reverse("home"))
        self.assertEqual(Product.objects.count(), 1)

    def test_seller_status_changes_control_existing_product_visibility_and_cart_access(self):
        self.seller.seller_status = User.SellerStatus.PENDING
        self.seller.save(update_fields=["seller_status"])

        response = self.client.get(self.product.get_absolute_url())
        self.assertEqual(response.status_code, 404)
        response = self.client.get(reverse("products"))
        self.assertNotContains(response, self.product.name)
        response = self.client.post(reverse("add_to_cart", args=[self.product.pk]))
        self.assertEqual(response.status_code, 404)

        self.seller.seller_status = User.SellerStatus.APPROVED
        self.seller.save(update_fields=["seller_status"])

        response = self.client.get(self.product.get_absolute_url())
        self.assertEqual(response.status_code, 200)

    def test_seller_signup_collects_only_masked_card_data_and_wallet_address(self):
        response = self.client.post(reverse("signup"), {
            "username": "new-maker",
            "email": "maker@example.com",
            "phone": "",
            "role": User.Role.SELLER,
            "payout_method": SellerProfile.PayoutMethod.BOTH,
            "card_last_four": "4242",
            "wallet_address": "public-wallet-address",
            "password1": "A-Long-Unique-Passphrase-827!",
            "password2": "A-Long-Unique-Passphrase-827!",
        })

        self.assertRedirects(response, reverse("seller_dashboard"))
        profile = SellerProfile.objects.get(user__username="new-maker")
        self.assertEqual(profile.card_last_four, "4242")
        self.assertEqual(profile.wallet_address, "public-wallet-address")
        self.assertEqual(profile.user.seller_status, User.SellerStatus.PENDING)
        self.assertFalse(profile.user.seller_verified)
        self.assertFalse(profile.user.can_sell)

    def test_seller_signup_requires_a_valid_payout_destination(self):
        response = self.client.post(reverse("signup"), {
            "username": "incomplete-maker",
            "email": "incomplete@example.com",
            "role": User.Role.SELLER,
            "payout_method": SellerProfile.PayoutMethod.BANK_CARD,
            "card_last_four": "12",
            "wallet_address": "",
            "password1": "A-Long-Unique-Passphrase-827!",
            "password2": "A-Long-Unique-Passphrase-827!",
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="incomplete-maker").exists())

    def test_seller_dashboard_and_product_edit_are_owner_scoped(self):
        self.client.force_login(self.seller)
        response = self.client.get(reverse("seller_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ceramic cup")

        other_seller = User.objects.create_user(
            username="another-maker",
            password="secure-pass-123",
            role=User.Role.SELLER,
            seller_verified=True,
        )
        SellerProfile.objects.create(
            user=other_seller,
            payout_method=SellerProfile.PayoutMethod.WALLET,
            wallet_address="other-public-wallet",
        )
        other_product = Product.objects.create(
            seller=other_seller,
            category=self.category,
            name="Other product",
            description="Not yours.",
            price="12.00",
        )

        response = self.client.get(reverse("edit_product", args=[other_product.pk]))

        self.assertEqual(response.status_code, 404)

    def test_seller_can_remove_owned_product_without_deleting_order_history(self):
        buyer = User.objects.create_user(username="history-buyer", password="secure-pass-123")
        order = Order.objects.create(buyer=buyer, total="20.00")
        OrderItem.objects.create(order=order, product=self.product, quantity=1, unit_price="20.00")
        self.client.post(reverse("add_to_cart", args=[self.product.pk]))
        self.seller.seller_status = User.SellerStatus.REJECTED
        self.seller.save(update_fields=["seller_status"])
        self.client.force_login(self.seller)
        delete_url = reverse("delete_product", args=[self.product.pk])

        response = self.client.get(delete_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.product.name)
        response = self.client.post(delete_url)

        self.assertRedirects(response, reverse("seller_dashboard"))
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_deleted)
        self.assertFalse(self.product.is_active)
        self.assertTrue(Order.objects.filter(items__product=self.product).exists())
        self.assertNotContains(self.client.get(reverse("cart")), self.product.name)
        self.assertEqual(self.client.get(self.product.get_absolute_url()).status_code, 404)

    def test_seller_cannot_remove_another_sellers_product(self):
        other_seller = User.objects.create_user(
            username="delete-other-maker",
            password="secure-pass-123",
            role=User.Role.SELLER,
        )
        self.client.force_login(other_seller)

        response = self.client.post(reverse("delete_product", args=[self.product.pk]))

        self.assertEqual(response.status_code, 404)
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_deleted)

    def test_seller_product_form_no_longer_requests_manual_translations(self):
        self.client.force_login(self.seller)
        response = self.client.get(reverse("upload_product"))
        self.assertNotContains(response, "translations-TOTAL_FORMS")
        response = self.client.post(reverse("upload_product"), {
            "name": "A cup",
            "category": self.category.pk,
            "description": "A cup made for everyday use.",
            "price": "12.50",
            "discount_percent": "0",
            "stock": "2",
        })

        self.assertEqual(response.status_code, 302)
        product = Product.objects.get(name="A cup")
        self.assertFalse(ProductTranslation.objects.filter(product=product).exists())

    def test_product_details_use_cached_automatic_translation_for_selected_language(self):
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": self.product.get_absolute_url(),
        })
        payload = {
            "status": "completed",
            "steps": [
                {
                    "type": "model_output",
                    "content": [{
                        "type": "text",
                        "text": json.dumps({
                            "translations": [
                                "فنجان سرامیکی",
                                "یک فنجان دست‌ساز.",
                            ],
                        }),
                    }],
                },
            ],
        }
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch(
                "store.product_translation.urlopen",
                return_value=BytesIO(json.dumps(payload).encode()),
            ) as mocked:
                response = self.client.get(self.product.get_absolute_url())
                cached_response = self.client.get(self.product.get_absolute_url())

        self.assertContains(response, "فنجان سرامیکی")
        self.assertContains(response, "یک فنجان دست‌ساز.")
        self.assertContains(cached_response, "فنجان سرامیکی")
        translation = ProductTranslation.objects.get(product=self.product, language="fa")
        self.assertEqual(translation.source_hash, self.product.translation_source_hash)
        self.assertEqual(mocked.call_count, 1)
        request = mocked.call_args.args[0]
        request_payload = json.loads(request.data.decode())
        self.assertEqual(request.get_header("X-goog-api-key"), "test-key")
        self.assertNotIn("test-key", request.full_url)
        self.assertEqual(request_payload["model"], "gemini-3.5-flash-lite")
        self.assertEqual(request_payload["response_format"]["mime_type"], "application/json")
        self.assertIn("Persian", request_payload["input"])
        self.assertIn("Ceramic cup", request_payload["input"])
        self.assertIn("A handmade cup.", request_payload["input"])
        self.assertIn("Detect each source language automatically", request_payload["input"])

    def test_missing_translation_key_discloses_original_language_fallback(self):
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": self.product.get_absolute_url(),
        })
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            response = self.client.get(self.product.get_absolute_url())

        self.assertContains(response, self.product.name)
        self.assertContains(response, "Automatic translation is unavailable")
        self.assertTrue(response.context["product_translation_unavailable"])
        self.assertFalse(ProductTranslation.objects.filter(product=self.product, language="fa").exists())

    def test_invalid_gemini_response_discloses_original_language_fallback(self):
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": self.product.get_absolute_url(),
        })
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch(
                "store.product_translation.urlopen",
                return_value=BytesIO(b'{"status":"completed","steps":null}'),
            ):
                response = self.client.get(self.product.get_absolute_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.product.name)
        self.assertContains(response, "Automatic translation is unavailable")
        self.assertFalse(ProductTranslation.objects.filter(product=self.product, language="fa").exists())

    def test_editing_product_text_invalidates_cached_translations(self):
        translation = ProductTranslation.objects.create(
            product=self.product,
            language="fa",
            name="فنجان",
            description="توضیح قبلی",
            source_hash=self.product.translation_source_hash,
        )
        self.client.force_login(self.seller)
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": reverse("edit_product", args=[self.product.pk]),
        })
        response = self.client.post(reverse("edit_product", args=[self.product.pk]), {
            "name": "فنجان جدید",
            "category": self.category.pk,
            "description": "توضیح جدید",
            "price": "20.00",
            "discount_percent": "0",
            "stock": "3",
        })

        self.assertEqual(response.status_code, 302)
        self.product.refresh_from_db()
        translation.refresh_from_db()
        self.assertEqual(self.product.source_language, "fa")
        self.assertEqual(self.product.name, "فنجان جدید")
        self.assertEqual(self.product.description, "توضیح جدید")
        self.assertEqual(self.product.localized_value("name", "fa"), "فنجان جدید")
        self.assertNotEqual(translation.source_hash, self.product.translation_source_hash)

    def test_changing_verified_seller_payout_resets_verification(self):
        self.client.force_login(self.seller)

        response = self.client.post(reverse("update_seller_payout"), {
            "payout_method": SellerProfile.PayoutMethod.BOTH,
            "card_last_four": "5678",
            "wallet_address": "updated-public-wallet",
        })

        self.assertRedirects(response, reverse("seller_dashboard"))
        self.seller.refresh_from_db()
        self.assertFalse(self.seller.seller_verified)
        self.assertFalse(self.seller.can_sell)
        profile = self.seller.seller_profile
        self.assertEqual(profile.card_last_four, "5678")
        self.assertEqual(profile.wallet_address, "updated-public-wallet")

    def test_rejected_seller_returns_to_review_queue_after_updating_payout(self):
        self.seller.seller_status = User.SellerStatus.REJECTED
        self.seller.save(update_fields=["seller_status"])
        self.client.force_login(self.seller)

        response = self.client.post(reverse("update_seller_payout"), {
            "payout_method": SellerProfile.PayoutMethod.BANK_CARD,
            "card_last_four": "5678",
            "wallet_address": "",
        })

        self.assertRedirects(response, reverse("seller_dashboard"))
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.seller_status, User.SellerStatus.PENDING)

    def test_buyer_cannot_access_seller_dashboard(self):
        buyer = User.objects.create_user(username="ordinary-buyer", password="secure-pass-123")
        self.client.force_login(buyer)

        response = self.client.get(reverse("seller_dashboard"))

        self.assertRedirects(response, reverse("home"))

    def test_simulated_checkout_creates_order_and_decrements_stock(self):
        buyer = User.objects.create_user(username="buyer", password="secure-pass-123")
        self.client.force_login(buyer)
        self.client.post(reverse("add_to_cart", args=[self.product.pk]))

        response = self.client.post(reverse("checkout"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No payment was taken")
        self.assertEqual(Order.objects.get().total, Decimal("20.00"))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 2)
        self.assertEqual(self.client.session["cart"], {})

    def test_language_selection_sets_local_currency(self):
        response = self.client.post(reverse("set_language"), {
            "language": "de",
            "next": reverse("products"),
        })

        self.assertRedirects(response, reverse("products"))
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "de")
        response = self.client.get(reverse("products"))
        self.assertEqual(response.context["currency_code"], "EUR")
        self.assertEqual(response.context["currency_rate"], Decimal("0.95"))
        self.assertEqual(response.context["currency_rate_status"], "online")
        self.assertContains(response, 'class="local-price"')
        self.assertContains(response, "Rates retrieved")
        self.assertContains(response, "rates.example/eur")
        self.assertEqual(response.context["site_language"], "de")
        self.assertEqual(response.wsgi_request.LANGUAGE_CODE, "de")

    def test_unavailable_gemini_rate_does_not_render_a_local_currency_conversion(self):
        self.client.post(reverse("set_language"), {
            "language": "de",
            "next": reverse("products"),
        })
        unavailable_rates = {"rates": {}, "source_urls": {}, "updated_at": None}
        with patch(
            "store.context_processors.get_usd_exchange_rates",
            return_value=(unavailable_rates, "unavailable"),
        ):
            response = self.client.get(reverse("products"))

        self.assertEqual(response.context["currency_rate_status"], "unavailable")
        self.assertContains(response, "$20.00")
        self.assertNotContains(response, 'class="local-price"')

    def test_every_supported_language_sets_its_locale_and_currency(self):
        for language, (currency_code, _) in CURRENCIES.items():
            with self.subTest(language=language):
                self.client.post(reverse("set_language"), {
                    "language": language,
                    "next": reverse("home"),
                })
                response = self.client.get(reverse("home"))

                self.assertEqual(response.context["site_language"], language)
                self.assertEqual(response.context["currency_code"], currency_code)
                self.assertEqual(response.wsgi_request.LANGUAGE_CODE, language)

    def test_persian_uses_gemini_open_market_rate_and_displays_toman(self):
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": reverse("products"),
        })
        response = self.client.get(reverse("products"))

        self.assertEqual(response.context["currency_code"], "IRT")
        self.assertEqual(response.context["currency_display_code"], "تومان")
        self.assertEqual(response.context["currency_rate"], Decimal("700000"))
        self.assertTrue(response.context["currency_conversion_available"])
        self.assertContains(response, "rates.example/irt")
        self.assertContains(response, "currency_note")
        self.assertContains(response, "تومان")

    def test_persian_conversion_is_hidden_when_gemini_rate_is_unavailable(self):
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": reverse("products"),
        })
        with patch(
            "store.context_processors.get_usd_exchange_rates",
            return_value=({"rates": {}, "source_urls": {}, "updated_at": None}, "unavailable"),
        ):
            response = self.client.get(reverse("products"))

        self.assertEqual(response.context["currency_rate_status"], "unavailable")
        self.assertContains(response, "$20.00")
        self.assertNotContains(response, 'class="local-price"')

    def test_language_selection_rejects_external_redirects(self):
        response = self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": "https://example.com/",
        })

        self.assertRedirects(response, reverse("home"))
        self.assertEqual(
            response.cookies[settings.LANGUAGE_COOKIE_NAME].value,
            "fa",
        )

    def test_unsupported_language_is_rejected(self):
        response = self.client.post(reverse("set_language"), {"language": "xx"})

        self.assertEqual(response.status_code, 400)

    def test_verified_seller_can_publish_uploaded_product_photo(self):
        image_buffer = BytesIO()
        Image.new("RGB", (2, 2), color="teal").save(image_buffer, format="PNG")
        image_buffer.seek(0)
        upload = SimpleUploadedFile("cup.png", image_buffer.read(), content_type="image/png")
        self.client.force_login(self.seller)

        with TemporaryDirectory() as media_root:
            with self.settings(MEDIA_ROOT=media_root):
                post_data = {
                    "name": "Blue cup",
                    "category": self.category.pk,
                    "description": "A small blue cup.",
                    "price": "12.50",
                    "discount_percent": "0",
                    "stock": "2",
                    "image_file": upload,
                }
                response = self.client.post(reverse("upload_product"), post_data)

                self.assertEqual(response.status_code, 302)
                product = Product.objects.get(name="Blue cup")
                self.assertTrue(product.image_file.storage.exists(product.image_file.name))

    def test_admin_dashboard_uses_marketplace_branding_and_language_menu(self):
        admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="secure-pass-123",
        )
        self.client.force_login(admin)

        response = self.client.get(reverse("admin:index"))

        self.assertContains(response, "morrow")
        self.assertContains(response, 'name="language"')
        response = self.client.get(reverse("admin:store_user_changelist"))
        self.assertContains(response, reverse("admin:store_user_seller_review"))

    def test_admin_seller_review_separates_three_lists_and_updates_status(self):
        admin = User.objects.create_superuser(
            username="review-admin",
            email="review-admin@example.com",
            password="secure-pass-123",
        )
        pending = User.objects.create_user(
            username="pending-maker",
            password="secure-pass-123",
            role=User.Role.SELLER,
        )
        SellerProfile.objects.create(
            user=pending,
            payout_method=SellerProfile.PayoutMethod.WALLET,
            wallet_address="pending-public-wallet",
        )
        self.client.force_login(admin)

        review_url = reverse("admin:store_user_seller_review")
        response = self.client.get(review_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["approved_count"], 1)
        self.assertEqual(response.context["pending_count"], 1)
        self.assertEqual(response.context["rejected_count"], 0)
        self.assertContains(response, "maker")
        self.assertContains(response, "pending-maker")
        self.assertContains(response, 'value="approve"')
        self.assertContains(response, 'value="reject"')
        self.assertContains(response, 'value="pending"')
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": review_url,
        })
        response = self.client.get(review_url)
        self.assertContains(response, "فروشندگان تأییدشده")
        self.assertContains(response, "فروشندگان در انتظار تأیید")
        self.assertContains(response, "فروشندگان ردشده")

        response = self.client.post(review_url, {"user_id": pending.pk, "action": "reject"})

        self.assertRedirects(response, review_url)
        pending.refresh_from_db()
        self.assertEqual(pending.seller_status, User.SellerStatus.REJECTED)
        self.assertFalse(pending.can_sell)
        response = self.client.get(review_url)
        self.assertEqual(response.context["approved_count"], 1)
        self.assertEqual(response.context["pending_count"], 0)
        self.assertEqual(response.context["rejected_count"], 1)
        self.assertContains(response, "pending-maker")

        response = self.client.post(review_url, {"user_id": pending.pk, "action": "pending"})

        self.assertRedirects(response, review_url)
        pending.refresh_from_db()
        self.assertEqual(pending.seller_status, User.SellerStatus.PENDING)

        response = self.client.post(review_url, {"user_id": pending.pk, "action": "approve"})

        self.assertRedirects(response, review_url)
        pending.refresh_from_db()
        self.assertEqual(pending.seller_status, User.SellerStatus.APPROVED)
        self.assertTrue(pending.can_sell)

    def test_admin_cannot_approve_seller_without_complete_payout_profile(self):
        admin = User.objects.create_superuser(
            username="profile-admin",
            email="profile-admin@example.com",
            password="secure-pass-123",
        )
        pending = User.objects.create_user(
            username="incomplete-maker",
            password="secure-pass-123",
            role=User.Role.SELLER,
        )
        self.client.force_login(admin)
        review_url = reverse("admin:store_user_seller_review")

        response = self.client.post(review_url, {"user_id": pending.pk, "action": "approve"})

        self.assertRedirects(response, review_url)
        pending.refresh_from_db()
        self.assertEqual(pending.seller_status, User.SellerStatus.PENDING)
        self.assertFalse(pending.can_sell)

    def test_admin_login_keeps_language_menu_visible(self):
        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": reverse("admin:login"),
        })
        response = self.client.get(reverse("admin:login"))

        self.assertContains(response, 'name="language"')
        self.assertContains(response, "نام کاربری:")

    def test_admin_language_switch_updates_django_locale(self):
        admin = User.objects.create_superuser(
            username="language-admin",
            email="language-admin@example.com",
            password="secure-pass-123",
        )
        self.client.force_login(admin)

        self.client.post(reverse("set_language"), {
            "language": "fa",
            "next": reverse("admin:index"),
        })
        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.wsgi_request.LANGUAGE_CODE, "fa")
        self.assertContains(response, 'name="language"')
        self.assertContains(response, "مدیریت فروشگاه")
        self.assertContains(response, "محصولات")
        self.assertContains(response, "پروفایل‌های فروشندگان")
