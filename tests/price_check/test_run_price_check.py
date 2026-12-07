import hashlib
import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from execution.price_check.integrations.google_flights_client import Quote
from execution.price_check.repositories.local_d1_repository import LocalD1Repository
from execution.price_check.run_price_check import main, parse_args, run_dry

MIGRATIONS = Path(__file__).parents[2] / "migrations"
NOW = datetime(2026, 12, 7, 1, 17, tzinfo=timezone.utc)  # 台灣 2026-12-07 09:17（morning）
CONFIRMED = datetime(2026, 12, 7, 1, 30, tzinfo=timezone.utc)
SITE = "http://localhost:8787"
DIPS = {date(2027, 1, 10): 2000, date(2027, 1, 15): 2000, date(2027, 1, 20): 2000}  # 去程特價日 → 組合 7000（一般 10000，便宜 30%）


class FakeClient:
    """以注入的價格表與即時確認結果取代 fli；記錄實際查詢。"""

    def __init__(self, quotes, base=5000):
        self.quotes, self.base, self.queries = quotes, base, []

    def scan(self, departure, arrival, stops, start, end):
        self.queries.append(("scan", departure, arrival, stops, start, end))
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        dips = DIPS if departure == "TPE,TSA" else {}
        return {d: dips.get(d, self.base) for d in days}

    def quote(self, origin, dest, return_to, depart, back, stops):
        self.queries.append(("quote", origin, dest, return_to, depart, back, stops))
        return self.quotes.get(depart)


@pytest.fixture
def db(tmp_path):
    with sqlite3.connect(tmp_path / "d1.sqlite") as conn:
        for f in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(f.read_text(encoding="utf-8"))
    repo = LocalD1Repository(tmp_path / "d1.sqlite")
    tokyo = repo.query("SELECT id FROM destinations WHERE city_code = 'TYO'")[0]["id"]
    ts = "2026-12-01T00:00:00Z"
    for sid, email, status in [(1, "friend@example.com", "active"), (2, "pending@example.com", "pending")]:
        repo.query("INSERT INTO subscribers (id, email, status, threshold_pct, stops, min_days, max_days, any_time, created_at, updated_at)"
                   " VALUES (?, ?, ?, 20, 'nonstop', 3, 3, 0, ?, ?)", [sid, email, status, ts, ts])
        repo.query("INSERT INTO subscriber_origins (subscriber_id, origin_id) VALUES (?, 'taipei')", [sid])
        repo.query("INSERT INTO subscriber_date_ranges (subscriber_id, start_date, end_date) VALUES (?, '2027-01-01', '2027-01-31')", [sid])
    repo.query("INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id) VALUES (1, 'JP', ?)", [tokyo])
    repo.query("INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id) VALUES (2, 'KR', NULL)")
    return repo


QUOTES = {
    date(2027, 1, 10): Quote(7500, ("IT",), 0, "round_trip", "https://www.google.com/travel/flights/booking?tfs=ok"),
    date(2027, 1, 15): None,  # 即時確認查不到
    date(2027, 1, 20): Quote(9000, ("BR",), 0, "round_trip", "https://www.google.com/travel/flights/booking?tfs=late"),  # 只便宜 10%
}


def test_dry_run_scans_only_subscribed_legs_and_writes_confirmed_offers_to_outbox(db, tmp_path):
    client = FakeClient(QUOTES)
    files = run_dry(db, client, "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)

    scans = [q[1:4] for q in client.queries if q[0] == "scan"]
    assert sorted(scans) == [("NRT,HND", "TPE,TSA", "nonstop"), ("TPE,TSA", "NRT,HND", "nonstop")]  # pending 的韓國不查
    assert {(q[4], q[5]) for q in client.queries if q[0] == "scan"} == {(date(2026, 12, 7), date(2027, 12, 7))}
    assert sorted(q[4] for q in client.queries if q[0] == "quote") == sorted(DIPS)

    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    assert "To: friend@example.com" in text and "List-Unsubscribe: <" in text
    assert "2027-01-10" in text and "NT$7,500" in text and "https://www.google.com/travel/flights/booking?tfs=ok" in text
    assert "確認時間：2026-12-07 09:30（台灣時間）" in text
    assert "2027-01-15" not in text and "2027-01-20" not in text and "tfs=late" not in text

    token = re.search(r"/manage\?token=([A-Za-z0-9_-]{43})\n", text).group(1)
    assert text.count(f"{SITE}/manage?token={token}") == 3  # 管理、取消、List-Unsubscribe
    rows = db.query("SELECT token_hash, subscriber_id, created_at FROM manage_tokens")
    assert rows == [{"token_hash": hashlib.sha256(token.encode()).hexdigest(), "subscriber_id": 1, "created_at": "2026-12-07T01:17:00Z"}]

    latest = db.query("SELECT direction, origin_id, stops, source, prices_json, scanned_at FROM leg_calendars_latest ORDER BY direction")
    assert [(r["direction"], r["origin_id"], r["stops"], r["source"], r["scanned_at"]) for r in latest] == [
        ("outbound", "taipei", "nonstop", "google", "2026-12-07T01:17:00Z"), ("return", "taipei", "nonstop", "google", "2026-12-07T01:17:00Z")]
    prices = json.loads(latest[0]["prices_json"])
    assert len(prices) == 366 and prices["2027-01-10"] == 2000 and prices["2026-12-07"] == 5000
    assert db.query("SELECT scan_date, prices_json FROM leg_calendars_daily WHERE direction = 'outbound'") == [
        {"scan_date": "2026-12-07", "prices_json": latest[0]["prices_json"]}]


def test_second_round_same_day_updates_latest_but_keeps_first_daily(db, tmp_path):
    run_dry(db, FakeClient(QUOTES), "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)
    evening = NOW + timedelta(hours=10)  # 台灣 19:17，同一天
    run_dry(db, FakeClient({}, base=6000), "evening", evening, tmp_path / "outbox", SITE, clock=lambda: evening, log=lambda _: None)

    latest = db.query("SELECT prices_json, scanned_at FROM leg_calendars_latest WHERE direction = 'return'")[0]
    assert json.loads(latest["prices_json"])["2027-01-01"] == 6000 and latest["scanned_at"] == "2026-12-07T11:17:00Z"
    daily = db.query("SELECT prices_json FROM leg_calendars_daily WHERE direction = 'return'")
    assert len(daily) == 1 and json.loads(daily[0]["prices_json"])["2027-01-01"] == 5000


def test_newly_subscribed_country_yields_candidates_on_the_next_run(db, tmp_path):
    run_dry(db, FakeClient(QUOTES), "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)
    db.query("UPDATE subscribers SET status = 'active' WHERE id = 2")  # 從未查過的韓國（勾整個國家）
    client = FakeClient(QUOTES)
    run_dry(db, client, "evening", NOW + timedelta(hours=10), tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)

    scanned = {q[2] for q in client.queries if q[0] == "scan" and q[1] == "TPE,TSA"}
    assert scanned == {"NRT,HND", "ICN,GMP", "PUS", "CJU"}
    assert {q[2] for q in client.queries if q[0] == "quote"} >= {"ICN,GMP", "PUS", "CJU"}  # 不需歷史即產生候選


def test_quote_error_drops_only_that_candidate(db, tmp_path):
    class Flaky(FakeClient):
        def quote(self, origin, dest, return_to, depart, back, stops):
            if depart == date(2027, 1, 10):
                raise RuntimeError("blocked")
            return super().quote(origin, dest, return_to, depart, back, stops)

    ok = {**QUOTES, date(2027, 1, 15): Quote(7600, ("IT",), 0, "round_trip", "https://g/15")}
    logs = []
    files = run_dry(db, Flaky(ok), "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=logs.append)
    text = files[0].read_text(encoding="utf-8")
    assert "2027-01-15" in text and "2027-01-10" not in text
    assert any("即時確認失敗" in line and "2027-01-10" in line for line in logs)


def test_no_offers_writes_no_mail_and_no_token(db, tmp_path):
    files = run_dry(db, FakeClient({}), "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)
    assert files == [] and db.query("SELECT * FROM manage_tokens") == []


def test_local_d1_picks_the_most_recently_used_wrangler_file(tmp_path):
    d1 = tmp_path / "databases/v3/d1/miniflare-D1DatabaseObject"
    d1.mkdir(parents=True)
    for name, mtime in [("metadata.sqlite", 300), ("old.sqlite", 100), ("current.sqlite", 200)]:
        (d1 / name).touch()
        os.utime(d1 / name, (mtime, mtime))
    assert LocalD1Repository.from_data_root(tmp_path).path == d1 / "current.sqlite"
    with pytest.raises(RuntimeError):
        LocalD1Repository.from_data_root(tmp_path / "empty")


def test_parses_slot_and_dry_run():
    args = parse_args(["--slot", "evening", "--dry-run"])
    assert (args.slot, args.dry_run) == ("evening", True)


def test_rejects_unknown_slot():
    with pytest.raises(SystemExit):
        parse_args(["--slot", "noon"])


def test_real_run_is_not_available_yet(capsys):
    assert main(["--slot", "morning"]) == 2  # 寄信與寫正式 D1 屬 Ticket 06
    assert "Ticket 06" in capsys.readouterr().err


def test_dry_run_requires_project_data_root(monkeypatch, capsys):
    monkeypatch.delenv("PROJECT_DATA_ROOT", raising=False)
    assert main(["--slot", "morning", "--dry-run"]) == 2
    assert "PROJECT_DATA_ROOT" in capsys.readouterr().err
