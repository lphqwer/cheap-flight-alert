"""正式執行（run_real）以本機 D1（套用全部 migrations 的 SQLite）＋假的 fli client 與假的寄信端驗證；不連網路、不寄信。"""

import hashlib
import json
import re
import smtplib
from datetime import date, timedelta
from pathlib import Path

from execution.price_check.integrations.google_flights_client import Quote
from execution.price_check.run_price_check import run_real
from tests.price_check.test_run_price_check import NOW, QUOTES, SITE, FakeClient, db  # noqa: F401 db 是 fixture

ADMIN = "owner@example.com"
KEY_0110 = "TPE,TSA|TYO|TPE,TSA|2027-01-10|2027-01-12|nonstop"
WORKFLOW = Path(__file__).parents[2] / ".github" / "workflows" / "price-check.yml"


class FakeSender:
    def __init__(self, fail_to=()):
        self.sent, self.fail_to = [], set(fail_to)

    def __call__(self, to, subject, text, headers):
        if to in self.fail_to:
            raise smtplib.SMTPRecipientsRefused({to: (550, f"5.1.1 {to} no such user".encode())})
        self.sent.append({"to": to, "subject": subject, "text": text, "headers": headers})


class BlockedClient(FakeClient):
    def scan(self, *args):
        self.queries.append(("scan", *args))
        raise RuntimeError("Google blocked request for friend@example.com token=leaked secret-app-pw")


def real(db, send, slot="morning", now=NOW, client=None, **kw):
    return run_real(db, client or FakeClient(QUOTES), send, slot, now, SITE, ADMIN, clock=lambda: now + timedelta(minutes=13),
                    log=lambda _: None, secrets=("secret-app-pw",), **kw)


def events(db):
    return db.query("SELECT level, event, source, message, error_code, run_id FROM run_events ORDER BY id")


def test_sends_one_digest_with_working_manage_links_and_records_everything(db):
    send = FakeSender()
    assert real(db, send) == 0

    assert len(send.sent) == 1
    mail = send.sent[0]
    assert mail["to"] == "friend@example.com" and "NT$7,500" in mail["text"] and "2027-01-10" in mail["text"]
    tokens = re.findall(r"token=([A-Za-z0-9_-]+)", mail["text"] + mail["headers"]["List-Unsubscribe"])
    assert len(tokens) == 3 and len(set(tokens)) == 1 and len(tokens[0]) == 43  # 管理、取消、List-Unsubscribe 同一個新 token
    token = tokens[0]
    assert f"管理訂閱：{SITE}/manage?token={token}\n" in mail["text"]
    assert f"取消訂閱：{SITE}/manage?token={token}&action=unsubscribe\n" in mail["text"]
    # 04 的驗證方式：SELECT subscriber_id FROM manage_tokens WHERE token_hash = sha256(token)
    assert db.query("SELECT subscriber_id FROM manage_tokens WHERE token_hash = ?",
                    [hashlib.sha256(token.encode()).hexdigest()]) == [{"subscriber_id": 1}]

    run = db.query("SELECT id, slot, slot_date, attempt, status, source, stats_json, started_at, finished_at FROM runs")
    assert len(run) == 1
    run = run[0]
    assert (run["slot"], run["slot_date"], run["attempt"], run["status"], run["source"]) == ("morning", "2026-12-07", 1, "success", "google")
    assert run["started_at"] == "2026-12-07T01:17:00Z" and run["finished_at"] == "2026-12-07T01:30:00Z"
    stats = json.loads(run["stats_json"])
    assert stats["legs"] == 2 and stats["scan_months"] == 12 and stats["mail_sent"] == 1 and stats["mail_failed"] == 0
    assert stats["offers"] == 1 and "duration_s" in stats

    offers = db.query("SELECT id, run_id, itinerary_key, price_twd, typical_price_twd, airlines, ticket_type, google_url FROM confirmed_offers")
    assert [(o["itinerary_key"], o["price_twd"], o["typical_price_twd"], o["airlines"], o["ticket_type"]) for o in offers] == [
        (KEY_0110, 7500, 10000, "IT", "round_trip")]
    assert db.query("SELECT subscriber_id, run_id, offer_id, itinerary_key, price_twd, sent_at FROM notifications") == [
        {"subscriber_id": 1, "run_id": run["id"], "offer_id": offers[0]["id"], "itinerary_key": KEY_0110, "price_twd": 7500,
         "sent_at": "2026-12-07T01:30:00Z"}]

    ev = events(db)
    assert [e["event"] for e in ev] == ["run_started", "digest_sent", "run_succeeded"]
    assert all(e["run_id"] == run["id"] for e in ev)
    text = json.dumps(ev, ensure_ascii=False)
    assert "fr***@example.com" in text and "friend@" not in text and token not in text


def test_retry_after_success_ends_immediately(db):
    send = FakeSender()
    real(db, send)
    retry_client = BlockedClient({})
    assert real(db, send, now=NOW + timedelta(minutes=30), client=retry_client) == 0

    assert retry_client.queries == [] and len(send.sent) == 1
    assert [(r["attempt"], r["status"]) for r in db.query("SELECT attempt, status FROM runs ORDER BY id")] == [(1, "success"), (2, "skipped")]
    assert events(db)[-1]["event"] == "run_skipped"


def test_same_itinerary_is_resent_only_when_at_least_5_percent_cheaper(db):
    send = FakeSender()
    real(db, send)  # 7500 寄出
    cheaper_by_less = {**QUOTES, date(2027, 1, 10): Quote(7126, ("IT",), 0, "round_trip", "https://g/a")}  # 7126 > 7500×95%
    assert real(db, send, "evening", NOW + timedelta(hours=10), FakeClient(cheaper_by_less)) == 0
    assert len(send.sent) == 1
    cheaper_by_5 = {**QUOTES, date(2027, 1, 10): Quote(7125, ("IT",), 0, "round_trip", "https://g/b")}  # 剛好 95%
    assert real(db, send, "morning", NOW + timedelta(days=1), FakeClient(cheaper_by_5)) == 0
    assert len(send.sent) == 2 and "NT$7,125" in send.sent[1]["text"]


def test_daily_limit_of_two_digests_counts_retry_rounds(db):
    db.query("INSERT INTO notifications (subscriber_id, digest_id, itinerary_key, price_twd, sent_at)"
             " VALUES (1, 'earlier', 'TPE,TSA|TYO|TPE,TSA|2027-01-03|2027-01-05|nonstop', 6000, '2026-12-07T00:05:00Z')")  # 台灣同一天
    send = FakeSender()
    assert real(db, send, client=BlockedClient({})) == 1  # 主排程失敗
    assert real(db, send, now=NOW + timedelta(minutes=30)) == 0  # 重試寄出當天第 2 封
    assert len(send.sent) == 1
    cheaper = {**QUOTES, date(2027, 1, 10): Quote(6000, ("IT",), 0, "round_trip", "https://g/c")}
    assert real(db, send, "evening", NOW + timedelta(hours=10), FakeClient(cheaper)) == 0
    assert len(send.sent) == 1  # 當天已 2 封


def _insert_runs(db, slot, slot_date, statuses):
    for attempt, status in enumerate(statuses, 1):
        db.query("INSERT INTO runs (slot, slot_date, attempt, status, started_at) VALUES (?, ?, ?, ?, '2026-12-06T11:17:00Z')",
                 [slot, slot_date, attempt, status])


def test_alerts_admin_when_main_and_retry_fail_after_a_failed_previous_slot(db):
    _insert_runs(db, "evening", "2026-12-06", ["failed", "running"])  # 重試中途被終止也算失敗
    send = FakeSender()
    assert real(db, send, client=BlockedClient({})) == 1
    assert send.sent == []  # 主排程失敗只重試，不通知
    assert real(db, send, now=NOW + timedelta(minutes=30), client=BlockedClient({})) == 1

    assert [m["to"] for m in send.sent] == [ADMIN]
    alert = send.sent[0]
    assert "連續 2 個時段失敗" in alert["subject"] and "2026-12-06 evening" in alert["text"] and "RuntimeError" in alert["text"]
    assert "friend@example.com" not in alert["text"] and "leaked" not in alert["text"] and "secret-app-pw" not in alert["text"]

    runs = db.query("SELECT attempt, status, stats_json FROM runs WHERE slot_date = '2026-12-07' ORDER BY attempt")
    assert [(r["attempt"], r["status"]) for r in runs] == [(1, "failed"), (2, "failed")]
    assert all("duration_s" in json.loads(r["stats_json"]) for r in runs)
    ev = events(db)
    failed = [e for e in ev if e["event"] == "run_failed"]
    assert len(failed) == 2 and all(e["level"] == "ERROR" and e["error_code"] == "RuntimeError" for e in failed)
    assert [e["event"] for e in ev][-1] == "failure_alert_sent"
    text = json.dumps(ev, ensure_ascii=False)
    assert "fr***@example.com" in text and "ow***@example.com" in text
    assert "friend@" not in text and "owner@" not in text and "leaked" not in text and "secret-app-pw" not in text


def test_no_alert_when_previous_slot_succeeded_or_never_ran(db):
    send = FakeSender()
    real(db, send, client=BlockedClient({}))
    real(db, send, now=NOW + timedelta(minutes=30), client=BlockedClient({}))  # 上一時段沒有紀錄（例如剛上線）
    _insert_runs(db, "morning", "2026-12-08", ["failed", "failed"])  # 不相干的時段
    real(db, send, "evening", NOW + timedelta(hours=10), BlockedClient({}))
    real(db, send, "evening", NOW + timedelta(hours=10, minutes=30), BlockedClient({}))
    assert len(send.sent) == 1 and send.sent[0]["to"] == ADMIN  # 只有 evening（上一個 morning 失敗）通知

    send2 = FakeSender()
    _insert_runs(db, "evening", "2026-12-08", ["success"])
    real(db, send2, "morning", NOW + timedelta(days=2), BlockedClient({}))
    real(db, send2, "morning", NOW + timedelta(days=2, minutes=30), BlockedClient({}))
    assert send2.sent == []  # 上一個時段（12-08 evening）成功


def test_mail_failure_fails_the_run_and_the_retry_resends(db):
    assert real(db, FakeSender(fail_to={"friend@example.com"})) == 1
    assert db.query("SELECT * FROM notifications") == []
    ev = [e for e in events(db) if e["event"] == "mail_send_failed"]
    assert len(ev) == 1 and ev[0]["source"] == "gmail" and ev[0]["error_code"] == "SMTPRecipientsRefused"
    assert "fr***@example.com" in ev[0]["message"] and "friend@" not in ev[0]["message"]

    send = FakeSender()
    assert real(db, send, now=NOW + timedelta(minutes=30)) == 0
    assert len(send.sent) == 1 and len(db.query("SELECT * FROM notifications")) == 1


def test_purges_run_events_older_than_90_days(db):
    for ts in ("2026-09-08T01:16:59Z", "2026-09-08T01:17:00Z"):  # NOW − 90 天 = 2026-09-08T01:17:00Z
        db.query("INSERT INTO run_events (timestamp, level, event, source, message) VALUES (?, 'INFO', 'old', 'price_check', 'x')", [ts])
    real(db, FakeSender())
    assert [e["timestamp"] for e in db.query("SELECT timestamp FROM run_events WHERE event = 'old'")] == ["2026-09-08T01:17:00Z"]


def test_workflow_schedules_main_and_retry_runs_in_utc():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.findall(r'cron: "([^"]+)"', text) == ["17 1 * * *", "47 1 * * *", "17 11 * * *", "47 11 * * *"]
    assert "github.event.schedule == '17 1 * * *' || github.event.schedule == '47 1 * * *') && 'morning' || 'evening'" in text
    assert "--slot \"$SLOT\"" in text and "--dry-run" not in text and "cancel-in-progress: false" in text
