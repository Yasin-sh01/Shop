# Morrow Marketplace

A Django marketplace starter with buyer and seller accounts, admin-approved seller listings, product browsing, a session cart, and a simulated checkout. The interface includes a light/dark theme, seven language choices, and local currency display alongside USD.

## Run locally

1. Install Python 3.10+ and open a terminal in this folder.
2. Create and activate a virtual environment:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Create a local environment file for API keys:

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```

   Add API keys to `.env` on your computer only. Never commit or send this file.

4. Install dependencies and initialize the demo catalog:

   ```powershell
   pip install -r requirements.txt
   py manage.py migrate
   py manage.py seed_demo
   py manage.py createsuperuser
   py manage.py runserver
   ```

5. Visit http://127.0.0.1:8000. The Django admin is at http://127.0.0.1:8000/admin/.

## Seller dashboard and verification

Register with the seller account type and enter either the last four digits of a payout card, a public wallet address, or both. New seller accounts enter a review queue and cannot list products until approved by a site administrator. In Django admin, open Users and choose Seller review to see three separate lists for approved, pending, and rejected sellers, each with a count. Administrators can move any seller into any of the three statuses. Sellers who are not approved cannot list or sell products; rejected sellers can update their payout details to return to the pending review queue.

The seller dashboard is available at `/seller/`; it lets sellers update their payout details, manage their own listings after approval, remove their own listings, enter product text in their preferred language, and view demo order records. Removed listings are hidden from buyers while retained internally so existing order history stays intact.

Changing payout details removes seller verification until an administrator reviews the account again. The application stores only the card's last four digits; it never asks for a full card number, CVV, PIN, or wallet credentials. Wallet addresses are public receiving addresses.

Product names and descriptions are entered in the currently selected language. When a shopper views a listing in another language, the site requests an automatic translation and caches it against the original text. If translation is not configured or unavailable, the original language is shown with a notice instead of claiming the text was translated.

## Demo payment, payout information, and exchange rates

Checkout records a simulated order and adjusts inventory; it does not collect payment details, charge buyers, or transfer funds to sellers. Payout details are profile information only and cannot receive money until a real payment and payout provider is integrated. For real card payouts, use a payment provider's hosted onboarding/tokenization flow; do not collect or store full card numbers in this application.

Currency conversions use the existing `GEMINI_API_KEY` with Gemini Google Search grounding. The app searches for USD exchange rates for EUR, JPY, CNY, and RUB, plus Tehran's open-market USD sell quote in toman for Persian. If a Google Search citation is unavailable, Gemini's estimate is still shown and the storefront labels conversions as approximate; any source link is shown only when it matches a returned citation. Results are cached for one hour per Django cache instance. Use a shared cache in multi-worker deployments to avoid multiplying searches.

Google currently includes 5,000 Google Search grounding queries per month at no charge across Gemini 3 and newer models; after that, its published price is $14 per 1,000 search queries. One Gemini request may trigger multiple searches. See [Google's grounding pricing](https://ai.google.dev/gemini-api/docs/google-search#pricing) and monitor usage in Google AI Studio. Search results and model estimates are not a guaranteed financial feed and may be inaccurate; converted prices are informational only and do not change USD checkout totals.

Automatic product translation also uses the Gemini API with the `gemini-3.5-flash-lite` model and the same `GEMINI_API_KEY`. If it is absent or the service fails, products remain readable in their original language and the site displays an availability notice. Google may use free-tier requests to improve its products, so only public product listing text should be translated. Never commit API keys or paste them into support chats.

Sellers can upload a product photo or provide a hosted image URL. Uploaded media is stored locally in `media/`; configure production media hosting and file-size limits before a public launch.

## Production note

Set `DJANGO_SECRET_KEY` to a private random value and `DJANGO_DEBUG=0` before deploying. Configure `ALLOWED_HOSTS`, HTTPS, a production database, static/media hosting, email, and real payment processing for a public launch.
