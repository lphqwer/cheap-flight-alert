"""冒煙測試：以 smtplib + Gmail 應用程式密碼寄一封測試信給 ADMIN_EMAIL。

需要環境變數 GMAIL_USER、GMAIL_APP_PASSWORD、ADMIN_EMAIL。
執行：uv run python -m scripts.smoke.gmail_python
"""

import os
import smtplib
import ssl
import sys
from datetime import datetime, timezone
from email.message import EmailMessage


def main() -> int:
    missing = [k for k in ("GMAIL_USER", "GMAIL_APP_PASSWORD", "ADMIN_EMAIL") if not os.environ.get(k)]
    if missing:
        print(f"結論：不成立：缺少環境變數 {', '.join(missing)}")
        return 1
    msg = EmailMessage()
    msg["From"] = os.environ["GMAIL_USER"]
    msg["To"] = os.environ["ADMIN_EMAIL"]
    msg["Subject"] = "[cheap-flight-alert] 冒煙測試（Python smtplib）"
    msg.set_content(f"這是 Python smtplib 寄出的測試信。\n時間（UTC）：{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, context=ssl.create_default_context()) as smtp:
            smtp.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
            smtp.send_message(msg)
    except Exception as e:  # noqa: BLE001
        print(f"結論：不成立：{type(e).__name__}: {e}")
        return 1
    print("結論：成立：測試信已交給 Gmail SMTP，請到 ADMIN_EMAIL 收件匣確認")
    return 0


if __name__ == "__main__":
    sys.exit(main())
