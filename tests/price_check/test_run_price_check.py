import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from execution.price_check.integrations.google_flights_client import Quote
from execution.price_check.repositories.local_d1_repository import LocalD1Repository, miniflare_file_name, wrangler_database_id
from execution.price_check.run_price_check import main, parse_args, run_dry
from execution.price_check.services.itinerary_composer import add_months
from execution.price_check.services.route_planner import Leg
from execution.price_check.services.scan_planner import far_scan_due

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
    assert "Kiwi" not in files[0].read_text(encoding="utf-8")  # 未提供 Kiwi：不查第二意見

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

    assert "台北（TPE,TSA） → 東京 → 台北（TPE,TSA）" in text and "東京 NT$7,500 起" in text  # 鍵用 city_code，信中顯示中文名
    # 試跑不產生真 token：連結只有無效的預覽佔位值，manage_tokens 不寫入
    assert text.count(f"{SITE}/manage?token=dry-run-preview") == 3  # 管理、取消、List-Unsubscribe
    assert re.findall(r"token=([^&\s>]+)", text) == ["dry-run-preview"] * 3
    assert db.query("SELECT * FROM manage_tokens") == []

    latest = db.query("SELECT direction, origin_id, stops, source, prices_json, scanned_at FROM leg_calendars_latest ORDER BY direction")
    assert [(r["direction"], r["origin_id"], r["stops"], r["source"], r["scanned_at"]) for r in latest] == [
        ("outbound", "taipei", "nonstop", "google", "2026-12-07T01:17:00Z"), ("return", "taipei", "nonstop", "google", "2026-12-07T01:17:00Z")]
    prices = json.loads(latest[0]["prices_json"])
    assert len(prices) == 366 and prices["2027-01-10"] == 2000 and prices["2026-12-07"] == 5000
    assert db.query("SELECT scan_date, prices_json FROM leg_calendars_daily WHERE direction = 'outbound'") == [
        {"scan_date": "2026-12-07", "prices_json": latest[0]["prices_json"]}]


def test_evening_scans_only_the_next_three_months(db, tmp_path):
    first = FakeClient({})
    run_dry(db, first, "evening", NOW - timedelta(hours=14), tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)
    assert {(q[4], q[5]) for q in first.queries if q[0] == "scan"} == {(date(2026, 12, 6), date(2027, 12, 6))}  # 新航段掃整年
    client = FakeClient(QUOTES)
    files = run_dry(db, client, "evening", NOW + timedelta(hours=10), tmp_path / "outbox", SITE, clock=lambda: CONFIRMED,
                    log=lambda _: None)
    assert {(q[4], q[5]) for q in client.queries if q[0] == "scan"} == {(date(2026, 12, 7), date(2027, 3, 7))}
    assert len(files) == 1  # 3 個月內的特價照常找到


# --- Ticket 10：近期／遠期分開掃、合併價格表、無航班降頻 ---

TPE_TYO = Leg("TPE,TSA", "TYO", "nonstop", "outbound")


class ScriptedClient(FakeClient):
    """依 (出發, 抵達) 回傳固定價格表（只取掃描範圍內的日期）；``failed`` 模擬 fli 有日期沒載入。"""

    def __init__(self, tables, failed=0, quotes=None):
        super().__init__(quotes or {})
        self.tables, self.failed = tables, failed

    def scan(self, departure, arrival, stops, start, end):
        self.queries.append(("scan", departure, arrival, stops, start, end))
        self.last_scan_failed_dates = self.failed
        return {d: p for d, p in self.tables.get((departure, arrival), {}).items() if start <= d <= end}


def _latest(db, direction="outbound"):
    row = db.query("SELECT prices_json, scanned_at FROM leg_calendars_latest WHERE direction = ?", [direction])
    return ({date.fromisoformat(d): p for d, p in json.loads(row[0]["prices_json"]).items()}, row[0]["scanned_at"]) if row else None


def _day(n, slot="morning"):
    return NOW + timedelta(days=n, hours=0 if slot == "morning" else 10)


def _dry(db, tmp_path, client, now, slot="morning", logs=None):
    return run_dry(db, client, slot, now, tmp_path / "outbox", SITE, clock=lambda: now,
                   log=(logs.append if logs is not None else lambda _: None))


def test_far_range_is_scanned_once_a_week_in_the_morning_and_merged(db, tmp_path):
    _dry(db, tmp_path, FakeClient({}), _day(0))  # 新航段：整年
    far_days = []
    for n in range(1, 15):
        for slot in ("morning", "evening"):
            client = FakeClient({}, base=5000 + n)
            _dry(db, tmp_path, client, _day(n, slot), slot)
            ends = {q[5] for q in client.queries if q[0] == "scan" and q[1] == "TPE,TSA"}
            today = date(2026, 12, 7) + timedelta(days=n)
            assert ends in ({add_months(today, 3)}, {add_months(today, 12)})  # 近期每輪都掃
            if ends == {add_months(today, 12)}:
                assert slot == "morning" and far_scan_due(TPE_TYO, today)
                far_days.append(n)
    assert len(far_days) == 2 and far_days[1] - far_days[0] == 7

    prices, _ = _latest(db)
    today = date(2026, 12, 21)
    assert min(prices) == today  # 過去的日期已清掉
    assert max(prices) == add_months(date(2026, 12, 7) + timedelta(days=far_days[1]), 12)  # 遠期尾端到最近一次輪到遠期那天的 12 個月
    assert prices[today] == 5014 and prices[add_months(today, 3)] == 5014  # 近期＝今天 evening 的掃描
    assert prices[add_months(today, 3) + timedelta(days=1)] == 5000 + far_days[1]  # 遠期＝最近一次輪到遠期那天


def test_merge_drops_dates_that_lost_their_price_within_the_scanned_range(db, tmp_path):
    full = {date(2026, 12, 7) + timedelta(days=i): 5000 for i in range(366)}
    _dry(db, tmp_path, ScriptedClient({("TPE,TSA", "NRT,HND"): full, ("NRT,HND", "TPE,TSA"): full}), _day(0))
    sold_out = {d: p for d, p in full.items() if d != date(2027, 1, 5)}
    _dry(db, tmp_path, ScriptedClient({("TPE,TSA", "NRT,HND"): sold_out, ("NRT,HND", "TPE,TSA"): full}), _day(0, "evening"),
         "evening")
    prices, _ = _latest(db)
    assert date(2027, 1, 5) not in prices and date(2027, 1, 6) in prices and date(2027, 6, 1) in prices


def test_leg_without_flights_is_skipped_for_seven_days_then_rescanned_for_the_whole_year(db, tmp_path):
    back = {date(2027, 1, 1) + timedelta(days=i): 5000 for i in range(60)}
    tables = {("NRT,HND", "TPE,TSA"): back}  # 去程沒有航班
    logs = []
    _dry(db, tmp_path, ScriptedClient(tables), _day(0), logs=logs)
    assert _latest(db) == ({}, "2026-12-07T01:17:00Z")  # 正常回應、0 天有價格：空表＝無航班

    for n in range(0, 7):
        for slot in ("morning", "evening"):
            if (n, slot) == (0, "morning"):
                continue
            client, logs = ScriptedClient(tables), []
            _dry(db, tmp_path, client, _day(n, slot), slot, logs)
            assert [q[1] for q in client.queries if q[0] == "scan"] == ["NRT,HND"], (n, slot)  # 只掃回程
            assert any("TPE,TSA→TYO nonstop：跳過（無航班，2026-12-14 morning 重試）" in line for line in logs)
    client = ScriptedClient(tables)
    _dry(db, tmp_path, client, _day(7), "morning")  # 7 天後的 morning 再試整年（遠期可能已開航）
    assert {q[5] for q in client.queries if q[1] == "TPE,TSA"} == {date(2027, 12, 14)}

    tables[("TPE,TSA", "NRT,HND")] = {date(2027, 1, 10): 2000}
    client = ScriptedClient(tables)
    _dry(db, tmp_path, client, _day(8, "evening"), "evening")  # 7 天後重試的那一輪仍無航班 → 再等 7 天
    assert [q[1] for q in client.queries] == ["NRT,HND"]
    _dry(db, tmp_path, client, _day(14), "morning")
    assert _latest(db)[0] == {date(2027, 1, 10): 2000}  # 掃到價格就恢復正常
    client = ScriptedClient(tables)
    _dry(db, tmp_path, client, _day(14, "evening"), "evening")
    assert sorted(q[1] for q in client.queries) == ["NRT,HND", "TPE,TSA"]


def test_partial_load_failure_with_no_prices_is_not_treated_as_no_flights(db, tmp_path):
    _dry(db, tmp_path, ScriptedClient({}, failed=3), _day(0))  # fli 部分日期沒載入、其餘沒有航班（回空、不拋錯）
    far = db.query("SELECT far_scanned_at FROM leg_calendars_latest")
    assert [r["far_scanned_at"] for r in far] == [None, None]  # 空表但沒有遠期基線：不算無航班
    client = ScriptedClient({})
    _dry(db, tmp_path, client, _day(0, "evening"), "evening")
    assert {q[5] for q in client.queries} == {date(2027, 3, 7)}  # 沒被跳過；evening 只掃近期
    client = ScriptedClient({})
    _dry(db, tmp_path, client, _day(1))
    assert {q[5] for q in client.queries} == {date(2027, 12, 8)}  # 下一個 morning 補查整年
    logs = []
    _dry(db, tmp_path, ScriptedClient({}), _day(1, "evening"), "evening", logs)
    assert any("跳過（無航班，2026-12-15 morning 重試）" in line for line in logs)  # 這次完整載入且沒有航班，才記為無航班


def test_seasonal_leg_with_far_prices_only_keeps_being_scanned(db, tmp_path):
    summer = {date(2027, 7, 1) + timedelta(days=i): 6000 for i in range(30)}  # 近期沒有、遠期有
    tables = {("TPE,TSA", "NRT,HND"): summer, ("NRT,HND", "TPE,TSA"): summer}
    _dry(db, tmp_path, ScriptedClient(tables), _day(0))
    client = ScriptedClient(tables)
    _dry(db, tmp_path, client, _day(0, "evening"), "evening")
    assert len(client.queries) == 2 and _latest(db)[0] == summer  # 近期 0 天有價但遠期有：不算無航班、遠期保留


def test_kiwi_round_on_a_new_leg_leads_to_a_full_google_scan_next_morning(db, tmp_path):
    _run(db, tmp_path, BlockedGoogle({}), KiwiScanner({}))  # 新航段第一次就遇到 Kiwi 備援：只有 3 個月
    client = FakeClient({})
    _dry(db, tmp_path, client, _day(0, "evening"), "evening")
    assert {q[5] for q in client.queries if q[0] == "scan"} == {date(2027, 3, 7)}  # evening 只掃近期（組合也只用近期）
    client = FakeClient({})
    _dry(db, tmp_path, client, _day(1))
    assert {q[5] for q in client.queries if q[0] == "scan"} == {date(2027, 12, 8)}  # 下一個 morning 補建遠期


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


def test_cities_with_the_same_chinese_name_stay_separate(db, tmp_path):
    for code in ("PDX", "PWM"):
        db.query("INSERT INTO destinations (country_code, country_name_zh, country_sort, city_code, city_name_zh, airport_codes,"
                 " sort_order) VALUES ('US', '美國', 99, ?, '波特蘭', ?, 1)", [code, code])
    pdx = db.query("SELECT id FROM destinations WHERE city_code = 'PDX'")[0]["id"]
    db.query("DELETE FROM subscriber_destinations WHERE subscriber_id = 1")
    db.query("INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id) VALUES (1, 'US', ?)", [pdx])
    client = FakeClient({})
    run_dry(db, client, "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)

    assert sorted(q[1:3] for q in client.queries if q[0] == "scan") == [("PDX", "TPE,TSA"), ("TPE,TSA", "PDX")]
    assert {r["destination_id"] for r in db.query("SELECT destination_id FROM leg_calendars_latest")} == {pdx}


def test_city_code_equal_to_an_origin_airport_code_keeps_leg_direction(db, tmp_path):
    # 回歸（Review r2）：目的地 city_code KHH 與出發機場群 KHH 相同時，回程 KHH→TPE,TSA 不可被當成去程
    db.query("INSERT INTO destinations (country_code, country_name_zh, country_sort, city_code, city_name_zh, airport_codes,"
             " sort_order) VALUES ('TW', '台灣', 99, 'KHH', '高雄', 'KHH', 1)")
    khh = db.query("SELECT id FROM destinations WHERE city_code = 'KHH'")[0]["id"]
    db.query("UPDATE subscriber_destinations SET country_code = 'TW', destination_id = ? WHERE subscriber_id = 1", [khh])
    client = FakeClient({})
    run_dry(db, client, "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)

    assert sorted(q[1:3] for q in client.queries if q[0] == "scan") == [("KHH", "TPE,TSA"), ("TPE,TSA", "KHH")]
    assert db.query("SELECT direction, origin_id, destination_id FROM leg_calendars_latest ORDER BY direction") == [
        {"direction": "outbound", "origin_id": "taipei", "destination_id": khh},
        {"direction": "return", "origin_id": "taipei", "destination_id": khh}]


def test_no_offers_writes_no_mail_and_no_token(db, tmp_path):
    files = run_dry(db, FakeClient({}), "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED, log=lambda _: None)
    assert files == [] and db.query("SELECT * FROM manage_tokens") == []


# --- Kiwi（Ticket 07）---

def _kiwi_body(name):
    return json.loads((Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8"))["structured_content"]


def _run(db, tmp_path, client, kiwi, logs=None):
    return run_dry(db, client, "morning", NOW, tmp_path / "outbox", SITE, clock=lambda: CONFIRMED,
                   log=(logs.append if logs is not None else lambda _: None), kiwi=kiwi)


def test_confirmed_offer_carries_kiwi_price_and_link_into_the_dry_run_mail(db, tmp_path):
    from execution.price_check.integrations.kiwi_mcp_client import KiwiMcpClient

    # 錄好的 TPE→NRT 12/25~12/30 回應，日期改成本測試唯一確認保留的候選（台北往返東京 2027-01-10~01-12）
    raw = json.dumps(_kiwi_body("kiwi_search_flight_roundtrip.json"))
    body = json.loads(raw.replace("2026-12-25", "2027-01-10").replace("2026-12-30", "2027-01-12"))
    calls = []
    kiwi = KiwiMcpClient(call=lambda args: calls.append(args) or body, sleep=lambda _: None, log=lambda _: None)
    files = _run(db, tmp_path, FakeClient(QUOTES), kiwi)

    # 主流程傳給 Kiwi 的航線、日期、轉機類別與候選一致（Review r1 B-2）；confirmed_offers 欄位見 test_run_real
    assert [(a["flyFrom"], a["flyTo"], a["departureDate"], a["returnDate"], a["max_sector_stopovers"]) for a in calls] == [
        ("TPE,TSA", "NRT,HND", "10/01/2027", "12/01/2027", 0)]
    text = files[0].read_text(encoding="utf-8")
    assert "Kiwi：NT$8,292　https://kiwi.com/u/vdcktntg4g" in text and "自行轉機" not in text
    assert "token=dry-run-preview" in text and db.query("SELECT * FROM manage_tokens") == []  # 試跑行為不變


def test_kiwi_self_transfer_adds_the_warning(db, tmp_path):
    from execution.price_check.integrations.kiwi_mcp_client import KiwiQuote

    db.query("UPDATE subscribers SET stops = 'one_stop' WHERE id = 1")
    asked = []

    class Kiwi:  # 自行轉機的判定由 test_kiwi_mcp_client 以 fixture 測試；這裡驗證主流程的參數與信件
        def quote(self, *args):
            asked.append(args)
            return KiwiQuote(7200, "https://kiwi.com/u/st", True)

    files = _run(db, tmp_path, FakeClient(QUOTES), Kiwi())
    assert asked == [("TPE,TSA", "NRT,HND", "TPE,TSA", date(2027, 1, 10), date(2027, 1, 12), "one_stop")]
    text = files[0].read_text(encoding="utf-8")
    assert text.count("⚠ 自行轉機") == 1 and "⚠ 自行轉機（Kiwi 的票）" in text  # Google 的票不是自行轉機


def test_kiwi_failure_still_sends_the_google_result(db, tmp_path):
    class Down:
        def quote(self, *a):
            raise ConnectionError("mcp.kiwi.com unreachable")

    logs = []
    files = _run(db, tmp_path, FakeClient(QUOTES), Down(), logs)
    text = files[0].read_text(encoding="utf-8")
    assert "NT$7,500" in text and "tfs=ok" in text and "Kiwi" not in text
    assert any("Kiwi 第二意見失敗" in line for line in logs)


class BlockedGoogle(FakeClient):
    def scan(self, *a):
        raise RuntimeError("SearchParseError: Priced 0 of 14 dates")


class KiwiScanner(FakeClient):
    """以 FakeClient 的價格表當 Kiwi 掃描結果；第二意見查無結果。"""

    def quote(self, *a):
        return None


def test_google_scan_failure_switches_the_round_to_kiwi_scan(db, tmp_path):
    kiwi, logs = KiwiScanner({}), []
    files = _run(db, tmp_path, BlockedGoogle(QUOTES), kiwi, logs)

    assert "資料來源：kiwi" in logs  # 正式執行寫入 runs.source（test_run_real）
    assert sorted(q[1:4] for q in kiwi.queries if q[0] == "scan") == [("NRT,HND", "TPE,TSA", "nonstop"), ("TPE,TSA", "NRT,HND", "nonstop")]
    assert "2027-01-10" in files[0].read_text(encoding="utf-8")  # Kiwi 價格表產生候選，照常即時確認
    assert {(r["source"]) for r in db.query("SELECT source FROM leg_calendars_latest")} == {"kiwi"}
    assert {(r["source"]) for r in db.query("SELECT source FROM leg_calendars_daily")} == {"kiwi"}
    assert any("改由 Kiwi 掃描" in line for line in logs)


def test_dry_run_uses_kiwi_confirmation_and_fails_when_every_confirmation_errors(db, tmp_path):
    # 2026-12-07 核准：試跑與正式路徑一致
    from execution.price_check.integrations.kiwi_mcp_client import KiwiQuote

    class Blocked(BlockedGoogle):
        def quote(self, *a):
            raise RuntimeError("SearchParseError: no ds:1 payload")

    class Kiwi(FakeClient):
        def __init__(self, answer):
            super().__init__({})
            self.answer = answer

        def quote(self, *a):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    files = _run(db, tmp_path, Blocked({}), Kiwi(KiwiQuote(7300, "https://kiwi.com/u/d", False, ("TR",), 0)))
    text = files[0].read_text(encoding="utf-8")
    assert "確認來源：Kiwi" in text and "Kiwi 訂票：https://kiwi.com/u/d" in text and "Google Flights：" not in text
    with pytest.raises(RuntimeError, match="即時確認都因錯誤失敗"):
        _run(db, tmp_path, Blocked({}), Kiwi(ConnectionError("kiwi down")))


def test_round_fails_when_google_and_kiwi_scans_both_fail(db, tmp_path):
    with pytest.raises(RuntimeError):
        _run(db, tmp_path, BlockedGoogle(QUOTES), BlockedGoogle({}))
    with pytest.raises(RuntimeError):  # 未提供 Kiwi：維持原行為
        _run(db, tmp_path, BlockedGoogle(QUOTES), None)
    assert db.query("SELECT * FROM leg_calendars_latest") == []


def test_local_d1_uses_the_file_wrangler_derives_from_database_id(tmp_path):
    # 實測：wrangler 對 database_id 146e13d7-… 建立的本機檔名就是 109edebb…
    assert miniflare_file_name("146e13d7-9cea-413a-b0d5-79968372244d") == \
        "109edebb79f19ce408daa5f5a74945e72aae15ad806024c2f61d9001c5acfae4.sqlite"
    assert wrangler_database_id() == "146e13d7-9cea-413a-b0d5-79968372244d"  # backend/wrangler.toml
    d1 = tmp_path / "databases/v3/d1/miniflare-D1DatabaseObject"
    d1.mkdir(parents=True)
    current, stale = miniflare_file_name("current-id"), miniflare_file_name("stale-id")
    for name, mtime in [(current, 100), (stale, 200)]:  # 舊庫較新也不會被選中
        (d1 / name).touch()
        os.utime(d1 / name, (mtime, mtime))
    assert LocalD1Repository.from_data_root(tmp_path, "current-id").path == d1 / current
    with pytest.raises(RuntimeError):
        LocalD1Repository.from_data_root(tmp_path, "missing-id")
    assert sorted(p.name for p in d1.iterdir()) == sorted([current, stale])  # 找不到時不建立新檔


def test_parses_slot_and_dry_run():
    args = parse_args(["--slot", "evening", "--dry-run"])
    assert (args.slot, args.dry_run) == ("evening", True)


def test_rejects_unknown_slot():
    with pytest.raises(SystemExit):
        parse_args(["--slot", "noon"])


def test_real_run_requires_secrets(monkeypatch, capsys):
    monkeypatch.delenv("CF_API_TOKEN", raising=False)
    assert main(["--slot", "morning"]) == 2  # 缺機密時不連 D1、不寄信
    assert "CF_API_TOKEN" in capsys.readouterr().err


def test_dry_run_requires_project_data_root(monkeypatch, capsys):
    monkeypatch.delenv("PROJECT_DATA_ROOT", raising=False)
    assert main(["--slot", "morning", "--dry-run"]) == 2
    assert "PROJECT_DATA_ROOT" in capsys.readouterr().err


# --- Ticket 10 Review r3 ---

def test_heavy_load_failure_on_a_fresh_baseline_still_rescans_the_far_range_next_morning(db, tmp_path):
    # B-6：前一天才建立基線，輪到遠期那天 25% 沒載入 → 隔天 morning 一定補查（不等逾期）
    k = next(n for n in range(1, 8) if far_scan_due(TPE_TYO, _today(n)))
    _dry(db, tmp_path, FakeClient({}), _day(k - 1))
    client = PartialClient(4)
    _dry(db, tmp_path, client, _day(k))
    assert ("TPE,TSA", add_months(_today(k), 12)) in _scan_ends(client)
    client = FakeClient({})
    _dry(db, tmp_path, client, _day(k + 1))
    assert ("TPE,TSA", add_months(_today(k + 1), 12)) in _scan_ends(client)


def test_long_unsubscribed_seasonal_leg_emptied_by_an_evening_near_scan_is_rescanned_next_morning(db, tmp_path):
    # A-5：表內只剩過期價格、遠期基線很舊；evening 近期乾淨回空 → 不能當成剛確認無航班而跳過 7 天
    _dry(db, tmp_path, FakeClient({}), _day(-400))
    summer = {date(2027, 7, 1) + timedelta(days=i): 6000 for i in range(30)}
    tables = {("TPE,TSA", "NRT,HND"): summer, ("NRT,HND", "TPE,TSA"): summer}
    _dry(db, tmp_path, ScriptedClient(tables), _day(0, "evening"), "evening")
    assert _latest(db)[0] == {}
    client = ScriptedClient(tables)
    _dry(db, tmp_path, client, _day(1))
    assert _scan_ends(client) == {("TPE,TSA", date(2027, 12, 8)), ("NRT,HND", date(2027, 12, 8))}
    assert _latest(db)[0] == summer


# --- Ticket 10 Review r2 ---

class PartialClient(FakeClient):
    """每 ``every`` 個日期有 1 個沒載入（fli 回傳其餘日期、只記 warning）。"""

    def __init__(self, every):
        super().__init__({})
        self.every = every

    def scan(self, departure, arrival, stops, start, end):
        self.queries.append(("scan", departure, arrival, stops, start, end))
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        lost = set(days[::self.every])
        self.last_scan_failed_dates = len(lost)
        return {d: self.base for d in days if d not in lost}


@pytest.mark.parametrize("every", [20, 4])  # 約 5%（大致完整）、25%（明顯被限流）沒載入
def test_partial_load_failures_cause_at_most_one_full_year_scan_per_leg_per_day(db, tmp_path, every):
    full = []  # (出發, 第幾天, 時段, 第幾次)
    for n in range(15):
        for slot, attempt in (("morning", 1), ("morning", 2), ("evening", 1)):  # 第 2 個 morning＝同時段重試輪
            client = PartialClient(every)
            _dry(db, tmp_path, client, _day(n, slot) + timedelta(minutes=30 * (attempt - 1)), slot)
            full += [(q[1], n, slot, attempt) for q in client.queries if q[0] == "scan" and q[5] == add_months(_today(n), 12)]
    assert all((slot, attempt) == ("morning", 1) for _, _, slot, attempt in full)  # evening、重試輪都不掃整年
    assert len(full) == len({(dep, n) for dep, n, *_ in full})  # 每航段每天最多 1 次
    for dep, leg in (("TPE,TSA", TPE_TYO), ("NRT,HND", RETURN_TYO)):
        days = [n for d, n, *_ in full if d == dep]
        if every == 20:  # 大致完整＝完成本週期：首日之後一週只掃一次遠期
            assert days == [0] + [n for n in range(1, 15) if far_scan_due(leg, _today(n))]
        else:  # 明顯被限流：每天只在 morning 補查一次
            assert days == list(range(15))


def test_first_build_with_heavy_load_failure_keeps_near_prices_and_retries_the_far_range_next_morning(db, tmp_path):
    client = PartialClient(4)
    _dry(db, tmp_path, client, _day(0, "evening"), "evening")  # 新航段：整年，但 25% 沒載入
    assert len(_latest(db)[0]) > 0  # 近期價格先寫入
    client = PartialClient(4)
    _dry(db, tmp_path, client, _day(0, "evening") + timedelta(minutes=30), "evening")
    assert _scan_ends(client) == {("TPE,TSA", date(2027, 3, 7)), ("NRT,HND", date(2027, 3, 7))}  # evening 不反覆整年
    client = FakeClient({})
    _dry(db, tmp_path, client, _day(1))
    assert _scan_ends(client) == {("TPE,TSA", date(2027, 12, 8)), ("NRT,HND", date(2027, 12, 8))}  # 下一個 morning 補查


# --- Ticket 10 Review r1 ---

RETURN_TYO = Leg("TYO", "TPE,TSA", "nonstop", "return")


def _today(n):
    return date(2026, 12, 7) + timedelta(days=n)


def _scan_ends(client):
    return {(q[1], q[5]) for q in client.queries if q[0] == "scan"}


def _legacy_row(db, direction, prices, scanned_at):
    """Ticket 10 之前的查價程式寫入的列（只有 0001 的欄位）。"""
    tyo = db.query("SELECT id FROM destinations WHERE city_code = 'TYO'")[0]["id"]
    db.query("INSERT INTO leg_calendars_latest (direction, origin_id, destination_id, stops, source, prices_json, scanned_at)"
             " VALUES (?, 'taipei', ?, 'nonstop', 'google', ?, ?)",
             [direction, tyo, json.dumps({d.isoformat(): p for d, p in prices.items()}), scanned_at])
    return tyo


def test_calendars_written_before_ticket_10_are_rebuilt_with_a_full_year_scan(db, tmp_path):
    # B-1：舊版部分日期失敗後寫入的空表、舊版 evening 只有 3 個月的表，都不能當成新版已建立的基線
    for slot in ("morning", "evening"):
        db.query("DELETE FROM leg_calendars_latest")
        _legacy_row(db, "outbound", {}, "2026-12-06T11:17:00Z")
        tyo = _legacy_row(db, "return", {_today(-1) + timedelta(days=i): 5000 for i in range(91)}, "2026-12-06T11:17:00Z")
        db.query("INSERT OR IGNORE INTO leg_calendars_daily (scan_date, direction, origin_id, destination_id, stops, source,"
                 " prices_json, scanned_at) VALUES ('2026-12-06', 'return', 'taipei', ?, 'nonstop', 'google', '{}', ?)",
                 [tyo, "2026-12-06T01:17:00Z"])
        client = FakeClient({})
        _dry(db, tmp_path, client, _day(0, slot), slot)
        assert _scan_ends(client) == {("TPE,TSA", date(2027, 12, 7)), ("NRT,HND", date(2027, 12, 7))}, slot
    assert len(db.query("SELECT * FROM leg_calendars_daily WHERE scan_date = '2026-12-06'")) == 1  # 歷史保留


@pytest.mark.parametrize("failed,next_full", [(1, 7), (100, 1)])  # 沒載入 ≤10%：下次輪值才更新；>10%：隔天 morning 補查
def test_far_scan_with_unloaded_dates_keeps_old_prices_until_the_next_full_scan(db, tmp_path, failed, next_full):
    # B-2／B-5：遠期 6 月只有 7 個出發日（1 個特價）；有日期沒載入時不能當成售罄刪掉
    db.query("UPDATE subscribers SET any_time = 1 WHERE id = 1")
    june = {date(2027, 6, 1) + timedelta(days=i): 5000 for i in range(7)} | {date(2027, 6, 4): 2000}
    back = {_today(0) + timedelta(days=i): 5000 for i in range(400)}
    quotes = {date(2027, 6, 4): Quote(7500, ("IT",), 0, "round_trip", "https://g/0604")}
    sold_out = {d: p for d, p in june.items() if d != date(2027, 6, 2)}

    def run(n, table, failed=0):
        client = ScriptedClient({("TPE,TSA", "NRT,HND"): table, ("NRT,HND", "TPE,TSA"): back}, failed, quotes)
        _dry(db, tmp_path, client, _day(n))
        return client

    run(0, june)
    k = next(n for n in range(1, 8) if far_scan_due(TPE_TYO, _today(n)))
    run(k, june)  # 輪到遠期，完整載入
    client = run(k + 7, sold_out, failed)  # 下次輪到遠期：6/2 沒載入
    assert date(2027, 6, 2) in _latest(db)[0]  # 保留舊價，6 月仍有 7 個日期
    assert date(2027, 6, 4) in [q[4] for q in client.queries if q[0] == "quote"]  # 特價仍是候選
    for n in range(k + 8, k + 7 + next_full):  # 下一次整年掃描之前只掃近期，舊價仍在
        assert ("TPE,TSA", add_months(_today(n), 3)) in _scan_ends(run(n, sold_out))
        assert date(2027, 6, 2) in _latest(db)[0]
    client = run(k + 7 + next_full, sold_out)  # 這次完整載入整年，6/2 真的售罄才清掉
    assert ("TPE,TSA", add_months(_today(k + 7 + next_full), 12)) in _scan_ends(client)
    assert date(2027, 6, 2) not in _latest(db)[0]
    assert not [q for q in client.queries if q[0] == "quote"]  # 剩 6 個日期：一般價格不判斷


def test_changing_a_destinations_airports_discards_its_old_calendars(db, tmp_path):
    # B-3：同一目的地 ID 換機場清單後，舊機場的空表（無航班）與遠期價格都不能沿用
    back = {_today(0) + timedelta(days=i): 5000 for i in range(366)}
    _dry(db, tmp_path, ScriptedClient({("NRT,HND", "TPE,TSA"): back}), _day(0))  # 去程無航班
    db.query("UPDATE destinations SET airport_codes = 'NRT' WHERE city_code = 'TYO'")
    near = {d: 6000 for d in back if d <= date(2027, 3, 8)}
    client = ScriptedClient({("TPE,TSA", "NRT"): near, ("NRT", "TPE,TSA"): near})
    logs = []
    _dry(db, tmp_path, client, _day(1, "evening"), "evening", logs)
    assert _scan_ends(client) == {("TPE,TSA", date(2027, 12, 8)), ("NRT", date(2027, 12, 8))}
    assert _latest(db, "return")[0] == {d: p for d, p in near.items() if d >= _today(1)}  # 舊機場的遠期價格不留
    assert any("機場清單已變更" in line for line in logs)


class DipClient(FakeClient):
    def __init__(self, quotes, dips):
        super().__init__(quotes)
        self.dips = dips

    def scan(self, departure, arrival, stops, start, end):
        self.queries.append(("scan", departure, arrival, stops, start, end))
        dips = self.dips if departure == "TPE,TSA" else {}
        return {start + timedelta(days=i): dips.get(start + timedelta(days=i), self.base) for i in range((end - start).days + 1)}


FAR_DIPS = {date(2027, 6, 10): 2000, date(2027, 6, 15): 2000, date(2027, 6, 20): 2000}


def test_far_candidates_come_from_the_merged_calendar_only_in_the_morning(db, tmp_path):
    # A-1：3 個月之後的特價
    db.query("UPDATE subscribers SET any_time = 1 WHERE id = 1")
    quotes = {d: Quote(7500, ("IT",), 0, "round_trip", f"https://g/{d}") for d in FAR_DIPS}
    _dry(db, tmp_path, DipClient(quotes, FAR_DIPS), _day(0))  # 新航段：整年
    n = next(n for n in range(1, 8) if not far_scan_due(TPE_TYO, _today(n)) and not far_scan_due(RETURN_TYO, _today(n)))

    morning = DipClient(quotes, {})
    _dry(db, tmp_path, morning, _day(n))  # 非遠期日：只掃近期
    assert {q[5] for q in morning.queries if q[0] == "scan"} == {add_months(_today(n), 3)}
    assert {q[4] for q in morning.queries if q[0] == "quote"} == set(FAR_DIPS)  # 遠期候選來自合併表

    evening = DipClient(quotes, FAR_DIPS)
    _dry(db, tmp_path, evening, _day(n, "evening"), "evening")
    assert not [q for q in evening.queries if q[0] == "quote"]  # evening 只用近期

    google, kiwi = BlockedGoogle(quotes), KiwiScanner({})
    run_dry(db, google, "morning", _day(n + 1), tmp_path / "outbox", SITE, clock=lambda: _day(n + 1), log=lambda _: None, kiwi=kiwi)
    assert not [q for q in google.queries + kiwi.queries if q[0] == "quote" and q[4] in FAR_DIPS]  # Kiwi 備援輪只用近期
    assert _latest(db)[0][date(2027, 6, 10)] == 2000  # Kiwi 合併後遠期價格仍保留
