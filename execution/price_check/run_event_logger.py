"""正式 Log：唯一寫入 D1 ``run_events`` 的入口（保留 90 天，每輪收尾清除）。

每則訊息寫入前一律經 ``redact``：email 遮罩成 ``le***@gmail.com``、連結中的 ``token=`` 值換成 ``***``、
傳入的機密值（Gmail 應用程式密碼、Cloudflare API token）換成 ``***``，並截斷長度（不存完整外部回應）。
同一則訊息也印到 stdout（GitHub Actions 執行紀錄）；寫入 D1 失敗時只印出、不拋出，不中止查價。
"""

import re
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone

from execution.price_check.repositories.d1_http_repository import D1Error

RETENTION_DAYS = 90
MAX_MESSAGE = 500
EMAIL = re.compile(r"([A-Za-z0-9._%+-]{1,2})[A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
TOKEN = re.compile(r"(token=)[^&\s>\"']+", re.IGNORECASE)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return TOKEN.sub(r"\1***", EMAIL.sub(r"\1***@\2", text))[:MAX_MESSAGE]


def error_source(e: BaseException) -> str:
    """外部服務失敗的來源，供 ``run_events.source``。呼叫外部服務的邊界可在例外上標 ``source``（例如掃描標 google）。"""
    if getattr(e, "source", None):
        return e.source
    if isinstance(e, D1Error):
        return "d1"
    if type(e).__module__.startswith("smtplib"):
        return "gmail"
    return "price_check"


class RunEventLogger:
    def __init__(self, db, run_id: int | None, clock: Callable[[], datetime], echo: Callable[[str], None] = print,
                 secrets: Iterable[str] = ()) -> None:
        self._db, self._run_id, self._clock, self._echo = db, run_id, clock, echo
        self._secrets = tuple(secrets)

    def _write(self, level: str, event: str, message: str, source: str, error_code: str | None) -> None:
        message = redact(message, self._secrets)
        self._echo(f"[{level}] {event}（{source}）：{message}")
        try:
            self._db.query("INSERT INTO run_events (timestamp, level, event, source, message, error_code, run_id)"
                           " VALUES (?, ?, ?, ?, ?, ?, ?)", [_iso(self._clock()), level, event, source, message, error_code, self._run_id])
        except Exception as e:  # noqa: BLE001 Log 寫不進 D1 不能中止查價或收尾；只留在 Actions 執行紀錄
            self._echo(f"[ERROR] run_events 寫入失敗：{type(e).__name__}: {redact(str(e), self._secrets)}")

    def info(self, event: str, message: str, source: str = "price_check") -> None:
        self._write("INFO", event, message, source, None)

    def warning(self, event: str, message: str, source: str = "price_check", error_code: str | None = None) -> None:
        self._write("WARNING", event, message, source, error_code)

    def error(self, event: str, message: str, source: str = "price_check", error_code: str | None = None) -> None:
        self._write("ERROR", event, message, source, error_code)

    def purge(self, now: datetime) -> None:
        try:
            self._db.query("DELETE FROM run_events WHERE timestamp < ?", [_iso(now - timedelta(days=RETENTION_DAYS))])
        except Exception as e:  # noqa: BLE001 下一輪會再清
            self._echo(f"[ERROR] run_events 清除失敗：{type(e).__name__}: {redact(str(e), self._secrets)}")
