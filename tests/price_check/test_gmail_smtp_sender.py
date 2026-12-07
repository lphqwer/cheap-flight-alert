import smtplib
from email import message_from_bytes, policy

import pytest

from execution.price_check.integrations.gmail_smtp_sender import GmailSmtpSender

UNSUB = "<https://cheap-flight-alert.example.workers.dev/manage?token=" + "A" * 43 + "&action=unsubscribe>"


class FakeSMTP:
    def __init__(self, log, fail=False):
        self.log, self.fail = log, fail

    def login(self, user, password):
        self.log.append(("login", user, password))

    def send_message(self, msg):
        if self.fail:
            raise smtplib.SMTPServerDisconnected("gone")
        self.log.append(("send", msg.as_bytes()))

    def quit(self):
        self.log.append(("quit",))


def test_reuses_one_login_and_keeps_long_headers_intact():
    log = []
    sender = GmailSmtpSender("bot@gmail.com", "app-pw", connect=lambda: FakeSMTP(log))
    sender.send("friend@example.com", "便宜機票通知：東京 NT$7,500 起", "內文 https://g/" + "x" * 200 + "\n", {"List-Unsubscribe": UNSUB})
    sender.send("other@example.com", "s", "t")
    sender.close()

    assert [e[0] for e in log] == ["login", "send", "send", "quit"]
    raw = log[1][1]
    assert f"List-Unsubscribe: {UNSUB}".encode() in raw  # 沒被折行或編碼成 =?utf-8?q?
    msg = message_from_bytes(raw, policy=policy.default)
    assert msg["To"] == "friend@example.com" and msg["Subject"] == "便宜機票通知：東京 NT$7,500 起"
    assert msg["From"].addresses[0].display_name == "便宜機票通知" and msg["From"].addresses[0].addr_spec == "bot@gmail.com"
    assert msg["Content-Transfer-Encoding"] == "base64" and msg.get_content().replace("\r\n", "\n") == "內文 https://g/" + "x" * 200 + "\n"
    assert all(len(line) <= 998 for line in raw.split(b"\r\n"))


def test_reconnects_after_a_failed_send():
    log, conns = [], iter([True, False])
    sender = GmailSmtpSender("bot@gmail.com", "app-pw", connect=lambda: FakeSMTP(log, fail=next(conns)))
    with pytest.raises(smtplib.SMTPServerDisconnected):
        sender.send("a@example.com", "s", "t")
    sender.send("a@example.com", "s", "t")
    assert [e[0] for e in log] == ["login", "quit", "login", "send"]
