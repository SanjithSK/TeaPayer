from datetime import timedelta
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase
from django.utils import timezone

from accounts.models import LoginCode
from accounts.services import (
    create_and_send_login_code,
    get_or_create_user_by_email,
    validate_upi_id,
    verify_login_code,
)


class AuthTests(TestCase):
    def test_otp_single_use_and_max_5_attempts(self):
        email = "rahul@example.com"
        code = create_and_send_login_code(email, client_ip="127.0.0.1")

        # 5 wrong attempts lock out the code
        for _ in range(5):
            ok, _ = verify_login_code(email, "000000")
            self.assertFalse(ok)

        # Even the right code fails after 5 attempts
        ok, _ = verify_login_code(email, code)
        self.assertFalse(ok)

        # Request a fresh code -> succeeds once, then single-use blocks reuse
        code2 = create_and_send_login_code(email, client_ip="127.0.0.1")
        ok, _ = verify_login_code(email, code2)
        self.assertTrue(ok)
        ok_again, _ = verify_login_code(email, code2)
        self.assertFalse(ok_again)

    def test_otp_expiry(self):
        email = "expired@example.com"
        code = create_and_send_login_code(email, client_ip="127.0.0.1")
        LoginCode.objects.filter(email=email).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        ok, err = verify_login_code(email, code)
        self.assertFalse(ok)
        self.assertIn("expired", err.lower())

    def test_upi_validation_and_user_creation(self):
        self.assertEqual(validate_upi_id("rahul@okaxis"), "rahul@okaxis")
        with self.assertRaises(ValueError):
            validate_upi_id("not-a-upi")

        u1 = get_or_create_user_by_email("priya@example.com")
        u2 = get_or_create_user_by_email("PRIYA@example.com")
        self.assertEqual(u1.id, u2.id)

    def test_prod_env_fail_fast(self):
        from unittest.mock import patch
        import chairound.settings as s

        with patch.object(s, "DEBUG", False), patch.object(s, "config", return_value=""):
            with self.assertRaises(ImproperlyConfigured):
                s._require_in_prod("SECRET_KEY", default="")
