# ChaiRound REST & WebSocket API

Base URL (production): `https://chairound.69.62.82.206.sslip.io`

All REST endpoints are versioned under `/api/v1/`.

## Authentication

ChaiRound supports **both** authentication methods simultaneously:
- **Web**: Session cookie (`HttpOnly`, `SameSite=Lax`, `Secure` in prod) + `X-CSRFToken`.
- **Mobile (Android & iOS)**: JWT Bearer token (`Authorization: Bearer <access>`).
  - Access token lifetime: `60 minutes`
  - Refresh token lifetime: `21 days` (rotating on refresh)

### Auth Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/auth/csrf/` | Obtain CSRF cookie/token (web) |
| `GET` | `/api/v1/auth/session/` | Current user profile (includes `avatar_url`, `initials`, `avatar_bg`, `avatar_fg`) |
| `POST` | `/api/v1/auth/email-code/request/` | Send 6-digit OTP to `{ "email": "..." }` (rate-limited, 10-min expiry) |
| `POST` | `/api/v1/auth/email-code/verify/` | Verify `{ "email": "...", "code": "123456" }` → returns `{ user, tokens: { access, refresh } }` |
| `POST` | `/api/v1/auth/google/` | Verify Google ID token `{ "credential": "<id_token>" }` (accepts Web, Android, or iOS client IDs) → returns `{ user, tokens: { access, refresh } }` |
| `POST` | `/api/v1/auth/token/refresh/` | Exchange `{ "refresh": "<refresh>" }` → `{ access, refresh }` |
| `POST` | `/api/v1/auth/logout/` | Clear server session |
| `PATCH` | `/api/v1/auth/profile/` | Update `display_name`, `upi_id`, email preferences |
| `DELETE` | `/api/v1/auth/profile/` | Anonymize & delete account |
| `POST/DELETE` | `/api/v1/me/avatar/` | Multipart upload (`image`) or delete profile photo |

## Core Mobile Endpoints

| Method | Path | Permission | Description |
|---|---|---|---|
| `GET` | `/api/v1/home/` | Auth | Groups list (icon, latest poll, pending dues) |
| `POST` | `/api/v1/groups/` | Auth | Create a new group |
| `POST` | `/api/v1/groups/join/` | Auth | Join group via `{ "invite_code": "..." }` |
| `GET` | `/api/v1/groups/{code}/timeline/?before_id=&limit=10` | Member | Paginated poll timeline (oldest→newest within page) + `pending_dues` + `order_summary` |
| `GET` | `/api/v1/groups/{code}/my-dues/` | Member | All polls in group where current user has yet to pay |
| `POST` | `/api/v1/groups/{code}/polls/{poll_id}/vote/` | Member | Vote `{ "items": [{ "item_id", "quantity", "without_sugar_qty" }] }` or `{ "choice": "skip" }` (payer cannot skip) |
| `POST` | `/api/v1/groups/{code}/polls/{poll_id}/items/` | Member | Add poll-specific item `{ "name", "price", "category" }` |
| `POST` | `/api/v1/groups/{code}/polls/start-now/` | Admin | Start manual poll (spins payer immediately) |
| `POST` | `/api/v1/groups/{code}/polls/{poll_id}/extend/` | Admin | Extend open poll +15 min |
| `POST` | `/api/v1/groups/{code}/polls/{poll_id}/close/` | Admin or Payer | Close poll & generate bill |
| `POST` | `/api/v1/groups/{code}/polls/{poll_id}/repick/` | Admin | Re-pick payer (`paid_offline` / `mark_absent` / `just_repick` / `manual`) |
| `DELETE` | `/api/v1/polls/{poll_id}/` | Admin | Soft-delete poll (`confirm_text: "DELETE"` when payments exist) |
| `GET` | `/api/v1/groups/{code}/info/` | Member | Group info, invite code, members list + Admin badge |
| `POST/DELETE` | `/api/v1/groups/{code}/image/` | Admin | Multipart upload (`image`) or delete group icon |
| `GET/POST` | `/api/v1/groups/{code}/settings/` | Admin (leave: Member) | Transfer admin, remove member, toggle invite, leave/delete group |
| `GET` | `/api/v1/bills/{bill_id}/split/` | Member | Split-bill detail, lines, `upi_url`, `upi_qr_svg`, events |
| `POST` | `/api/v1/bill-lines/{line_id}/request-paid/` | Line owner | Request "I paid" |
| `POST` | `/api/v1/bill-lines/{line_id}/cancel-request/` | Line owner | Cancel "I paid" request |
| `POST` | `/api/v1/bill-lines/{line_id}/confirm/` | Payer or Admin | Confirm payment received |
| `POST` | `/api/v1/bill-lines/{line_id}/mark-paid/` | Payer or Admin | Mark share paid directly |
| `POST` | `/api/v1/bill-lines/{line_id}/not-received/` | Payer or Admin | Flag payment not received |
| `POST` | `/api/v1/bills/{bill_id}/mark-all-paid/` | Payer or Admin | Mark all shares paid |
| `GET` | `/api/v1/groups/{code}/dues/` | Member | Dues ledger (net balances, owed to me, I owe) |
| `GET/POST` | `/api/v1/groups/{code}/fairness/` | GET: Member / POST: Admin | Turn order, catch-up, priority, mark paid offline, reset roll |
| `GET` | `/api/v1/groups/{code}/history/` | Member | Past bills history |
| `GET/POST` | `/api/v1/groups/{code}/menu/` | GET: Member / POST: Admin | Shops & products (common + private, overrides, hide/include) |
| `GET/POST` | `/api/v1/groups/{code}/schedules/` | Admin | Poll time schedules |

## WebSocket

- URL: `wss://chairound.69.62.82.206.sslip.io/ws/groups/{code}/?token=<access_jwt>` (web also works via session cookie).
- Heartbeat: send `{"type": "ping"}` → receives `{"type": "pong"}`.
- Events: `poll_state`, `payer_picked` (contains `pick.spinner` wheel data), `poll_update` (`poll.started`, `poll.deleted`, etc.), `split_event`.

## Environment Variables for Mobile Google Sign-In

```env
GOOGLE_CLIENT_ID=<web-oauth-client-id>
GOOGLE_ANDROID_CLIENT_ID=<android-oauth-client-id>
GOOGLE_IOS_CLIENT_ID=<ios-oauth-client-id>
```

## Error Format

All errors return consistent JSON:
```json
{
  "code": "validation_error",
  "detail": "Human-readable message",
  "fields": { "field_name": ["Error detail"] }
}
```
