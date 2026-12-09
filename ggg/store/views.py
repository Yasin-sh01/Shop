from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import ProductForm, SellerProfileForm, SignUpForm
from .models import Category, Order, OrderItem, Product, SellerProfile, User
from .product_translation import prepare_product_translations


def _available_products():
    complete_payout_profile = (
        Q(
            seller__seller_profile__payout_method=SellerProfile.PayoutMethod.BANK_CARD,
            seller__seller_profile__card_last_four__gt="",
        )
        | Q(
            seller__seller_profile__payout_method=SellerProfile.PayoutMethod.WALLET,
            seller__seller_profile__wallet_address__gt="",
        )
        | Q(
            seller__seller_profile__payout_method=SellerProfile.PayoutMethod.BOTH,
            seller__seller_profile__card_last_four__gt="",
            seller__seller_profile__wallet_address__gt="",
        )
    )
    return Product.objects.filter(
        is_active=True,
        is_deleted=False,
        seller__role=User.Role.SELLER,
        seller__seller_status=User.SellerStatus.APPROVED,
    ).filter(complete_payout_profile)


class MarketplaceLoginView(LoginView):
    template_name = "store/login.html"

    def get_success_url(self):
        redirect_to = self.get_redirect_url()
        if redirect_to:
            return redirect_to
        if self.request.user.role == User.Role.SELLER:
            return reverse("seller_dashboard")
        return reverse("home")


def _prepare_product_translations(request, products):
    language = request.session.get("site_language", "en")
    if not prepare_product_translations(products, language):
        request.product_translation_unavailable = True


def home(request):
    available_products = _available_products()
    featured_products = list(
        available_products.filter(discount_percent__gt=0).prefetch_related("translations")[:4]
    )
    latest_products = list(available_products.prefetch_related("translations")[:8])
    showcase_product = (
        available_products
        .filter(Q(image_file__gt="") | Q(image__gt=""))
        .select_related("category", "seller")
        .prefetch_related("translations")
        .first()
    )
    if showcase_product is None:
        showcase_product = (
            featured_products[0] if featured_products
            else latest_products[0] if latest_products
            else None
        )
    _prepare_product_translations(request, featured_products + latest_products + ([showcase_product] if showcase_product else []))
    return render(request, "store/home.html", {
        "categories": Category.objects.all(),
        "featured_products": featured_products,
        "latest_products": latest_products,
        "showcase_product": showcase_product,
    })


def products(request):
    items = _available_products().select_related("category", "seller").prefetch_related("translations")
    category = request.GET.get("category", "")
    query = request.GET.get("q", "").strip()
    if category:
        items = items.filter(category__slug=category)
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(translations__name__icontains=query)
            | Q(translations__description__icontains=query)
        ).distinct()
    page_obj = Paginator(items, 12).get_page(request.GET.get("page"))
    page_obj.object_list = list(page_obj.object_list)
    _prepare_product_translations(request, page_obj.object_list)
    return render(request, "store/products.html", {
        "page_obj": page_obj,
        "categories": Category.objects.all(),
        "active_category": category,
        "query": query,
    })


def featured(request):
    items = (
        _available_products().filter(discount_percent__gt=0)
        .select_related("category")
        .prefetch_related("translations")
    )
    page_obj = Paginator(items, 12).get_page(request.GET.get("page"))
    page_obj.object_list = list(page_obj.object_list)
    _prepare_product_translations(request, page_obj.object_list)
    return render(request, "store/products.html", {
        "page_obj": page_obj,
        "categories": Category.objects.all(),
        "featured_page": True,
    })


def product_detail(request, pk):
    item = get_object_or_404(
        _available_products().select_related("category", "seller").prefetch_related("translations"),
        pk=pk,
        is_active=True,
    )
    _prepare_product_translations(request, [item])
    return render(request, "store/product_detail.html", {"item": item})


def about(request):
    return render(request, "store/about.html")


def signup(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
        login(request, user)
        if user.role == User.Role.SELLER:
            messages.info(request, "Your seller account is awaiting admin verification before you can list products.")
            return redirect("seller_dashboard")
        return redirect("home")
    return render(request, "store/signup.html", {"form": form})


@login_required
def upload_product(request):
    if not request.user.can_sell:
        messages.error(request, "Product listing is available to verified sellers only.")
        return redirect("home")
    form = ProductForm(request.POST or None, request.FILES or None)
    language = request.session.get("site_language", "en")
    if request.method == "POST" and form.is_valid():
        product = form.save(commit=False)
        product.seller = request.user
        product.source_language = language
        product.save()
        messages.success(request, "Your product has been published.")
        return redirect(product.get_absolute_url())
    return render(request, "store/product_form.html", {"form": form})


@login_required
def seller_dashboard(request):
    if request.user.role != User.Role.SELLER:
        messages.error(request, "Seller accounts only.")
        return redirect("home")
    profile, _ = SellerProfile.objects.get_or_create(
        user=request.user,
        defaults={"payout_method": SellerProfile.PayoutMethod.BANK_CARD},
    )
    orders = list(
        OrderItem.objects.filter(product__seller=request.user)
        .select_related("order", "order__buyer", "product")
        .prefetch_related("product__translations")
        .order_by("-order__created_at")[:20]
    )
    seller_products = list(
        request.user.products.filter(is_deleted=False)
        .select_related("category")
        .prefetch_related("translations")
    )
    _prepare_product_translations(
        request,
        seller_products + [row.product for row in orders],
    )
    return render(request, "store/seller_dashboard.html", {
        "seller_products": seller_products,
        "seller_orders": orders,
        "seller_profile": profile,
        "payout_form": SellerProfileForm(instance=profile),
    })


@login_required
@require_POST
def update_seller_payout(request):
    if request.user.role != User.Role.SELLER:
        messages.error(request, "Seller accounts only.")
        return redirect("home")
    profile, _ = SellerProfile.objects.get_or_create(
        user=request.user,
        defaults={"payout_method": SellerProfile.PayoutMethod.BANK_CARD},
    )
    form = SellerProfileForm(request.POST, instance=profile)
    if form.is_valid():
        changed = form.has_changed()
        form.save()
        if changed and request.user.seller_status != User.SellerStatus.PENDING:
            request.user.seller_status = User.SellerStatus.PENDING
            request.user.save(update_fields=["seller_status"])
            messages.info(request, "Your payout details changed. An administrator must verify your seller account again.")
        else:
            messages.success(request, "Your payout details have been saved.")
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    return redirect("seller_dashboard")


@login_required
def edit_product(request, pk):
    if not request.user.can_sell:
        messages.error(request, "Only verified sellers can manage product listings.")
        return redirect("seller_dashboard" if request.user.role == User.Role.SELLER else "home")
    product = get_object_or_404(Product, pk=pk, seller=request.user)
    language = request.session.get("site_language", "en")
    form = ProductForm(request.POST or None, request.FILES or None, instance=product)
    if request.method == "POST" and form.is_valid():
        product = form.save(commit=False)
        product.source_language = language
        product.save()
        messages.success(request, "Your product has been updated.")
        return redirect("seller_dashboard")
    return render(request, "store/product_form.html", {
        "form": form,
        "editing_product": product,
    })


@login_required
def delete_product(request, pk):
    if request.user.role != User.Role.SELLER:
        messages.error(request, "Seller accounts only.")
        return redirect("home")
    product = get_object_or_404(Product, pk=pk, seller=request.user, is_deleted=False)
    _prepare_product_translations(request, [product])
    if request.method == "POST":
        product.is_deleted = True
        product.is_active = False
        product.save(update_fields=["is_deleted", "is_active"])
        messages.success(request, "Your product has been removed from the shop.")
        return redirect("seller_dashboard")
    if request.method != "GET":
        return HttpResponseBadRequest("Unsupported method")
    return render(request, "store/product_confirm_delete.html", {"product": product})


def _cart_items(request):
    cart_data = request.session.get("cart", {})
    ids = [int(pk) for pk in cart_data if str(pk).isdigit()]
    products_by_id = list(
        _available_products().filter(pk__in=ids)
        .select_related("category")
        .prefetch_related("translations")
    )
    _prepare_product_translations(request, products_by_id)
    items = []
    for product in products_by_id:
        quantity = max(1, int(cart_data.get(str(product.pk), 1)))
        items.append({"product": product, "quantity": quantity, "line_total": product.current_price * quantity})
    return items


def cart(request):
    items = _cart_items(request)
    return render(request, "store/cart.html", {
        "items": items,
        "total": sum((row["line_total"] for row in items), Decimal("0.00")),
    })


@require_POST
def add_to_cart(request, pk):
    product = get_object_or_404(_available_products(), pk=pk)
    cart_data = request.session.get("cart", {})
    current_quantity = int(cart_data.get(str(pk), 0))
    if current_quantity >= product.stock:
        messages.warning(request, "This item is at the available stock limit.")
    else:
        cart_data[str(pk)] = current_quantity + 1
        request.session["cart"] = cart_data
        messages.success(request, "Added to your cart.")
    return redirect(request.POST.get("next") or "cart")


@require_POST
def remove_from_cart(request, pk):
    cart_data = request.session.get("cart", {})
    cart_data.pop(str(pk), None)
    request.session["cart"] = cart_data
    return redirect("cart")


@login_required
@require_POST
def checkout(request):
    items = _cart_items(request)
    if not items:
        messages.error(request, "Your cart is empty.")
        return redirect("cart")
    if any(row["quantity"] > row["product"].stock for row in items):
        messages.error(request, "Some items no longer have enough stock. Please review your cart.")
        return redirect("cart")
    with transaction.atomic():
        product_ids = [row["product"].pk for row in items]
        locked_products = {
            product.pk: product
            for product in _available_products().select_for_update().filter(pk__in=product_ids)
        }
        for row in items:
            product = locked_products.get(row["product"].pk)
            if product is None or row["quantity"] > product.stock:
                messages.error(request, f"Not enough stock for {row['product'].name}.")
                return redirect("cart")
            row["product"] = product
            row["line_total"] = product.current_price * row["quantity"]
        total = sum((row["line_total"] for row in items), Decimal("0.00"))
        order = Order.objects.create(buyer=request.user, total=total)
        for row in items:
            product = row["product"]
            OrderItem.objects.create(
                order=order,
                product=product,
                quantity=row["quantity"],
                unit_price=product.current_price,
            )
            product.stock -= row["quantity"]
            product.save(update_fields=["stock"])
    request.session["cart"] = {}
    return render(request, "store/checkout_success.html", {"order": order})


@require_POST
def set_language(request):
    language = request.POST.get("language", "en")
    if language not in dict(settings.LANGUAGES):
        return HttpResponseBadRequest("Unsupported language")
    request.session["site_language"] = language
    next_url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = ""
    response = redirect(next_url or "home")
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME,
        language,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        secure=request.is_secure(),
        httponly=False,
        samesite="Lax",
    )
    return response
