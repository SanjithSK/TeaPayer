from unittest.mock import patch

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from accounts.services import create_and_send_login_code


@pytest.mark.django_db
def test_otp_verify_returns_jwt_tokens_and_refresh_works():
    email = "mobile_otp@example.com"
    code = create_and_send_login_code(email, client_ip="127.0.0.1")

    client = APIClient()
    res = client.post("/api/v1/auth/email-code/verify/", {"email": email, "code": code}, format="json")
    assert res.status_code == 200
    data = res.json()
    assert "tokens" in data
    access = data["tokens"]["access"]
    refresh = data["tokens"]["refresh"]
    assert access and refresh
    assert "avatar_url" in data["user"]
    assert "initials" in data["user"]

    # Fresh client with ONLY Bearer JWT (no cookies/session)
    jwt_client = APIClient()
    jwt_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    sess_res = jwt_client.get("/api/v1/auth/session/")
    assert sess_res.status_code == 200
    assert sess_res.json()["user"]["email"] == email

    home_res = jwt_client.get("/api/v1/home/")
    assert home_res.status_code == 200

    # Refresh token rotates cleanly
    ref_res = APIClient().post("/api/v1/auth/token/refresh/", {"refresh": refresh}, format="json")
    assert ref_res.status_code == 200
    assert ref_res.json()["access"]


@pytest.mark.django_db
@override_settings(
    GOOGLE_CLIENT_ID="web-client-id.apps.googleusercontent.com",
    GOOGLE_ANDROID_CLIENT_ID="android-client-id.apps.googleusercontent.com",
    GOOGLE_IOS_CLIENT_ID="ios-client-id.apps.googleusercontent.com",
)
def test_google_login_accepts_web_android_and_ios_client_ids():
    for aud in (
        "web-client-id.apps.googleusercontent.com",
        "android-client-id.apps.googleusercontent.com",
        "ios-client-id.apps.googleusercontent.com",
    ):
        with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
            mock_verify.return_value = {
                "aud": aud,
                "email": "guser@example.com",
                "email_verified": True,
                "name": "Google User",
            }
            res = APIClient().post("/api/v1/auth/google/", {"credential": "fake-id-token"}, format="json")
            assert res.status_code == 200
            assert res.json()["tokens"]["access"]
            assert res.json()["tokens"]["refresh"]

    # Unknown audience is rejected
    with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
        mock_verify.return_value = {
            "aud": "evil-client-id.apps.googleusercontent.com",
            "email": "guser@example.com",
            "email_verified": True,
        }
        bad = APIClient().post("/api/v1/auth/google/", {"credential": "fake-id-token"}, format="json")
        assert bad.status_code == 400
