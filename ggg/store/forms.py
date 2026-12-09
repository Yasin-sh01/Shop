import re

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.utils.translation import gettext_lazy as _

from .models import Product, SellerProfile, User


class SignUpForm(UserCreationForm):
    email = forms.EmailField()
    role = forms.ChoiceField(
        choices=User.Role.choices,
        widget=forms.RadioSelect(attrs={"data-role-selector": "true"}),
    )
    phone = forms.CharField(max_length=30, required=False)
    payout_method = forms.ChoiceField(
        choices=SellerProfile.PayoutMethod.choices,
        required=False,
        widget=forms.Select(attrs={"data-payout-method": "true"}),
    )
    card_last_four = forms.CharField(
        max_length=4,
        min_length=4,
        required=False,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off", "maxlength": "4"}),
    )
    wallet_address = forms.CharField(max_length=255, required=False)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "phone", "role")

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("role") != User.Role.SELLER:
            return cleaned_data

        payout_method = cleaned_data.get("payout_method")
        card_last_four = cleaned_data.get("card_last_four", "")
        wallet_address = cleaned_data.get("wallet_address", "").strip()
        needs_card = payout_method in {
            SellerProfile.PayoutMethod.BANK_CARD,
            SellerProfile.PayoutMethod.BOTH,
        }
        needs_wallet = payout_method in {
            SellerProfile.PayoutMethod.WALLET,
            SellerProfile.PayoutMethod.BOTH,
        }

        if not payout_method:
            self.add_error("payout_method", _("Choose a payout destination."))
        if needs_card and not re.fullmatch(r"[0-9]{4}", card_last_four):
            self.add_error("card_last_four", _("Enter the last four digits of the payout card."))
        if needs_wallet and not wallet_address:
            self.add_error("wallet_address", _("Enter a public wallet address."))
        if not needs_card:
            cleaned_data["card_last_four"] = ""
        if not needs_wallet:
            wallet_address = ""
        cleaned_data["wallet_address"] = wallet_address
        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit and user.role == User.Role.SELLER:
            SellerProfile.objects.create(
                user=user,
                payout_method=self.cleaned_data["payout_method"],
                card_last_four=self.cleaned_data.get("card_last_four", ""),
                wallet_address=self.cleaned_data.get("wallet_address", ""),
            )
        return user


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ("name", "category", "description", "price", "discount_percent", "image_file", "image", "stock")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "price": forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
        }


class SellerProfileForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["payout_method"].widget.attrs["data-payout-method"] = "true"

    class Meta:
        model = SellerProfile
        fields = ("payout_method", "card_last_four", "wallet_address")
        widgets = {
            "card_last_four": forms.TextInput(attrs={
                "inputmode": "numeric",
                "autocomplete": "off",
                "maxlength": "4",
            }),
        }

    def clean(self):
        cleaned_data = super().clean()
        payout_method = cleaned_data.get("payout_method")
        card_last_four = cleaned_data.get("card_last_four", "")
        wallet_address = cleaned_data.get("wallet_address", "").strip()

        if payout_method in {SellerProfile.PayoutMethod.BANK_CARD, SellerProfile.PayoutMethod.BOTH}:
            if not re.fullmatch(r"[0-9]{4}", card_last_four):
                self.add_error("card_last_four", _("Enter the last four digits of the payout card."))
        if payout_method in {SellerProfile.PayoutMethod.WALLET, SellerProfile.PayoutMethod.BOTH}:
            if not wallet_address:
                self.add_error("wallet_address", _("Enter a public wallet address."))
        if payout_method == SellerProfile.PayoutMethod.WALLET:
            cleaned_data["card_last_four"] = ""
        if payout_method == SellerProfile.PayoutMethod.BANK_CARD:
            wallet_address = ""
        cleaned_data["wallet_address"] = wallet_address
        return cleaned_data


