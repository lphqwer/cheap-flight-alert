import ssl

import scripts.smoke.gmail_python as gp


def test_smtp_ssl_verifies_server_certificate(monkeypatch):
    seen = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout, context=None):
            seen["context"] = context

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def login(self, user, password):
            pass

        def send_message(self, msg):
            pass

    for key, value in {"GMAIL_USER": "a@example.com", "GMAIL_APP_PASSWORD": "pw", "ADMIN_EMAIL": "b@example.com"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(gp.smtplib, "SMTP_SSL", FakeSMTP)

    assert gp.main() == 0
    assert seen["context"].verify_mode == ssl.CERT_REQUIRED and seen["context"].check_hostname
