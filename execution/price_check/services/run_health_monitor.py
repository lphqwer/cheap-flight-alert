"""查價健康判斷（純函式）：重試是否直接結束、第幾次嘗試、是否寄失敗通知給管理者。

輸入
- ``runs``：同一時段（``slot`` + 台灣日期 ``slot_date``）的 ``runs`` 列，dict 至少含 ``status``、``attempt``。

規則
- 該時段已有 ``success`` → 重試直接結束（``succeeded``）。
- 時段失敗＝有紀錄且沒有任何 ``success``（中途被終止、停在 ``running`` 的也算）；完全沒有紀錄（例如排程沒觸發）不算。
- 失敗通知：本輪失敗、且是重試（第 2 次嘗試；即主排程與重試都失敗＝該時段失敗一次），而上一個時段也失敗
  → 連續 2 個時段失敗，寄一次通知。手動再補跑的第 3 次以後不重複通知。
"""

from collections.abc import Iterable, Mapping
from datetime import date, timedelta

RETRY_ATTEMPT = 2
SLOT_TIMES = {"morning": "09:17", "evening": "19:17"}  # 台灣時間


def previous_slot(slot: str, slot_date: date) -> tuple[str, date]:
    return ("evening", slot_date - timedelta(days=1)) if slot == "morning" else ("morning", slot_date)


def succeeded(runs: Iterable[Mapping]) -> bool:
    return any(r["status"] == "success" for r in runs)


def failed(runs: Iterable[Mapping]) -> bool:
    runs = list(runs)
    return bool(runs) and not succeeded(runs)


def next_attempt(runs: Iterable[Mapping]) -> int:
    return max((r["attempt"] for r in runs), default=0) + 1


def should_alert(attempt: int, previous_runs: Iterable[Mapping]) -> bool:
    """本輪失敗時呼叫。"""
    return attempt == RETRY_ATTEMPT and failed(previous_runs)


def compose_failure_alert(slot: str, slot_date: date, error_code: str, message: str) -> tuple[str, str]:
    """回傳 (主旨, 內文)。``message`` 須已遮罩（``run_event_logger.redact``）。"""
    prev, prev_date = previous_slot(slot, slot_date)
    subject = f"[便宜機票通知] 查價連續 2 個時段失敗（{slot_date} {slot}）"
    text = (
        "查價已連續 2 個時段失敗（每個時段含 30 分鐘後的重試）：\n"
        f"- 上一個時段：{prev_date} {prev}（台灣時間 {SLOT_TIMES[prev]}）\n"
        f"- 本時段：{slot_date} {slot}（台灣時間 {SLOT_TIMES[slot]}），主排程與重試都失敗\n"
        f"- 本輪錯誤：{error_code}：{message}\n\n"
        "請到 GitHub Actions 的 price-check workflow 查看執行紀錄，或在後台「查價狀態」查看 runs 與 run_events。\n"
    )
    return subject, text
