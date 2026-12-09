from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("products/", views.products, name="products"),
    path("products/<int:pk>/", views.product_detail, name="product_detail"),
    path("featured/", views.featured, name="featured"),
    path("about/", views.about, name="about"),
    path("signup/", views.signup, name="signup"),
    path("login/", views.MarketplaceLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("seller/products/new/", views.upload_product, name="upload_product"),
    path("seller/", views.seller_dashboard, name="seller_dashboard"),
    path("seller/payout/", views.update_seller_payout, name="update_seller_payout"),
    path("seller/products/<int:pk>/edit/", views.edit_product, name="edit_product"),
    path("seller/products/<int:pk>/delete/", views.delete_product, name="delete_product"),
    path("cart/", views.cart, name="cart"),
    path("cart/add/<int:pk>/", views.add_to_cart, name="add_to_cart"),
    path("cart/remove/<int:pk>/", views.remove_from_cart, name="remove_from_cart"),
    path("checkout/", views.checkout, name="checkout"),
    path("language/", views.set_language, name="set_language"),
]
