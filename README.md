# ☕ ChaiRound

**Whose round is it?**  
ChaiRound is a web app for office friends who drink tea together every day: automatic daily polls, a fair rotating payer (with catch-up turns for skipped loops), automatic rupee-exact bills, and UPI/cash payment tracking.

## Tech Stack
- **Python 3.12+**, **Django 5**, **Django Channels (Daphne ASGI)**, **Redis**
- **Celery + Celery Beat** (scheduled daily polls, 10-min reminders, email retries, analytics aggregation)
- **PostgreSQL** in production / **SQLite** in local dev (`DATABASE_URL`)
- **Django Templates + Alpine.js + Tailwind CSS (CDN)**
- **Timezone**: `Asia/Kolkata` (`USE_TZ = True`)

## Local Development Setup

1. **Create & activate virtual environment, install dependencies**:
   ```bash
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. **Configure `.env`**:
   ```bash
   cp .env.example .env
   ```

3. **Run migrations**:
   ```bash
   python manage.py migrate
   ```

4. **Seed demo data & run 60-day fairness simulation**:
   ```bash
   python manage.py seed_demo
   python manage.py simulate_days --days 60
   ```

5. **Create a superuser** (for the private `/dashboard/` analytics panel):
   ```bash
   python manage.py createsuperuser
   ```

6. **Start Daphne (ASGI) & Celery**:
   ```bash
   daphne -b 127.0.0.1 -p 8000 chairound.asgi:application
   celery -A chairound worker -l info
   celery -A chairound beat -l info
   ```

7. **Verify email configuration**:
   ```bash
   python manage.py send_test_email you@example.com
   ```

8. **Run tests**:
   ```bash
   python manage.py test
   ```

## Gmail App Password Setup (for SMTP Email)
1. Enable **2-Step Verification** on your Google Account (Security → 2-Step Verification).
2. Go to **Google Account → Security → App passwords**.
3. Create a new app password for "Mail" / "ChaiRound" and copy the 16-character password.
4. Set in `.env`:
   ```env
   EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
   EMAIL_HOST=smtp.gmail.com
   EMAIL_PORT=587
   EMAIL_USE_TLS=True
   EMAIL_HOST_USER=your-app-mailbox@gmail.com
   EMAIL_HOST_PASSWORD=your-16-char-app-password
   DEFAULT_FROM_EMAIL=ChaiRound <your-app-mailbox@gmail.com>
   ```

## Google OAuth Setup
1. Open [Google Cloud Console → APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials).
2. Create an **OAuth 2.0 Client ID** (Web application).
3. Add Authorized Redirect URI: `<SITE_URL>/accounts/allauth/google/login/callback/`.
4. Put `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` into `.env`.

## Environment Variables
See [.env.example](.env.example) for all variables (`SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DATABASE_URL`, `REDIS_URL`, `SITE_URL`, `DASHBOARD_URL_PREFIX`, `ANALYTICS_IP_SALT`, `GEOIP2_PATH`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `EMAIL_*`). In production (`DEBUG=False`), missing required variables fail fast on startup.

## Docker Production Setup
```bash
cp .env.example .env
docker compose up --build
```
Services: `chairound-web` (Daphne), `chairound-worker` (Celery), `chairound-beat` (Celery Beat), `chairound-postgres`, `chairound-redis`, and `chairound-nginx`.
