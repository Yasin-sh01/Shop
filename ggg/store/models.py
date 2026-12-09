import hashlib
from decimal import Decimal
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.urls import reverse

from .admin_i18n import admin_label as _


class User(AbstractUser):
    class Role(models.TextChoices):
        BUYER = "buyer", _("Buyer")
        SELLER = "seller", _("Seller")

    class SellerStatus(models.TextChoices):
        PENDING = "pending", _("Awaiting review")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")

    role = models.CharField(_("Account type"), max_length=10, choices=Role.choices, default=Role.BUYER)
    seller_status = models.CharField(
        _("Seller approval status"),
        max_length=10,
        choices=SellerStatus.choices,
        default=SellerStatus.PENDING,
    )
    phone = models.CharField(_("Phone number"), max_length=30, blank=True)

    @property
    def seller_verified(self):
        return self.seller_status == self.SellerStatus.APPROVED

    @seller_verified.setter
    def seller_verified(self, value):
        self.seller_status = self.SellerStatus.APPROVED if value else self.SellerStatus.PENDING

    @property
    def can_sell(self):
        if self.role != self.Role.SELLER or not self.seller_verified:
            return False
        try:
            return self.seller_profile.is_complete
        except SellerProfile.DoesNotExist:
            return False


class Category(models.Model):
    name = models.CharField(_("Name"), max_length=80, unique=True)
    slug = models.SlugField(_("URL slug"), unique=True)
    icon = models.CharField(_("Category icon"), max_length=12, default="✦")

    class Meta:
        ordering = ["name"]
        verbose_name = _("Category")
        verbose_name_plural = _("Categories")

    def __str__(self):
        return self.name


class Product(models.Model):
    seller = models.ForeignKey(User, verbose_name=_("Seller"), on_delete=models.CASCADE, related_name="products")
    category = models.ForeignKey(Category, verbose_name=_("Category"), on_delete=models.PROTECT, related_name="products")
    name = models.CharField(_("Product name"), max_length=140)
    description = models.TextField(_("Description"))
    source_language = models.CharField(_("Original language"), max_length=8, choices=settings.LANGUAGES, default="en")
    price = models.DecimalField(_("Price (USD)"), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    discount_percent = models.PositiveSmallIntegerField(
        _("Discount percent"),
        default=0, validators=[MinValueValidator(0), MaxValueValidator(90)]
    )
    image = models.URLField(_("Image URL"), blank=True, help_text=_("Paste a product image URL."))
    image_file = models.ImageField(_("Product image"), upload_to="products/", blank=True)
    stock = models.PositiveIntegerField(_("Stock"), default=1)
    is_active = models.BooleanField(_("Active"), default=True)
    is_deleted = models.BooleanField(_("Deleted by seller"), default=False)
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Product")
        verbose_name_plural = _("Products")

    @property
    def current_price(self):
        return Decimal(str(self.price)) * (100 - self.discount_percent) / 100

    @property
    def is_featured(self):
        return self.discount_percent > 0

    @property
    def translation_source_hash(self):
        source_text = f"{self.name}\0{self.description}".encode("utf-8")
        return hashlib.sha256(source_text).hexdigest()

    def localized_value(self, field, language):
        if field not in {"name", "description"}:
            raise ValueError(f"Unsupported localized product field: {field}")
        source_hash = self.translation_source_hash
        translations = getattr(self, "_prefetched_objects_cache", {}).get("translations")
        if translations is None:
            translation = self.translations.filter(language=language, source_hash=source_hash).first()
        else:
            translation = next(
                (
                    entry for entry in translations
                    if entry.language == language and entry.source_hash == source_hash
                ),
                None,
            )
        return getattr(translation, field) if translation and getattr(translation, field) else getattr(self, field)

    def get_absolute_url(self):
        return reverse("product_detail", args=[self.pk])

    def __str__(self):
        return self.name


class ProductTranslation(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="translations",
        verbose_name=_("Product"),
    )
    language = models.CharField(_("Language"), max_length=8, choices=settings.LANGUAGES)
    name = models.CharField(_("Translated product name"), max_length=500)
    description = models.TextField(_("Translated description"))
    source_hash = models.CharField(_("Source text checksum"), max_length=64, blank=True, default="")

    class Meta:
        ordering = ["language"]
        constraints = [
            models.UniqueConstraint(fields=("product", "language"), name="unique_product_translation_language"),
        ]
        verbose_name = _("Product translation")
        verbose_name_plural = _("Product translations")

    def __str__(self):
        return f"{self.product} ({self.language})"


class SellerProfile(models.Model):
    class PayoutMethod(models.TextChoices):
        BANK_CARD = "bank_card", _("Bank card (masked)")
        WALLET = "wallet", _("Wallet")
        BOTH = "both", _("Bank card and wallet")

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="seller_profile",
        verbose_name=_("Seller"),
    )
    payout_method = models.CharField(_("Payout method"), max_length=12, choices=PayoutMethod.choices)
    card_last_four = models.CharField(
        _("Card last four digits"),
        max_length=4,
        blank=True,
        validators=[RegexValidator(r"^\d{4}$", _("Enter only the last four digits."))],
        help_text=_("Only the last four digits are stored. Never enter a full card number."),
    )
    wallet_address = models.CharField(_("Public wallet address"), max_length=255, blank=True)
    updated_at = models.DateTimeField(_("Updated at"), auto_now=True)

    class Meta:
        verbose_name = _("Seller profile")
        verbose_name_plural = _("Seller profiles")

    @property
    def is_complete(self):
        if self.payout_method == self.PayoutMethod.BANK_CARD:
            return bool(self.card_last_four)
        if self.payout_method == self.PayoutMethod.WALLET:
            return bool(self.wallet_address)
        return bool(self.card_last_four and self.wallet_address)

    def clean(self):
        errors = {}
        if self.payout_method in {self.PayoutMethod.BANK_CARD, self.PayoutMethod.BOTH}:
            if not self.card_last_four:
                errors["card_last_four"] = _("Enter the last four digits of the payout card.")
        if self.payout_method in {self.PayoutMethod.WALLET, self.PayoutMethod.BOTH}:
            if not self.wallet_address:
                errors["wallet_address"] = _("Enter a public wallet address.")
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Seller profile — {self.user}"


class Order(models.Model):
    class Status(models.TextChoices):
        SIMULATED = "simulated", "Simulated payment"

    buyer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="orders", verbose_name=_("Buyer"))
    total = models.DecimalField(_("Order total"), max_digits=10, decimal_places=2)
    status = models.CharField(_("Payment status"), max_length=12, choices=Status.choices, default=Status.SIMULATED)
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Order")
        verbose_name_plural = _("Orders")

    def __str__(self):
        return f"Order #{self.pk} — {self.buyer}"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items", verbose_name=_("Order"))
    product = models.ForeignKey(Product, on_delete=models.PROTECT, verbose_name=_("Product"))
    quantity = models.PositiveIntegerField(_("Quantity"), default=1)
    unit_price = models.DecimalField(_("Unit price (USD)"), max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = _("Order item")
        verbose_name_plural = _("Order items")
