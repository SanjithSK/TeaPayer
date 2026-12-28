from django.conf import settings
from django.contrib.auth import login, logout
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.middleware.csrf import get_token
from django.views.decorators.csrf import ensure_csrf_cookie
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.services import (
    anonymize_and_delete_account,
    create_and_send_login_code,
    get_or_create_profile,
    get_or_create_user_by_email,
    validate_upi_id,
    verify_login_code,
)
from analytics.services import extract_client_ip
from core.utils import sanitize_text


class UserSessionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField()
    display_name = serializers.CharField()
    upi_id = serializers.CharField()
    onboarded = serializers.BooleanField()
    is_superuser = serializers.BooleanField()
    auth_method = serializers.CharField()
    email_poll_opened = serializers.BooleanField()
    email_poll_reminder = serializers.BooleanField()
    email_payer_picked = serializers.BooleanField()
    email_bill_reminder = serializers.BooleanField()


def _issue_jwt_tokens(user) -> dict:
    refresh = RefreshToken.for_user(user)
    return {
        "access": str(refresh.access_token),
        "refresh": str(refresh),
    }


def _allowed_google_client_ids() -> list[str]:
    return [
        cid
        for cid in (
            getattr(settings, "GOOGLE_CLIENT_ID", ""),
            getattr(settings, "GOOGLE_ANDROID_CLIENT_ID", ""),
            getattr(settings, "GOOGLE_IOS_CLIENT_ID", ""),
        )
        if cid
    ]


def _serialize_user(user) -> dict:
    profile = get_or_create_profile(user)
    return {
        "id": user.id,
        "email": user.email,
        "display_name": profile.display_name,
        "upi_id": profile.upi_id,
        "onboarded": profile.onboarded,
        "is_superuser": user.is_superuser,
        "auth_method": profile.auth_method,
        "email_poll_opened": profile.email_poll_opened,
        "email_poll_reminder": profile.email_poll_reminder,
        "email_payer_picked": profile.email_payer_picked,
        "email_bill_reminder": profile.email_bill_reminder,
        **profile.get_avatar_payload(),
    }


@extend_schema(responses={200: serializers.DictField()})
@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf_token_view(request):
    return Response({"csrfToken": get_token(request)})


@extend_schema(responses={200: UserSessionSerializer})
@api_view(["GET"])
@permission_classes([AllowAny])
def session_view(request):
    if not request.user.is_authenticated:
        return Response({"code": "not_authenticated", "detail": "Not signed in.", "fields": {}}, status=401)
    return Response(
        {
            "user": _serialize_user(request.user),
            "google_client_id": settings.GOOGLE_CLIENT_ID,
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def google_login_view(request):
    credential = (request.data.get("credential") or "").strip()
    if not credential:
        return Response({"code": "validation_error", "detail": "Missing Google credential.", "fields": {"credential": ["Required."]}}, status=400)
    allowed_ids = _allowed_google_client_ids()
    if not allowed_ids:
        return Response({"code": "not_configured", "detail": "Google sign-in is not configured.", "fields": {}}, status=400)

    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token

        idinfo = id_token.verify_oauth2_token(
            credential, google_requests.Request(), None
        )
        aud = idinfo.get("aud", "")
        if aud not in allowed_ids:
            return Response({"code": "invalid_token", "detail": "Google token audience mismatch.", "fields": {}}, status=400)
        if not idinfo.get("email_verified") or not idinfo.get("email"):
            return Response({"code": "unverified_email", "detail": "Google email is not verified.", "fields": {}}, status=400)
        email = idinfo["email"].lower().strip()
        user = get_or_create_user_by_email(email)
        if not user.is_active:
            return Response({"code": "account_disabled", "detail": "This account is disabled.", "fields": {}}, status=403)
        profile = get_or_create_profile(user)
        profile.auth_method = "google"
        if not profile.display_name and idinfo.get("name"):
            profile.display_name = sanitize_text(idinfo["name"], max_length=50)
        profile.save()
        user.backend = "django.contrib.auth.backends.ModelBackend"
        login(request, user)
        request.session.set_expiry(60 * 60 * 24 * 21)
        return Response({"user": _serialize_user(user), "tokens": _issue_jwt_tokens(user)})
    except Exception:
        return Response({"code": "invalid_token", "detail": "Invalid Google token.", "fields": {}}, status=400)


@api_view(["POST"])
@permission_classes([AllowAny])
def email_code_request_view(request):
    email = (request.data.get("email") or "").strip().lower()
    try:
        validate_email(email)
        create_and_send_login_code(email, client_ip=extract_client_ip(request))
        return Response({"ok": True, "email": email})
    except ValidationError:
        return Response({"code": "validation_error", "detail": "Invalid email address.", "fields": {"email": ["Enter a valid email address."]}}, status=400)
    except ValueError as exc:
        return Response({"code": "rate_limited", "detail": str(exc), "fields": {}}, status=429)


@api_view(["POST"])
@permission_classes([AllowAny])
def email_code_verify_view(request):
    email = (request.data.get("email") or "").strip().lower()
    code = (request.data.get("code") or "").strip()
    ok, err_msg = verify_login_code(email, code)
    if not ok:
        return Response({"code": "invalid_code", "detail": err_msg, "fields": {"code": [err_msg]}}, status=400)

    user = get_or_create_user_by_email(email)
    if not user.is_active:
        return Response({"code": "account_disabled", "detail": "This account is disabled.", "fields": {}}, status=403)
    profile = get_or_create_profile(user)
    profile.auth_method = "email_code"
    profile.save(update_fields=["auth_method"])
    user.backend = "django.contrib.auth.backends.ModelBackend"
    login(request, user)
    # Keep OTP email sessions signed in for 3 weeks unless user logs out manually
    request.session.set_expiry(60 * 60 * 24 * 21)
    return Response({"user": _serialize_user(user), "tokens": _issue_jwt_tokens(user)})


@api_view(["POST"])
@permission_classes([AllowAny])
def logout_view(request):
    logout(request)
    return Response({"ok": True})


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def profile_api_view(request):
    if request.method == "DELETE":
        anonymize_and_delete_account(request.user)
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)

    profile = get_or_create_profile(request.user)
    display_name = sanitize_text(request.data.get("display_name", profile.display_name), max_length=50)
    if len(display_name) < 2:
        return Response(
            {"code": "validation_error", "detail": "Display name must be at least 2 characters.", "fields": {"display_name": ["Must be at least 2 characters."]}},
            status=400,
        )
    try:
        upi_id = validate_upi_id(request.data.get("upi_id", profile.upi_id))
    except ValueError as exc:
        return Response(
            {"code": "validation_error", "detail": str(exc), "fields": {"upi_id": [str(exc)]}},
            status=400,
        )

    profile.display_name = display_name
    profile.upi_id = upi_id
    profile.onboarded = True
    for field in ("email_poll_opened", "email_poll_reminder", "email_payer_picked", "email_bill_reminder"):
        if field in request.data:
            setattr(profile, field, bool(request.data[field]))
    profile.save()
    return Response({"user": _serialize_user(request.user)})
