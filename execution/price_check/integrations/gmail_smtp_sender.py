"""Gmail 小號 SMTP（smtplib，465 TLS，應用程式密碼）寄彙整信與失敗通知信；沿用 scripts/smoke/gmail_python 已驗證的流程。

- ``send(to, subject, text, headers)``：純文字 UTF-8 信，``headers`` 原樣加入（例如 ``List-Unsubscribe``）。
- 同一輪的多封信共用一條已登入的連線（避免短時間內反覆登入）；寄送失敗時關閉連線並拋出例外，下一封重新連線。
- 寄完呼叫 ``close()``。
"""

import smtplib
import ssl
from collections.abc import Callable, Mapping
from email import policy
from email.message import EmailMessage
from email.utils import formataddr, formatdate

FROM_NAME = "便宜機票通知"  # 與 Worker 寄出的信相同
# 預設 78 字元會把無空白的長標頭（List-Unsubscribe 網址）改寫成 =?utf-8?q?…?=，信箱就認不出連結；放寬到 SMTP 上限 998
POLICY = policy.SMTP.clone(max_line_length=998)


def _connect() -> smtplib.SMTP:
    return smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, context=ssl.create_default_context())


class GmailSmtpSender:
    def __init__(self, user: str, app_password: str, connect: Callable[[], smtplib.SMTP] = _connect) -> None:
        self._user, self._password, self._connect = user, app_password, connect
        self._smtp: smtplib.SMTP | None = None

    def send(self, to: str, subject: str, text: str, headers: Mapping[str, str] | None = None) -> None:
        msg = EmailMessage(policy=POLICY)
        msg["From"] = formataddr((FROM_NAME, self._user))
        msg["To"] = to
        msg["Subject"] = subject
        msg["Date"] = formatdate(usegmt=True)
        for k, v in (headers or {}).items():
            msg[k] = v
        msg.set_content(text, cte="base64")  # 同 Worker；長網址不受 SMTP 單行長度限制
        try:
            if self._smtp is None:
                smtp = self._connect()
                smtp.login(self._user, self._password)
                self._smtp = smtp
            self._smtp.send_message(msg)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._smtp is not None:
            try:
                self._smtp.quit()
            except Exception:  # noqa: BLE001 信已交付；關閉失敗不影響結果
                pass
            self._smtp = None
