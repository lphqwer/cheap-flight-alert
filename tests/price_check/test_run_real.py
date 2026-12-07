"""正式執行（run_real）以本機 D1（套用全部 migrations 的 SQLite）＋假的 fli client 與假的寄信端驗證；不連網路、不寄信。"""

import hashlib
import json
import re
import smtplib
from datetime import date, timedelta
from pathlib import Path

from execution.price_check.integrations.google_flights_client import Quote
from execution.price_check.repositories.d1_http_repository import D1Error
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


class FailOnce:
    """包住 db：第一個以 ``prefix`` 開頭的 SQL 拋 D1Error（模擬 D1 HTTP API 單次失敗），其餘照常。"""

    def __init__(self, db, prefix):
        self.db, self.prefix, self.tripped = db, prefix, False

    def query(self, sql, params=None):
        if not self.tripped and sql.startswith(self.prefix):
            self.tripped = True
            raise D1Error("D1 HTTP 500: internal error")
        return self.db.query(sql, params)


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


def test_stats_count_scanned_and_skipped_legs_and_google_requests(db):
    # Ticket 10：看得出節省效果的計數
    def stats():
        return json.loads(db.query("SELECT stats_json FROM runs ORDER BY id DESC LIMIT 1")[0]["stats_json"])

    keys = ("legs_near", "legs_far", "legs_skipped_no_flight", "google_scan_calls", "google_scan_dates")
    assert real(db, FakeSender()) == 0  # 新航段：整年
    assert [stats()[k] for k in keys] == [2, 2, 0, 2, 2 * 366]

    class NoOutbound(FakeClient):
        def scan(self, departure, arrival, stops, start, end):
            return {} if departure == "TPE,TSA" else super().scan(departure, arrival, stops, start, end)

    assert real(db, FakeSender(), "evening", NOW + timedelta(hours=10), NoOutbound(QUOTES)) == 0
    assert [stats()[k] for k in keys] == [2, 0, 0, 2, 2 * 91]  # 近期 12-07~03-07；去程遠期仍有價，不算無航班
    db.query("UPDATE leg_calendars_latest SET prices_json = '{}' WHERE direction = 'outbound'")  # 模擬整張表都沒有航班
    assert real(db, FakeSender(), "evening", NOW + timedelta(days=1, hours=10)) == 0
    assert [stats()[k] for k in keys] == [1, 0, 1, 1, 91]


def test_failed_scan_round_still_records_google_scan_stats(db):
    # B-4：Google 第 2 個 scan 被擋、Kiwi 備援也失敗時，仍記下已發出的 Google 請求量
    class SecondScanBlocked(FakeClient):
        def scan(self, *args):
            if sum(q[0] == "scan" for q in self.queries) == 1:
                self.queries.append(("scan", *args))
                raise RuntimeError("429 Too Many Requests")
            return super().scan(*args)

    assert real(db, FakeSender(), client=SecondScanBlocked({}), kiwi=BlockedClient({})) == 1
    stats = json.loads(db.query("SELECT stats_json FROM runs")[0]["stats_json"])
    assert (stats["legs_near"], stats["google_scan_calls"], stats["google_scan_dates"]) == (2, 2, 2 * 366)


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
    assert all(e["source"] == "google" for e in failed)  # 掃描邊界標示來源，與底層例外類別無關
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


def test_notification_write_failure_never_causes_a_duplicate_digest(db):
    # B-1：紀錄寫不進去就不寄；重試只寄一次
    send = FakeSender()
    assert real(FailOnce(db, "INSERT INTO notifications"), send) == 1
    assert send.sent == [] and db.query("SELECT * FROM notifications") == []
    assert [e["source"] for e in events(db) if e["event"] == "run_failed"] == ["d1"]
    assert real(db, send, now=NOW + timedelta(minutes=30)) == 0
    assert len(send.sent) == 1 and len(db.query("SELECT * FROM notifications")) == 1
    assert real(db, send, "evening", NOW + timedelta(hours=10)) == 0
    assert len(send.sent) == 1  # 同一行程鍵不再寄


def test_one_digest_writes_all_its_offers_in_one_statement(db):
    two = {**QUOTES, date(2027, 1, 15): Quote(7600, ("BR",), 0, "round_trip", "https://g/15")}
    calls = []

    class Spy:
        def query(self, sql, params=None):
            calls.append(sql)
            return db.query(sql, params)

    send = FakeSender()
    assert real(Spy(), send, client=FakeClient(two)) == 0
    rows = db.query("SELECT digest_id, itinerary_key, price_twd, sent_at FROM notifications ORDER BY itinerary_key")
    assert [(r["itinerary_key"].split("|")[3], r["price_twd"]) for r in rows] == [("2027-01-10", 7500), ("2027-01-15", 7600)]
    assert len({r["digest_id"] for r in rows}) == 1 and len({r["sent_at"] for r in rows}) == 1
    assert sum(sql.startswith("INSERT INTO notifications") for sql in calls) == 1


def test_run_event_write_failure_does_not_abort_the_run(db):
    # B-3：run_started 寫入失敗，本輪仍照常查價、寄信、正確收尾
    send = FakeSender()
    assert real(FailOnce(db, "INSERT INTO run_events"), send) == 0
    assert len(send.sent) == 1
    assert [r["status"] for r in db.query("SELECT status FROM runs")] == ["success"]
    assert [e["event"] for e in events(db)] == ["digest_sent", "run_succeeded"]


def test_run_event_write_failure_still_allows_failure_alert(db):
    _insert_runs(db, "evening", "2026-12-06", ["failed", "failed"])
    send = FakeSender()
    real(db, send, client=BlockedClient({}))
    assert real(FailOnce(db, "INSERT INTO run_events"), send, now=NOW + timedelta(minutes=30), client=BlockedClient({})) == 1
    assert [m["to"] for m in send.sent] == [ADMIN]
    assert [r["status"] for r in db.query("SELECT status FROM runs ORDER BY id")][-2:] == ["failed", "failed"]


def test_quote_failures_are_logged_once_per_run_to_run_events(db):
    # A-1：即時確認失敗彙總成一筆 WARNING（source google），訊息經遮罩
    class Flaky(FakeClient):
        def quote(self, *args):
            self.queries.append(("quote", *args))
            raise RuntimeError("429 Too Many Requests for friend@example.com token=leaked")

    # 2026-12-07 核准：全部候選確認都因錯誤失敗（未提供 Kiwi＝無法接手）時本輪 failed，不靜默判成功
    assert real(db, FakeSender(), client=Flaky({})) == 1
    warn = [e for e in events(db) if e["event"] == "quote_failed"]
    assert len(warn) == 1  # 3 個候選全失敗也只寫一筆
    w = warn[0]
    assert (w["level"], w["source"], w["error_code"]) == ("WARNING", "google", "RuntimeError")
    assert "即時確認失敗 3/3 個候選" in w["message"] and "fr***@example.com" in w["message"]
    assert "friend@" not in w["message"] and "leaked" not in w["message"]
    assert json.loads(db.query("SELECT stats_json FROM runs")[0]["stats_json"])["quote_failed"] == 3


def test_workflow_schedules_main_and_retry_runs_in_utc():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.findall(r'cron: "([^"]+)"', text) == ["17 1 * * *", "47 1 * * *", "17 11 * * *", "47 11 * * *"]
    slot = ("inputs.slot || ((github.event.schedule == '17 1 * * *' || github.event.schedule == '47 1 * * *')"
            " && 'morning' || 'evening')")
    assert f"SLOT: ${{{{ {slot} }}}}" in text
    # 全域一組＋排隊：兩個 slot 不並行（不重複寄、不超過每日上限），等待中的執行不被取代
    assert re.search(r"^concurrency:\n  group: price-check\n  queue: max\b", text, re.MULTILINE)
    assert "cancel-in-progress: true" not in text
    assert "--slot \"$SLOT\"" in text and "--dry-run" not in text


# --- Kiwi（Ticket 07）：runs.source 與 confirmed_offers 的 kiwi_ 欄位 ---

class KiwiScanner(FakeClient):
    """Kiwi 備援掃描：以 FakeClient 的價格表當 Kiwi 結果；第二意見查無結果。"""

    def quote(self, *args):
        return None


def _run_and_calendar_sources(db):
    run = db.query("SELECT status, source FROM runs ORDER BY id DESC LIMIT 1")[0]
    latest = {r["source"] for r in db.query("SELECT source FROM leg_calendars_latest")}
    return run["status"], run["source"], latest


def test_runs_source_is_google_normally_and_kiwi_after_fallback_matching_the_calendars(db):
    send = FakeSender()
    assert real(db, send, kiwi=KiwiScanner({})) == 0
    assert _run_and_calendar_sources(db) == ("success", "google", {"google"})

    evening = NOW + timedelta(hours=10)
    assert real(db, send, "evening", evening, BlockedClient({}), kiwi=KiwiScanner({})) == 0  # Google 掃描被擋
    assert _run_and_calendar_sources(db) == ("success", "kiwi", {"kiwi"})
    fallback = [e for e in events(db) if e["event"] == "scan_fallback_kiwi"]
    assert [(e["level"], e["source"], e["error_code"]) for e in fallback] == [("WARNING", "google", "RuntimeError")]
    assert "friend@" not in fallback[0]["message"] and "secret-app-pw" not in fallback[0]["message"]
    assert json.loads(db.query("SELECT stats_json FROM runs ORDER BY id DESC LIMIT 1")[0]["stats_json"])["source"] == "kiwi"


def test_kiwi_fallback_scans_only_three_months_even_in_the_morning(db):
    # 2026-12-07 核准（B-3）：Kiwi 備援一律只掃 3 個月；Google 範圍不變（morning 12 個月）
    google, kiwi = BlockedClient({}), KiwiScanner({})
    assert real(db, FakeSender(), client=google, kiwi=kiwi) == 0
    assert {q[4:6] for q in google.queries if q[0] == "scan"} == {(date(2026, 12, 7), date(2027, 12, 7))}
    assert {q[4:6] for q in kiwi.queries if q[0] == "scan"} == {(date(2026, 12, 7), date(2027, 3, 7))}
    assert json.loads(db.query("SELECT stats_json FROM runs")[0]["stats_json"])["scan_months"] == 3
    google_ok = FakeClient(QUOTES)
    assert real(db, FakeSender(), "morning", NOW + timedelta(days=1), google_ok, kiwi=KiwiScanner({})) == 0
    assert json.loads(db.query("SELECT stats_json FROM runs ORDER BY id DESC LIMIT 1")[0]["stats_json"])["scan_months"] == 12


def test_runs_source_is_kiwi_when_the_kiwi_fallback_also_fails(db):
    assert real(db, FakeSender(), client=BlockedClient({}), kiwi=BlockedClient({})) == 1
    assert _run_and_calendar_sources(db) == ("failed", "kiwi", set())
    assert [e["source"] for e in events(db) if e["event"] == "run_failed"] == ["kiwi"]


def test_runs_source_stays_kiwi_when_saving_kiwi_calendars_fails(db):
    # Review B-5：已改由 Kiwi 掃描、寫價格表途中 D1 失敗時，runs.source 仍記 kiwi，錯誤事件來源保留 d1
    fault = FailOnce(db, "INSERT OR IGNORE INTO leg_calendars_daily")
    assert real(fault, FakeSender(), client=BlockedClient({}), kiwi=KiwiScanner({})) == 1
    assert _run_and_calendar_sources(db) == ("failed", "kiwi", {"kiwi"})
    assert [(e["source"], e["error_code"]) for e in events(db) if e["event"] == "run_failed"] == [("d1", "D1Error")]


THREE = {date(2027, 1, 10): Quote(7500, ("IT",), 0, "round_trip", "https://g/10"),
         date(2027, 1, 15): Quote(7600, ("IT",), 0, "round_trip", "https://g/15", self_transfer=True),  # Google 的票自行轉機
         date(2027, 1, 20): Quote(7700, ("IT",), 0, "round_trip", "https://g/20")}


class KiwiByDate:
    def __init__(self, answers):
        self.answers = answers

    def quote(self, origin, dest, return_to, depart, back, stops):
        answer = self.answers[depart]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _kiwi_columns(db):
    return [(r["depart_date"], r["kiwi_price_twd"], r["kiwi_url"], r["kiwi_self_transfer"])
            for r in db.query("SELECT depart_date, kiwi_price_twd, kiwi_url, kiwi_self_transfer FROM confirmed_offers ORDER BY depart_date")]


def test_confirmed_offers_store_kiwi_price_link_and_self_transfer_as_1_0(db):
    from execution.price_check.integrations.kiwi_mcp_client import KiwiQuote

    send = FakeSender()
    kiwi = KiwiByDate({date(2027, 1, 10): KiwiQuote(7300, "https://kiwi.com/u/a", True),
                       date(2027, 1, 15): KiwiQuote(7400, "https://kiwi.com/u/b", False),
                       date(2027, 1, 20): None})
    assert real(db, send, client=FakeClient(THREE), kiwi=kiwi) == 0
    assert _kiwi_columns(db) == [("2027-01-10", 7300, "https://kiwi.com/u/a", 1),
                                 ("2027-01-15", 7400, "https://kiwi.com/u/b", 0),  # 不是 Google 的 self_transfer
                                 ("2027-01-20", None, None, None)]  # Kiwi 查無結果＝NULL
    text = send.sent[0]["text"]
    assert "Kiwi：NT$7,300　https://kiwi.com/u/a" in text and "Kiwi：NT$7,400　https://kiwi.com/u/b" in text


def test_kiwi_failures_store_null_still_send_google_and_log_once(db):
    send = FakeSender()
    kiwi = KiwiByDate({date(2027, 1, 10): None,
                       date(2027, 1, 15): ConnectionError("mcp.kiwi.com unreachable for friend@example.com"),
                       date(2027, 1, 20): ConnectionError("mcp.kiwi.com unreachable")})
    assert real(db, send, client=FakeClient(THREE), kiwi=kiwi) == 0
    assert [c[1:] for c in _kiwi_columns(db)] == [(None, None, None)] * 3
    text = send.sent[0]["text"]
    assert all(f"https://g/{d}" in text for d in (10, 15, 20)) and "Kiwi：" not in text  # 照常以 Google 結果寄出
    warn = [e for e in events(db) if e["event"] == "kiwi_second_opinion_failed"]
    assert len(warn) == 1  # 每輪彙總一筆
    assert (warn[0]["level"], warn[0]["source"], warn[0]["error_code"]) == ("WARNING", "kiwi", "ConnectionError")
    assert "Kiwi 第二意見失敗 2/3 個行程" in warn[0]["message"] and "friend@" not in warn[0]["message"]
    assert json.loads(db.query("SELECT stats_json FROM runs")[0]["stats_json"])["kiwi_failed"] == 2


# --- 2026-12-07 核准：Google 報價因錯誤失敗時由 Kiwi 接手即時確認 ---

class QuoteBlocked(FakeClient):
    def quote(self, *args):
        self.queries.append(("quote", *args))
        raise RuntimeError("SearchParseError: no ds:1 payload")


class ScanAndQuoteBlocked(QuoteBlocked):
    def scan(self, *args):
        raise RuntimeError("SearchParseError: Priced 0 of 14 dates")


class KiwiFull(FakeClient):
    """Kiwi：掃描用 FakeClient 的價格表（特價 01-10、01-15、01-20）；報價依去程日期回傳，可為例外。"""

    def __init__(self, answers):
        super().__init__({})
        self.answers = answers

    def quote(self, origin, dest, return_to, depart, back, stops):
        self.queries.append(("quote", origin, dest, return_to, depart, back, stops))
        answer = self.answers.get(depart)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _kiwi_quote(price, url="https://kiwi.com/u/k10"):
    from execution.price_check.integrations.kiwi_mcp_client import KiwiQuote

    return KiwiQuote(price, url, False, ("TR",), 0)


def test_google_scan_and_quote_both_blocked_still_sends_a_kiwi_confirmed_digest(db):
    # 兩位 Reviewer 指定的複驗案例
    send = FakeSender()
    kiwi = KiwiFull({date(2027, 1, 10): _kiwi_quote(7300)})  # 01-15、01-20：Kiwi 查無
    assert real(db, send, client=ScanAndQuoteBlocked({}), kiwi=kiwi) == 0

    assert _run_and_calendar_sources(db) == ("success", "kiwi", {"kiwi"})
    assert len(send.sent) == 1
    text = send.sent[0]["text"]
    assert "確認來源：Kiwi（Google Flights 本輪無法查詢，價格為 Kiwi 報價）" in text and "NT$7,300" in text
    assert "Kiwi 訂票：https://kiwi.com/u/k10" in text and "Google Flights：" not in text and "Kiwi：NT$" not in text
    assert db.query("SELECT itinerary_key, price_twd, airlines, ticket_type, google_url, kiwi_price_twd, kiwi_url, kiwi_self_transfer"
                    " FROM confirmed_offers") == [
        {"itinerary_key": KEY_0110, "price_twd": 7300, "airlines": "TR", "ticket_type": "round_trip", "google_url": None,
         "kiwi_price_twd": 7300, "kiwi_url": "https://kiwi.com/u/k10", "kiwi_self_transfer": 0}]
    warn = [e for e in events(db) if e["event"] == "quote_failed"]
    assert len(warn) == 1 and "Google 即時確認失敗 3/3 個候選，其中 1 個改由 Kiwi 確認保留" in warn[0]["message"]
    stats = json.loads(db.query("SELECT stats_json FROM runs")[0]["stats_json"])
    assert (stats["quote_failed"], stats["kiwi_confirmed"], stats["kiwi_confirm_failed"]) == (3, 1, 0)


def test_only_google_quote_blocked_is_confirmed_by_kiwi(db):
    send = FakeSender()
    assert real(db, send, client=QuoteBlocked({}), kiwi=KiwiFull({date(2027, 1, 10): _kiwi_quote(7300)})) == 0
    assert _run_and_calendar_sources(db) == ("success", "google", {"google"})  # 掃描來源仍是 Google
    assert "確認來源：Kiwi" in send.sent[0]["text"]
    assert [r["google_url"] for r in db.query("SELECT google_url FROM confirmed_offers")] == [None]


def test_kiwi_quote_above_the_threshold_is_not_sent(db):
    send = FakeSender()
    kiwi = KiwiFull({date(2027, 1, 10): _kiwi_quote(9000)})  # 只便宜 10%
    assert real(db, send, client=QuoteBlocked({}), kiwi=kiwi) == 0  # Kiwi 正常查完（價格不符／查無），不算全部錯誤
    assert send.sent == [] and db.query("SELECT * FROM confirmed_offers") == []


def test_open_jaw_candidates_are_not_confirmed_by_kiwi(db):
    db.query("INSERT INTO subscriber_origins (subscriber_id, origin_id) VALUES (1, 'kaohsiung')")
    send = FakeSender()
    google, kiwi = QuoteBlocked({}), KiwiFull({d: _kiwi_quote(7000, f"https://kiwi.com/u/{d.day}") for d in
                                               (date(2027, 1, 10), date(2027, 1, 15), date(2027, 1, 20))})
    assert real(db, send, client=google, kiwi=kiwi) == 0

    assert any(q[1] != q[3] for q in google.queries if q[0] == "quote")  # 有開口候選
    assert all(q[1] == q[3] for q in kiwi.queries if q[0] == "quote")  # Kiwi 只接手去回同地
    keys = [r["itinerary_key"].split("|") for r in db.query("SELECT itinerary_key FROM confirmed_offers")]
    assert keys and all(k[0] == k[2] for k in keys)


def test_round_fails_when_every_confirmation_errors_on_google_and_kiwi(db):
    send = FakeSender()
    kiwi = KiwiFull({d: ConnectionError("kiwi down") for d in (date(2027, 1, 10), date(2027, 1, 15), date(2027, 1, 20))})
    assert real(db, send, client=QuoteBlocked({}), kiwi=kiwi) == 1
    run = db.query("SELECT status, stats_json FROM runs")[0]
    assert run["status"] == "failed" and json.loads(run["stats_json"])["kiwi_confirm_failed"] == 3
    failed = [e for e in events(db) if e["event"] == "run_failed"]
    assert [(e["source"], e["error_code"]) for e in failed] == [("google", "confirm_unavailable")]
    assert send.sent == []
