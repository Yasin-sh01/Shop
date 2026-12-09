from django.core.management.base import BaseCommand
from django.utils.text import slugify

from store.models import Category, Product, SellerProfile, User


class Command(BaseCommand):
    help = "Create sample marketplace categories and products."

    def handle(self, *args, **options):
        categories = [
            ("Electronics", "electronics", "⌁"),
            ("Home & Living", "home-living", "⌂"),
            ("Fashion", "fashion", "✦"),
            ("Beauty", "beauty", "✿"),
            ("Automotive", "automotive", "◈"),
            ("Outdoors", "outdoors", "☼"),
        ]
        category_map = {
            slug: Category.objects.get_or_create(
                slug=slug, defaults={"name": name, "icon": icon}
            )[0]
            for name, slug, icon in categories
        }
        seller, _ = User.objects.get_or_create(
            username="demo_seller",
            defaults={
                "email": "seller@example.com",
                "role": User.Role.SELLER,
                "seller_status": User.SellerStatus.APPROVED,
            },
        )
        seller.role = User.Role.SELLER
        seller.seller_status = User.SellerStatus.APPROVED
        seller.save(update_fields=["role", "seller_status"])
        SellerProfile.objects.update_or_create(
            user=seller,
            defaults={
                "payout_method": SellerProfile.PayoutMethod.BANK_CARD,
                "card_last_four": "4242",
                "wallet_address": "",
            },
        )
        samples = [
            ("Studio Headphones", "electronics", "Immersive sound, beautifully considered. Wireless over-ear headphones with rich detail and all-day comfort.", "129.00", 15, "photo-1505740420928-5e560c06d30e"),
            ("Everyday Ceramic Set", "home-living", "A handmade-inspired set of four stoneware pieces for the small rituals that make a home.", "68.00", 0, "photo-1490312278390-ab64016e0aa9"),
            ("Classic Leather Tote", "fashion", "A thoughtfully made everyday tote with a roomy interior and timeless silhouette.", "156.00", 20, "photo-1548036328-c9fa89d128fa"),
            ("Botanical Face Serum", "beauty", "Lightweight, plant-powered hydration with a clean, gentle formula.", "42.00", 10, "photo-1608248543803-ba4f8c70ae0b"),
            ("Minimal Desk Lamp", "home-living", "Warm ambient light and a sculptural profile, made for focused evenings.", "89.00", 0, "photo-1507473885765-e6ed057f782c"),
            ("Everyday Camera", "electronics", "A compact mirrorless camera for keeping the moments worth remembering.", "749.00", 8, "photo-1516035069371-29a1b244cc32"),
        ]
        for name, category, description, price, discount, photo in samples:
            Product.objects.get_or_create(
                name=name,
                seller=seller,
                defaults={
                    "category": category_map[category],
                    "description": description,
                    "price": price,
                    "discount_percent": discount,
                    "image": f"https://images.unsplash.com/{photo}?auto=format&fit=crop&w=900&q=85",
                    "stock": 12,
                },
            )
        self.stdout.write(self.style.SUCCESS("Demo catalog is ready."))
