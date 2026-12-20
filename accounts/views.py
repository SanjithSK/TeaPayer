from django.conf import settings
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from analytics.services import extract_client_ip
from core.utils import sanitize_text
from .services import (
    anonymize_and_delete_account,
    create_and_send_login_code,
    get_or_create_profile,
    get_or_create_user_by_email,
    validate_upi_id,
    verify_login_code,
)


def login_view(request):
    if request.user.is_authenticated:
        return redirect("tea:home")

    error = ""
    google_enabled = bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)

    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        try:
            validate_email(email)
            create_and_send_login_code(email, client_ip=extract_client_ip(request))
            request.session["otp_pending_email"] = email
            next_url = request.POST.get("next") or request.GET.get("next", "")
            if next_url:
                request.session["otp_next_url"] = next_url
            return redirect("accounts:verify_code")
        except ValidationError:
            error = "Please enter a valid email address."
        except ValueError as exc:
            error = str(exc)

    return render(
        request,
        "accounts/login.html",
        {"error": error, "google_enabled": google_enabled, "next": request.GET.get("next", "")},
    )


def verify_code_view(request):
    if request.user.is_authenticated:
        return redirect("tea:home")

    email = request.session.get("otp_pending_email", "")
    if not email:
        return redirect("accounts:login")

    error = ""
    if request.method == "POST":
        code = request.POST.get("code", "").strip()
        ok, err_msg = verify_login_code(email, code)
        if ok:
            user = get_or_create_user_by_email(email)
            user.backend = "django.contrib.auth.backends.ModelBackend"
            login(request, user)
            request.session.pop("otp_pending_email", None)
            profile = get_or_create_profile(user)
            next_url = request.session.pop("otp_next_url", "")
            if not profile.onboarded:
                return redirect("accounts:profile")
            return redirect(next_url or "tea:home")
        error = err_msg

    return render(request, "accounts/verify.html", {"email": email, "error": error})


@login_required
def profile_view(request):
    profile = get_or_create_profile(request.user)
    error = ""
    saved = False

    if request.method == "POST":
        display_name = sanitize_text(request.POST.get("display_name", ""), max_length=50)
        raw_upi = request.POST.get("upi_id", "")
        if len(display_name) < 2:
            error = "Display name must be at least 2 characters."
        else:
            try:
                upi_id = validate_upi_id(raw_upi)
                profile.display_name = display_name
                profile.upi_id = upi_id
                profile.onboarded = True
                profile.email_poll_opened = bool(request.POST.get("email_poll_opened"))
                profile.email_poll_reminder = bool(request.POST.get("email_poll_reminder"))
                profile.email_payer_picked = bool(request.POST.get("email_payer_picked"))
                profile.email_bill_reminder = bool(request.POST.get("email_bill_reminder"))
                profile.save()
                saved = True
            except ValueError as exc:
                error = str(exc)

    return render(
        request,
        "accounts/profile.html",
        {"profile": profile, "error": error, "saved": saved},
    )


@require_POST
@login_required
def logout_view(request):
    logout(request)
    return redirect("accounts:login")


@require_POST
@login_required
def delete_account_view(request):
    anonymize_and_delete_account(request.user)
    logout(request)
    return redirect("accounts:login")
