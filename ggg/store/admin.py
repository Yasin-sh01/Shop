from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse

from .admin_i18n import admin_label
from .models import Category, Order, OrderItem, Product, ProductTranslation, SellerProfile, User

admin.site.site_header = admin_label("Morrow site administration")


class SellerProfileInline(admin.StackedInline):
    model = SellerProfile
    extra = 0
    max_num = 1
    can_delete = False


@admin.register(User)
class MarketplaceUserAdmin(UserAdmin):
    change_list_template = "admin/store/user/change_list.html"
    fieldsets = UserAdmin.fieldsets + (
        ("Marketplace profile", {"fields": ("role", "seller_status", "phone")}),
    )
    list_display = ("username", "email", "role", "seller_status", "is_staff")
    list_filter = ("role", "seller_status", "is_staff")
    inlines = (SellerProfileInline,)

    def get_urls(self):
        custom_urls = [
            path(
                "seller-review/",
                self.admin_site.admin_view(self.seller_review_view),
                name="store_user_seller_review",
            ),
        ]
        return custom_urls + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context["seller_review_url"] = reverse("admin:store_user_seller_review")
        extra_context["seller_review_label"] = admin_label("Seller review")
        return super().changelist_view(request, extra_context=extra_context)

    def seller_review_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied

        if request.method == "POST":
            if not self.has_change_permission(request):
                raise PermissionDenied
            seller = get_object_or_404(
                User.objects.filter(role=User.Role.SELLER),
                pk=request.POST.get("user_id"),
            )
            action = request.POST.get("action")
            target_statuses = {
                "approve": User.SellerStatus.APPROVED,
                "reject": User.SellerStatus.REJECTED,
                "pending": User.SellerStatus.PENDING,
            }
            if action not in target_statuses:
                self.message_user(request, admin_label("Choose a valid seller review action."), level=messages.ERROR)
            elif action == "approve":
                try:
                    profile_complete = seller.seller_profile.is_complete
                except SellerProfile.DoesNotExist:
                    profile_complete = False
                if not profile_complete:
                    self.message_user(
                        request,
                        admin_label("A complete payout profile is required before approval."),
                        level=messages.ERROR,
                    )
                else:
                    seller.seller_status = target_statuses[action]
                    seller.save(update_fields=["seller_status"])
                    self.message_user(request, admin_label("Seller approved."), level=messages.SUCCESS)
            else:
                seller.seller_status = target_statuses[action]
                seller.save(update_fields=["seller_status"])
                message = "Seller rejected." if action == "reject" else "Seller set to pending review."
                self.message_user(request, admin_label(message), level=messages.SUCCESS)
            return HttpResponseRedirect(reverse("admin:store_user_seller_review"))

        sellers = User.objects.filter(role=User.Role.SELLER).select_related("seller_profile").order_by("username")
        approved_sellers = sellers.filter(seller_status=User.SellerStatus.APPROVED)
        pending_sellers = sellers.filter(seller_status=User.SellerStatus.PENDING)
        rejected_sellers = sellers.filter(seller_status=User.SellerStatus.REJECTED)
        context = {
            **self.admin_site.each_context(request),
            "title": admin_label("Seller review"),
            "review_title": admin_label("Seller review"),
            "approved_heading": admin_label("Approved sellers"),
            "pending_heading": admin_label("Pending sellers"),
            "rejected_heading": admin_label("Rejected sellers"),
            "approved_count": approved_sellers.count(),
            "pending_count": pending_sellers.count(),
            "rejected_count": rejected_sellers.count(),
            "approved_sellers": approved_sellers,
            "pending_sellers": pending_sellers,
            "rejected_sellers": rejected_sellers,
            "users_label": admin_label("Users"),
            "status_label": admin_label("Status"),
            "seller_label": admin_label("Seller"),
            "payout_label": admin_label("Payout details"),
            "approve_label": admin_label("Approve"),
            "reject_label": admin_label("Reject"),
            "keep_pending_label": admin_label("Keep pending"),
            "pending_label": admin_label("Awaiting review"),
            "approved_label": admin_label("Approved"),
            "rejected_label": admin_label("Rejected"),
            "no_sellers_label": admin_label("No sellers in this list."),
            "admin_home_label": admin_label("Admin home"),
        }
        return render(request, "admin/store/user/seller_review.html", context)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "seller", "category", "price", "discount_percent", "stock", "is_active", "is_deleted")
    list_filter = ("category", "is_active", "is_deleted")
    search_fields = ("name", "seller__username", "translations__name")


@admin.register(ProductTranslation)
class ProductTranslationAdmin(admin.ModelAdmin):
    list_display = ("product", "language", "name")
    list_filter = ("language",)
    search_fields = ("product__name", "name", "description")
    readonly_fields = ("product", "language", "name", "description", "source_hash")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request, obj)


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "payout_method", "card_last_four", "wallet_address", "updated_at")
    list_filter = ("payout_method",)
    search_fields = ("user__username", "user__email", "wallet_address")
    readonly_fields = ("updated_at",)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "icon")
    prepopulated_fields = {"slug": ("name",)}


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ("product", "quantity", "unit_price")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "buyer", "total", "status", "created_at")
    list_filter = ("status", "created_at")
    inlines = (OrderItemInline,)
    readonly_fields = ("buyer", "total", "status", "created_at")
