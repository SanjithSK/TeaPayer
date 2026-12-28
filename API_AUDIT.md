# ChaiRound API Audit (Mobile App — Android & iOS)

Live base URL: `https://chairound.69.62.82.206.sslip.io/`

Reference viewport: ~390px mobile web templates under `templates/tea/` and `templates/accounts/`.

## Authentication Summary

| Flow | Web | Mobile App | Endpoint | Status |
|---|---|---|---|---|
| CSRF token | Session cookie + CSRF | Not required for JWT | `GET /api/v1/auth/csrf/` | Exists |
| Current user profile | Session cookie | Bearer JWT | `GET /api/v1/auth/session/` | **Needs change** (add `avatar_url`, `avatar_url_256`, `initials`, `avatar_bg`, `avatar_fg`) |
| Email OTP request | Session cookie | Public | `POST /api/v1/auth/email-code/request/` | Exists (rate-limited, 10-min expiry) |
| Email OTP verify | Creates session cookie | Needs JWT `access` + `refresh` | `POST /api/v1/auth/email-code/verify/` | **Needs change** (return `tokens: {access, refresh}` when requested or always alongside cookie) |
| Google Sign-In | Web OAuth client ID | Android & iOS ID tokens | `POST /api/v1/auth/google/` | **Needs change** (accept `GOOGLE_CLIENT_ID`, `GOOGLE_ANDROID_CLIENT_ID`, `GOOGLE_IOS_CLIENT_ID`; return JWT `tokens`) |
| JWT refresh | N/A | Bearer refresh token | `POST /api/v1/auth/token/refresh/` | **Missing** (add SimpleJWT refresh + blacklist/rotate) |
| Logout | Clears session cookie | Revoke refresh token + clear storage | `POST /api/v1/auth/logout/` | **Needs change** (blacklist refresh token if provided) |
| Update / delete profile | Session cookie | Bearer JWT | `PATCH/DELETE /api/v1/auth/profile/` | Exists |
| Upload / delete avatar | Multipart | Multipart | `POST/DELETE /api/v1/me/avatar/` | Exists |

## Screen-by-Screen & Action Audit

| Screen | Action / Data | API Endpoint | Permission | Status |
|---|---|---|---|---|
| **Login** | Request 6-digit email OTP | `POST /api/v1/auth/email-code/request/` | Public | Exists |
| **Login** | Verify OTP & receive JWT | `POST /api/v1/auth/email-code/verify/` | Public | **Needs change** |
| **Login** | Sign in with Google (Android/iOS) | `POST /api/v1/auth/google/` | Public | **Needs change** |
| **Groups Home** | List user groups, icon, latest poll, pending dues | `GET /api/v1/home/` | Authenticated | Exists |
| **Groups Home** | Create group | `POST /api/v1/groups/` | Authenticated | Exists |
| **Groups Home** | Join group by invite code | `POST /api/v1/groups/join/` | Authenticated | Exists |
| **Group Chat / Timeline** | Paginated poll timeline (`before_id`, `limit`) + pending dues | `GET /api/v1/groups/{code}/timeline/` | Member | Exists |
| **Group Chat / Timeline** | Pending dues list (all unpaid polls) | `GET /api/v1/groups/{code}/my-dues/` | Member | Exists |
| **Group Chat / Timeline** | Cast / update multi-item vote (with sugar qty) or `Not today` | `POST /api/v1/groups/{code}/polls/{poll_id}/vote/` | Member (payer cannot skip) | Exists |
| **Group Chat / Timeline** | Add poll-specific item (name, rate, category) | `POST /api/v1/groups/{code}/polls/{poll_id}/items/` | Member | Exists |
| **Group Chat / Timeline** | Start manual poll now (spins payer immediately) | `POST /api/v1/groups/{code}/polls/start-now/` | Admin | Exists |
| **Group Chat / Timeline** | Extend open poll +15 min | `POST /api/v1/groups/{code}/polls/{poll_id}/extend/` | Admin | Exists |
| **Group Chat / Timeline** | Close poll & generate bill | `POST /api/v1/groups/{code}/polls/{poll_id}/close/` | Admin or Payer | Exists |
| **Group Chat / Timeline** | Re-pick payer (`paid_offline` / `mark_absent` / `just_repick` / `manual`) | `POST /api/v1/groups/{code}/polls/{poll_id}/repick/` | Admin | Exists |
| **Group Chat / Timeline** | Soft-delete poll | `DELETE /api/v1/polls/{poll_id}/` | Admin | Exists |
| **Group Chat / Timeline** | Nudge non-voters | `POST /api/v1/groups/{code}/polls/{poll_id}/nudge/` | Admin | Exists |
| **Group Chat / Timeline** | Live updates & payer spinner | `wss://.../ws/groups/{code}/` | Member (JWT query token or session cookie) | **Needs change** (support `?token=<jwt>` on WS connect for mobile) |
| **Group Info** | View group info, invite code, members + Admin badge | `GET /api/v1/groups/{code}/info/` | Member | Exists |
| **Group Info** | Upload / delete group icon | `POST/DELETE /api/v1/groups/{code}/image/` | Admin | Exists |
| **Group Info** | Transfer admin role / remove member / invite / leave / delete group | `POST /api/v1/groups/{code}/settings/` | Admin (leave: Member) | Exists |
| **Split Bill** | View bill lines, payer, UPI URL, QR SVG, events | `GET /api/v1/bills/{bill_id}/split/` | Member | Exists |
| **Split Bill** | Request "I paid" / cancel request | `POST /api/v1/bill-lines/{line_id}/request-paid/` & `cancel-request/` | Line Owner | Exists |
| **Split Bill** | Confirm / mark paid / not received / undo | `POST /api/v1/bill-lines/{line_id}/confirm\|mark-paid\|not-received\|undo/` | Payer or Admin | Exists |
| **Split Bill** | Mark all paid / remind unpaid | `POST /api/v1/bills/{bill_id}/mark-all-paid\|remind/` | Payer or Admin | Exists |
| **Dues Ledger** | View net balances, what I owe, what's owed to me, unpaid polls | `GET /api/v1/groups/{code}/dues/` | Member | Exists |
| **Turns (Rotation)** | View current round, catch-up, priority, mark paid offline, reset roll | `GET/POST /api/v1/groups/{code}/fairness/` | GET: Member, POST: Admin | Exists |
| **History** | Paginated past bills & payers | `GET /api/v1/groups/{code}/history/` | Member | Exists |
| **Menu (Shops & Products)** | List shops & products (common + private, overrides, hidden) | `GET /api/v1/groups/{code}/menu/` | Member | Exists |
| **Menu (Shops & Products)** | Create/edit/delete shops & products, toggle included, overrides | `POST /api/v1/groups/{code}/menu/` | Admin | Exists |
| **Poll Times (Schedules)** | List / create / update / delete schedules | `GET/POST /api/v1/groups/{code}/schedules/` | Admin | Exists |
| **Profile** | View/edit display name, UPI ID, email prefs, avatar, delete account | `PATCH/DELETE /api/v1/auth/profile/`, `POST/DELETE /api/v1/me/avatar/` | Authenticated | Exists |
| **Superadmin** | Web-only | N/A | Superuser | Excluded from mobile app |

## Planned Backend Changes (Minimal & Backward-Compatible)

1. Add `djangorestframework-simplejwt` to `requirements.txt` and `REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"]` (alongside `SessionAuthentication`, so the website keeps working identically).
2. Add `SIMPLE_JWT` config in `chairound/settings.py`: 60-min access token, 21-day rotating refresh token (matching the 3-week OTP login requirement).
3. Support multiple Google OAuth client IDs in `chairound/settings.py`: `GOOGLE_CLIENT_ID`, `GOOGLE_ANDROID_CLIENT_ID`, `GOOGLE_IOS_CLIENT_ID`.
4. Update `api/auth_views.py`:
   - `_serialize_user()` includes avatar payload (`avatar_url`, `avatar_url_256`, `initials`, `avatar_bg`, `avatar_fg`).
   - `email_code_verify_view` and `google_login_view` return `tokens: { access, refresh }` alongside the session cookie.
   - `google_login_view` validates tokens against all configured Google client IDs (web, Android, iOS).
   - `logout_view` optionally blacklists a provided `refresh` token (if blacklist enabled) and clears the session.
   - Add `POST /api/v1/auth/token/refresh/` endpoint in `api/urls.py`.
5. Update `tea/consumers.py` + `chairound/asgi.py` (or a small JWT query-string auth check in `GroupPollConsumer.connect`) so the Flutter app can authenticate WebSockets with `?token=<access_jwt>`.
6. Add comprehensive JWT + multi-client Google auth tests in `api/test_mobile_auth.py` and document endpoints in `API.md`.
