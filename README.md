# ☕ ChaiRound

**Whose round is it?**  
ChaiRound is a web app for office friends who drink tea together every day: automatic daily polls, a fair rotating payer (with catch-up turns for skipped rounds), rupee-exact bills, and UPI/cash payment tracking.

## Tech Stack
- **Backend**: Python 3.12+, Django 5, DRF (`/api/v1/`), Channels + Daphne ASGI (first in `INSTALLED_APPS`), Celery + Beat
- **Frontend**: Django templates + local **Alpine.js** (`static/vendor/alpine.min.js`) + local **Chart.js** + handwritten CSS (`static/css/`) + plain ES modules (`static/js/`). **No Node, no npm, no build step.**
- **Database**: SQLite in local dev (zero config) / PostgreSQL in production (`DATABASE_URL`)
- **Timezone**: `Asia/Kolkata` (`USE_TZ = True`)

## Quick Start (Development)

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

That's it! When `DEBUG=True` and Redis/Postgres env vars are absent:
- SQLite (`db.sqlite3`), in-memory Channels, eager Celery tasks, and console email backend are used automatically.
- Daphne serves ASGI + WebSockets directly inside `runserver`.
- An in-process dev scheduler runs every 30 seconds (`DEV_SCHEDULER=1`) to open due polls and close overdue ones without needing Celery Beat.

### Optional demo data & superadmin
```bash
python manage.py seed_demo
python manage.py createsuperuser
```

## How to Log In
1. Open `http://127.0.0.1:8000/login/`.
2. Enter any email address (e.g., `member01@chairound.local` after `seed_demo`, or your own) and click **Send 6-digit code**.
3. In development, the 6-digit code prints directly in the terminal running `runserver`. Enter it to sign in.
4. *(Optional)* Configure `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `.env` for **Continue with Google**.

## How to Add a New Page
1. Add a thin Django view in `chairound/page_views.py` that checks auth/permissions, reads data from the API/service layer, and passes `initial_state` to a template.
2. Add the URL route in `chairound/urls.py`.
3. Create a template in `templates/` extending `base.html` (or `admin_base.html`), embedding `{{ initial_state|json_script:"page-state" }}`.
4. Add an Alpine ES module in `static/js/pages/<name>.js` using `apiFetch` from `static/js/api.js` for all mutations without page reloads.

## Production Deployment (Docker)
```bash
cp .env.example .env
docker compose up --build
```
Services: `chairound-web` (Daphne), `chairound-worker` (Celery), `chairound-beat` (Celery Beat), `chairound-postgres`, `chairound-redis`, and `chairound-nginx`.

## Roles, Split & Media
- **Roles**: Each group has one **Group admin** (creator, can transfer the role or delete the group) and **Members**. Only the group admin can manage shops, products, prices, poll times, invites, and members. Members can vote, view menus/turns/group info read-only, open splits they took part in, and request `"I've paid"`.
- **Ad hoc & Delete polls**: Owners can **Start a poll now** (up to 5/day, midnight cap, optional shop subset, optional `"Counts toward turn order"`) or **Open now** on an upcoming scheduled poll. **Delete poll** soft-deletes (keeping data 30 days in **Deleted polls** with **Restore**), requires typing `DELETE` when payments exist, blocks scheduler recreation, and replays `rebuild_rotation(group)`.
- **Split view**: Every closed poll bill opens at `/bills/<id>/split/` with avatars, total amount, progress bar, `"Pay with UPI"` / `"I've paid"`, payer `"Confirm"` / `"Not received"` / direct `"Mark paid"` / 15-min `"Undo"`, `"Mark all paid"`, reminders, and activity timeline — updated live via WebSockets.
- **Media & Avatars**: Configured via `MEDIA_URL` (default `/media/`) and `MEDIA_ROOT` (default `./media/`). Uploads are validated with Pillow (JPEG/PNG/WebP, max 5 MB, EXIF stripped, resized to `256x256` & `96x96` WebP under random UUID filenames).

## Running Tests
```bash
pytest
```
