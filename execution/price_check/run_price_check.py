"""查價入口（GitHub Actions workflow ``price-check`` 執行）。

- 正式執行：Google Flights 掃描 → 即時確認 → 寄彙整信（Gmail 小號），讀寫正式 D1（HTTP API）；
  ``runs``／``run_events``／``confirmed_offers``／``notifications``／``manage_tokens`` 留紀錄。
  同一時段（台灣日期＋slot）已成功時直接結束（重試排程用）；主排程與重試都失敗、且上一個時段也失敗時寄失敗通知給管理者。
  需要環境變數 ``REAL_RUN_ENV``。
- ``--dry-run``：以本機 D1（``$PROJECT_DATA_ROOT/databases``）跑完整一輪，彙整信寫成檔案到
  ``$PROJECT_DATA_ROOT/temporary/outbox/``，不寄信、不連正式 D1、不寫 manage_tokens／runs。
- 掃描排程（Ticket 10）：近期每輪掃、遠期每航段每週只在 morning 掃一次、無航班航段 7 天內不掃、新航段掃整年，
  價格表合併而非覆寫（``services/scan_planner.py``）。組合範圍：morning 12 個月、evening 近期 3 個月；
  Kiwi 備援掃描不分時段只掃 ``KIWI_SCAN_MONTHS`` 個月。
- 即時確認時 Google 報價拋錯的候選由 Kiwi 接手確認；有候選但全部都因錯誤確認不到時本輪失敗（2026-12-07 核准）。
- Kiwi（Ticket 07）：每個確認保留的行程附 Kiwi 第二意見；Google 掃描失敗時整輪改由 Kiwi 掃描，
  ``RoundResult.source`` 為本輪價格表實際來源（正式執行寫入 ``runs.source``）。
執行：uv run --env-file .env python -m execution.price_check.run_price_check --slot morning [--dry-run]
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from execution.price_check.repositories import run_records
from execution.price_check.run_event_logger import RunEventLogger, error_source, redact
from execution.price_check.services import run_health_monitor as health
from execution.price_check.services.candidate_selector import select_candidates
from execution.price_check.services.digest_composer import compose_digest
from execution.price_check.services.itinerary_composer import HORIZON_MONTHS, RoundTrip, add_months, compose_round_trips
from execution.price_check.services.live_price_confirmer import confirm_candidates
from execution.price_check.services.route_planner import Destination, Leg, Subscription, plan_legs
from execution.price_check.services.scan_planner import (NEAR_SCAN_MONTHS, StoredCalendar, far_scan_complete, merge_calendar,
                                                         scan_end)
from execution.price_check.services.subscription_matcher import TAIPEI, ConfirmedOffer, Notification, match_offers
from execution.price_check.services.typical_price_calculator import typical_prices

LOCAL_SITE = "http://localhost:8787"  # wrangler dev 預設網址；未設 SITE_BASE_URL 時信中連結指向本機
DRY_RUN_TOKEN = "dry-run-preview"  # 不是 43 字元 token、manage_tokens 也沒有它的雜湊，連結必定無效
KIWI_SCAN_MONTHS = 3  # 2026-12-07 核准：Kiwi 備援掃描不分時段只掃 3 個月（整年每航段約 140 秒）
REAL_RUN_ENV = ("CF_ACCOUNT_ID", "CF_D1_DATABASE_ID", "CF_API_TOKEN", "GMAIL_USER", "GMAIL_APP_PASSWORD", "ADMIN_EMAIL",
                "SITE_BASE_URL")
CONFIRM_UNAVAILABLE = "所有候選的即時確認都因錯誤失敗（Google 報價失敗，Kiwi 也失敗或無法接手）"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="便宜機票查價")
    parser.add_argument("--slot", required=True, choices=["morning", "evening"], help="查價時段")
    parser.add_argument("--dry-run", action="store_true", help="信件寫入 <Data Root>/temporary/outbox/，不寄信、不寫正式資料庫")
    return parser.parse_args(argv)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_destinations(db) -> tuple[list[Destination], dict[str, dict]]:
    """回傳 (目的地清單, {city_code: 該列})。城市以唯一的 city_code 識別（行程鍵也用它），中文名只供信件顯示。"""
    rows = db.query("SELECT id, country_code, city_code, city_name_zh, airport_codes, enabled FROM destinations")
    return ([Destination(r["country_code"], r["city_code"], r["airport_codes"], bool(r["enabled"])) for r in rows],
            {r["city_code"]: r for r in rows})


def load_subscriptions(db) -> list[Subscription]:
    """active 訂閱者與其條件明細。"""
    origins: dict[int, list[str]] = {}
    for r in db.query("SELECT so.subscriber_id, o.airport_codes FROM subscriber_origins so JOIN origins o ON o.id = so.origin_id"
                      " ORDER BY o.sort_order"):
        origins.setdefault(r["subscriber_id"], []).append(r["airport_codes"])
    countries: dict[int, list[str]] = {}
    cities: dict[int, list[str]] = {}
    for r in db.query("SELECT sd.subscriber_id, sd.country_code, d.city_code FROM subscriber_destinations sd"
                      " LEFT JOIN destinations d ON d.id = sd.destination_id"):
        if r["city_code"] is None:  # destination_id 為 NULL＝勾整個國家
            countries.setdefault(r["subscriber_id"], []).append(r["country_code"])
        else:
            cities.setdefault(r["subscriber_id"], []).append(r["city_code"])
    ranges: dict[int, list[tuple[date, date]]] = {}
    for r in db.query("SELECT subscriber_id, start_date, end_date FROM subscriber_date_ranges"):
        ranges.setdefault(r["subscriber_id"], []).append((date.fromisoformat(r["start_date"]), date.fromisoformat(r["end_date"])))
    rows = db.query("SELECT id, email, status, threshold_pct, max_price_twd, stops, min_days, max_days, any_time"
                    " FROM subscribers WHERE status = 'active' ORDER BY id")
    return [Subscription(
        id=r["id"], email=r["email"], status=r["status"], origins=tuple(origins.get(r["id"], ())),
        countries=tuple(countries.get(r["id"], ())), cities=tuple(cities.get(r["id"], ())),
        date_ranges=tuple(ranges.get(r["id"], ())), anytime=bool(r["any_time"]), min_days=r["min_days"],
        max_days=r["max_days"], stops=r["stops"], threshold_pct=r["threshold_pct"], price_cap=r["max_price_twd"],
    ) for r in rows]


def load_notifications(db) -> list[Notification]:
    # shortcut: 讀整張表；寄信紀錄量大到拖慢查價時，改為只讀近 13 個月（行程鍵的日期不會更早）
    return [Notification(r["subscriber_id"], r["itinerary_key"], r["price_twd"], datetime.fromisoformat(r["sent_at"]))
            for r in db.query("SELECT subscriber_id, itinerary_key, price_twd, sent_at FROM notifications")]


def load_calendars(db, origin_ids: dict[str, str], cities: dict[str, dict]) -> dict[Leg, StoredCalendar]:
    """``leg_calendars_latest`` 全部航段（每航段一列，量小）。"""
    origins = {v: k for k, v in origin_ids.items()}
    city_codes = {row["id"]: code for code, row in cities.items()}
    stored = {}
    for r in db.query("SELECT direction, origin_id, destination_id, stops, source, prices_json, scanned_at, airports,"
                      " far_scanned_at FROM leg_calendars_latest"):
        ends = (origins[r["origin_id"]], city_codes[r["destination_id"]])
        leg = Leg(*(ends if r["direction"] == "outbound" else ends[::-1]), r["stops"], r["direction"])
        stored[leg] = StoredCalendar({date.fromisoformat(d): p for d, p in json.loads(r["prices_json"]).items()},
                                     r["source"], datetime.fromisoformat(r["scanned_at"]), r["airports"],
                                     r["far_scanned_at"] and datetime.fromisoformat(r["far_scanned_at"]))
    return stored


def save_calendar(db, leg: Leg, prices: dict[date, int], origin_ids: dict[str, str],
                  cities: dict[str, dict], scan_date: date, scanned_at: str, source: str = "google",
                  airports: str | None = None, far_scanned_at: str | None = None) -> None:
    """寫入最新價格表（合併後的整張表）；同一台灣日期的第一輪另存每日歷史（之後同日的輪次不覆蓋）。

    ``source``＝本次掃描的來源：掃描範圍內的日期來自它；範圍外保留的日期可能來自較早的 Google 掃描。
    ``airports``、``far_scanned_at`` 見 migrations/0007（只存在 latest）。
    """
    key = [leg.direction, origin_ids[leg.origin], cities[leg.city]["id"], leg.stops]
    prices_json = json.dumps({d.isoformat(): p for d, p in sorted(prices.items())}, separators=(",", ":"))
    db.query("INSERT INTO leg_calendars_latest (direction, origin_id, destination_id, stops, source, prices_json, scanned_at,"
             " airports, far_scanned_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (direction, origin_id, destination_id, stops)"
             " DO UPDATE SET source = excluded.source, prices_json = excluded.prices_json, scanned_at = excluded.scanned_at,"
             " airports = excluded.airports, far_scanned_at = excluded.far_scanned_at",
             [*key, source, prices_json, scanned_at, airports, far_scanned_at])
    db.query("INSERT OR IGNORE INTO leg_calendars_daily (scan_date, direction, origin_id, destination_id, stops, source,"
             " prices_json, scanned_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
             [scan_date.isoformat(), *key, source, prices_json, scanned_at])


@dataclass
class RoundResult:
    """一輪查價到即時確認為止的結果（試跑與正式執行共用）。"""
    subs: list[Subscription]
    destinations: list[Destination]
    cities: dict[str, dict]  # {city_code: destinations 列}
    origin_ids: dict[str, str]  # {機場群: origins.id}
    offers: list[ConfirmedOffer]  # 含 kiwi_ 欄位（第二意見）
    stats: dict
    source: str = "google"  # 本輪價格表實際來源（runs.source）：google／kiwi


def find_offers(db, client, slot: str, now: datetime, clock: Callable[[], datetime], log: Callable[[str], None],
                events: RunEventLogger | None = None, kiwi=None) -> RoundResult:
    """步驟 1–6：整理航段、掃描並儲存價格表、組合、一般價格、候選、即時確認。``client`` 介面同 ``GoogleFlightsClient``。

    ``events``：正式執行時傳入，外部服務的非致命失敗寫入 run_events；試跑為 None（只印出）。
    ``kiwi``：介面同 ``KiwiMcpClient``（scan、quote）。Google 掃描失敗時整輪改由 Kiwi 掃描；每個確認保留的行程查 Kiwi 第二意見。
    省略時不查第二意見，Google 掃描失敗即整輪失敗。
    掃描失敗的例外標上 ``source``（google，或備援時 kiwi）後原樣拋出（來源由呼叫邊界決定，不靠底層例外的模組名）。
    """
    today = now.astimezone(TAIPEI).date()
    destinations, cities = load_destinations(db)
    origin_ids = {r["airport_codes"]: r["id"] for r in db.query("SELECT id, airport_codes FROM origins")}
    subs = load_subscriptions(db)

    def airports(city: str) -> str:
        return cities[city]["airport_codes"]

    # 1–2. 整理航段、掃描並合併價格表（Ticket 10：近期每輪、遠期每週一次、無航班跳過、新航段整年）
    legs = plan_legs(subs, destinations)
    months = HORIZON_MONTHS if slot == "morning" else NEAR_SCAN_MONTHS  # 組合範圍；evening 維持只用近期
    def endpoints(leg: Leg) -> tuple[str, str]:  # 本輪要掃的 (出發機場群, 抵達機場群)
        ep = (leg.origin, airports(leg.city))
        return ep if leg.direction == "outbound" else ep[::-1]

    def airports_key(leg: Leg) -> str:
        return ">".join(endpoints(leg))

    stored = load_calendars(db, origin_ids, cities)
    plan = {leg: scan_end(leg, stored.get(leg), airports_key(leg), slot, today) for leg in legs}
    # 機場清單一致的舊表才沿用（不一致＝Ticket 10 之前寫入或後台改了機場，舊價格不屬於本輪的航段）
    stored = {leg: s for leg, s in stored.items() if s.airports == airports_key(leg)}
    log(f"[{slot} {today}] active 訂閱者 {len(subs)} 位，需要的航段 {len(legs)} 個（組合範圍未來 {months} 個月）：")
    for leg, (end, reason) in plan.items():
        log(f"  {leg.departure}→{leg.arrival} {leg.stops}：{reason}")
    google_ends = {leg: end for leg, (end, _) in plan.items() if end}
    full_end = add_months(today, HORIZON_MONTHS)
    scan_counts = {"legs_near": len(google_ends), "legs_far": sum(e == full_end for e in google_ends.values()),
                   "legs_skipped_no_flight": len(legs) - len(google_ends), "google_scan_calls": 0, "google_scan_dates": 0}
    log(f"本輪 Google 掃描：近期 {scan_counts['legs_near']} 個航段（其中含遠期 {scan_counts['legs_far']} 個），"
        f"跳過無航班 {scan_counts['legs_skipped_no_flight']} 個")

    def scan_all(scanner, source: str, ends: dict[Leg, date]) -> dict[Leg, tuple[dict[date, int], date, bool]]:
        """回傳 {航段: (價格, 掃描最後一天, 沒載入的日期數)}。"""
        results = {}
        for leg, end in ends.items():
            if source == "google":
                scan_counts["google_scan_calls"] += 1
                scan_counts["google_scan_dates"] += (end - today).days + 1  # fli 每個日期一次頁面請求
            try:
                prices = scanner.scan(*endpoints(leg), leg.stops, today, end)
            except Exception as e:
                e.source = source  # run_event_logger.error_source 讀取
                e.scan_stats = scan_counts  # 失敗收尾時 run_real 仍記下已發出的請求量
                raise
            results[leg] = (prices, end, getattr(scanner, "last_scan_failed_dates", 0))
        return results

    source = "google"
    try:
        scanned = scan_all(client, "google", google_ends)
    except Exception as e:
        if kiwi is None:
            raise
        message = f"Google 掃描失敗，本輪改由 Kiwi 掃描：{type(e).__name__}: {e}"
        if events:
            events.warning("scan_fallback_kiwi", message, "google", type(e).__name__)
        else:
            log(redact(message))
        source, months = "kiwi", KIWI_SCAN_MONTHS  # 一般價格與候選只落在這 3 個月內（已接受的降級）
    try:
        if source == "kiwi":  # Kiwi 也失敗時整輪失敗；Kiwi 不打 Google，所有航段都掃（同 Ticket 07）
            scanned = scan_all(kiwi, "kiwi", dict.fromkeys(legs, add_months(today, KIWI_SCAN_MONTHS)))
        calendars = {}
        for leg in legs:  # 掃描全部完成才寫入，同一輪寫入的範圍只有一個來源
            old = stored.get(leg)
            old_prices = old.prices if old else {}
            if leg not in scanned:  # 本輪跳過（無航班）
                calendars[leg] = {d: p for d, p in old_prices.items() if d >= today}
                continue
            prices, end, failed = scanned[leg]
            calendars[leg] = merge_calendar(old_prices, prices, end, today, failed > 0)
            # 遠期基線只由 Google 大致完整掃完整年建立；其他情況沿用舊值（明顯被限流→下一個 morning 補查）
            if source == "google" and end == full_end and far_scan_complete(failed, (end - today).days + 1):
                far_at = _iso(now)
            else:
                far_at = _iso(old.far_scanned_at) if old and old.far_scanned_at else None
            if not calendars[leg] and failed:  # 有日期沒載入的空表不能當成無航班（無航班需要遠期基線）
                far_at = None
            save_calendar(db, leg, calendars[leg], origin_ids, cities, today, _iso(now), source, airports_key(leg), far_at)
    except Exception as e:
        e.round_source = source  # 已切換來源後失敗（Kiwi 掃描或寫價格表）：runs.source 仍記實際來源；e.source 保留錯誤來源
        e.scan_stats = scan_counts
        raise

    # 3–5. 組合、一般價格、候選（evening 與 Kiwi 備援輪只用近期，與 Ticket 10 之前相同）
    horizon = add_months(today, months)
    calendars = {leg: {d: p for d, p in cal.items() if d <= horizon} for leg, cal in calendars.items()}
    trips = compose_round_trips(subs, destinations, calendars, today)
    typical = typical_prices(trips)
    candidates = select_candidates(trips, typical, subs, destinations)
    log(f"組合行程 {len(trips)} 個，一般價格 {len(typical)} 組，候選 {len(candidates)} 個")

    # 6. 即時確認
    quote_errors: list[tuple[str, Exception]] = []

    def quote(trip: RoundTrip):
        t = trip.trip_type
        try:
            return client.quote(t.origin, airports(t.city), t.return_origin, trip.depart, trip.return_date, t.stops)
        except Exception as e:  # 記錄後拋出，confirm_candidates 改由 Kiwi 接手（接手不了＝確認不到）
            quote_errors.append((trip.key, e))
            log(redact(f"即時確認失敗：{trip.key} {type(e).__name__}: {e}"))
            raise

    unconfirmable = 0  # Google 報價失敗、且 Kiwi 也失敗或無法接手（未提供 Kiwi、開口行程）的候選數

    def kiwi_confirm(trip: RoundTrip):
        nonlocal unconfirmable
        t = trip.trip_type
        try:
            if kiwi is None or t.origin != t.return_origin:  # search-flight 查不了開口行程
                raise LookupError("Kiwi 無法接手")
            return kiwi.quote(t.origin, airports(t.city), t.return_origin, trip.depart, trip.return_date, t.stops)
        except Exception as e:
            unconfirmable += 1
            log(redact(f"Kiwi 接手確認失敗，視為確認不到：{trip.key} {type(e).__name__}: {e}"))
            raise

    kiwi_errors: list[tuple[str, Exception]] = []

    def second_opinion(trip: RoundTrip):
        t = trip.trip_type
        try:
            return kiwi.quote(t.origin, airports(t.city), t.return_origin, trip.depart, trip.return_date, t.stops)
        except Exception as e:  # noqa: BLE001 Kiwi 失敗不影響寄出，照常以 Google 結果
            kiwi_errors.append((trip.key, e))
            log(redact(f"Kiwi 第二意見失敗，照常以 Google 結果寄出：{trip.key} {type(e).__name__}: {e}"))
            return None

    offers = confirm_candidates(candidates, quote, clock, second_opinion if kiwi else lambda _: None, kiwi_confirm)
    kiwi_confirmed = sum(o.google_url is None for o in offers)
    log(f"即時確認後保留 {len(offers)} 個（其中 Kiwi 確認 {kiwi_confirmed} 個）")
    if quote_errors and events:  # 彙總成一筆，避免候選全失敗時寫 100 筆耗用 D1 寫入額度
        key, first = quote_errors[0]
        events.warning("quote_failed", f"Google 即時確認失敗 {len(quote_errors)}/{len(candidates)} 個候選，"
                                       f"其中 {kiwi_confirmed} 個改由 Kiwi 確認保留、{unconfirmable} 個 Kiwi 也失敗或無法接手；"
                                       f"第一筆 {key} {type(first).__name__}: {first}", "google", type(first).__name__)
    if kiwi_errors and events:  # 同上，每輪彙總成一筆
        key, first = kiwi_errors[0]
        events.warning("kiwi_second_opinion_failed", f"Kiwi 第二意見失敗 {len(kiwi_errors)}/{len(offers)} 個行程（照常以 Google 結果寄出）；"
                                                     f"第一筆 {key} {type(first).__name__}: {first}", "kiwi", type(first).__name__)
    stats = {"subscribers": len(subs), "legs": len(legs), "scan_months": months, "trips": len(trips),
             "candidates": len(candidates), "offers": len(offers), "quote_failed": len(quote_errors),
             "source": source, "kiwi_failed": len(kiwi_errors), "kiwi_confirmed": kiwi_confirmed,
             "kiwi_confirm_failed": unconfirmable, **scan_counts,
             # 有候選、但每個候選都因錯誤確認不到（沒有任何一筆正常查完）：不可靜默判成功（2026-12-07 核准）
             "confirm_unavailable": bool(candidates) and unconfirmable == len(candidates)}
    return RoundResult(subs, destinations, cities, origin_ids, offers, stats, source)


def matched_digests(r: RoundResult, notifications: list[Notification], now: datetime) -> Iterator[tuple[Subscription, list]]:
    """步驟 7：每位訂閱者本輪符合的行程（不重複寄、每日上限由 match_offers 判定）。"""
    for sub in r.subs:
        matched = match_offers(sub, r.offers, r.destinations, notifications, now)
        if matched:
            yield sub, matched


def city_names(r: RoundResult) -> dict[str, str]:
    return {code: row["city_name_zh"] for code, row in r.cities.items()}


def run_dry(db, client, slot: str, now: datetime, outbox: Path, site_base_url: str,
            clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc), log: Callable[[str], None] = print,
            kiwi=None) -> list[Path]:
    """跑一輪查價，回傳寫出的彙整信檔案。``client`` 介面同 ``GoogleFlightsClient``（scan、quote）；``kiwi`` 見 ``find_offers``。"""
    r = find_offers(db, client, slot, now, clock, log, kiwi=kiwi)
    log(f"資料來源：{r.source}")
    if r.stats["confirm_unavailable"]:
        raise RuntimeError(CONFIRM_UNAVAILABLE)
    # 8. 彙整信寫入 outbox。試跑不產生真的管理 token（明文不得進檔案），連結用無效的預覽佔位值
    outbox.mkdir(parents=True, exist_ok=True)
    files = []
    for sub, matched in matched_digests(r, load_notifications(db), now):
        digest = compose_digest(sub, matched, site_base_url, DRY_RUN_TOKEN, city_names(r))
        headers = {"To": digest.to, "Subject": digest.subject, **digest.headers}
        path = outbox / f"{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}_{slot}_subscriber{sub.id}.txt"
        path.write_text("".join(f"{k}: {v}\n" for k, v in headers.items()) + "\n" + digest.text, encoding="utf-8")
        files.append(path)
        log(f"彙整信（{len(matched)} 個行程）：{path}")
    return files


def send_digests(db, r: RoundResult, run_id: int, send, site_base_url: str, now: datetime,
                 clock: Callable[[], datetime], events: RunEventLogger) -> tuple[int, int]:
    """步驟 8：每位訂閱者寄一封彙整信，回傳 (寄出, 失敗) 封數。

    每封信產生新的管理 token（D1 只存雜湊）。notifications 在寄信「之前」整封一次寫入、寄送失敗才刪除：
    同一行程鍵不得重複寄（驗收 12），所以寧可少寄——紀錄寫不進去就不寄；寄出後才中斷也不會在重試時重寄。
    """
    offer_ids = run_records.save_offers(db, run_id, r.offers, r.origin_ids, {c: row["id"] for c, row in r.cities.items()})
    sent = failed = 0
    for sub, matched in matched_digests(r, load_notifications(db), now):
        token = run_records.create_manage_token(db, sub.id, _iso(clock()))
        digest = compose_digest(sub, matched, site_base_url, token, city_names(r))
        digest_id = run_records.reserve_notifications(
            db, sub.id, run_id, [(offer_ids[o.trip.key], o.trip.key, o.price) for o in matched], _iso(clock()))
        try:
            send(digest.to, digest.subject, digest.text, digest.headers)
        except Exception as e:  # noqa: BLE001 一封失敗不影響其他訂閱者
            run_records.release_notifications(db, digest_id)
            failed += 1
            events.error("mail_send_failed", f"彙整信寄送失敗：{sub.email} {type(e).__name__}: {e}", "gmail", type(e).__name__)
            continue
        sent += 1
        events.info("digest_sent", f"彙整信已寄出：{sub.email}，{len(matched)} 個行程", "gmail")
    return sent, failed


def run_real(db, client, send, slot: str, now: datetime, site_base_url: str, admin_email: str,
             clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc), log: Callable[[str], None] = print,
             secrets: tuple[str, ...] = (), monotonic: Callable[[], float] = time.monotonic, kiwi=None) -> int:
    """正式執行一輪，回傳 exit code（0 成功或已成功而略過、1 失敗）。

    ``db`` 介面同 ``D1HttpRepository``；``send(to, subject, text, headers)`` 同 ``GmailSmtpSender.send``。
    寫 runs 之前的 D1 錯誤原樣拋出（無處可記錄，由呼叫端印到執行紀錄）。
    """
    started = monotonic()
    slot_date = now.astimezone(TAIPEI).date()
    prior = run_records.slot_runs(db, slot, slot_date)
    attempt = health.next_attempt(prior)
    if health.succeeded(prior):
        run_id = run_records.record_skipped(db, slot, slot_date, attempt, _iso(now))
        RunEventLogger(db, run_id, clock, log, secrets).info("run_skipped", f"{slot_date} {slot} 已成功，第 {attempt} 次直接結束")
        return 0

    run_id = run_records.start_run(db, slot, slot_date, attempt, _iso(now))
    events = RunEventLogger(db, run_id, clock, log, secrets)
    events.info("run_started", f"{slot_date} {slot} 第 {attempt} 次開始")  # Log 寫入失敗不會中止本輪（見 RunEventLogger）
    stats: dict = {"attempt": attempt}
    error: tuple[str, str, str] | None = None  # (error_code, source, message)
    source = None  # 掃描完成才知道實際來源；未完成時 runs.source 保留 start_run 寫入的 google
    try:
        r = find_offers(db, client, slot, now, clock, log, events, kiwi)
        source = r.source
        stats |= r.stats
        if r.stats["confirm_unavailable"]:  # 讓重試與連續失敗通知照常運作
            error = ("confirm_unavailable", "google", CONFIRM_UNAVAILABLE)
        else:
            stats["mail_sent"], stats["mail_failed"] = send_digests(db, r, run_id, send, site_base_url, now, clock, events)
            if stats["mail_failed"]:
                error = ("mail_send_failed", "gmail", f"{stats['mail_failed']} 封彙整信寄送失敗")
    except Exception as e:  # noqa: BLE001 Google 與 Kiwi 掃描都失敗、D1 失敗等整輪失敗
        error = (type(e).__name__, error_source(e), f"{type(e).__name__}: {e}")
        source = source or getattr(e, "round_source", None)  # find_offers 切換來源後才失敗時標在例外上
        stats |= getattr(e, "scan_stats", {})  # 掃描失敗的輪次也記下 Google 請求量（分析限流用）
    stats["duration_s"] = round(monotonic() - started, 1)
    run_records.finish_run(db, run_id, "failed" if error else "success", stats, _iso(clock()), source)

    if error is None:
        events.info("run_succeeded", f"{slot_date} {slot} 第 {attempt} 次成功，耗時 {stats['duration_s']} 秒，"
                                     f"彙整信 {stats['mail_sent']} 封")
    else:
        code, source, message = error
        events.error("run_failed", f"{slot_date} {slot} 第 {attempt} 次失敗：{message}", source, code)
        if health.should_alert(attempt, run_records.slot_runs(db, *health.previous_slot(slot, slot_date))):
            subject, text = health.compose_failure_alert(slot, slot_date, code, redact(message, secrets))
            try:
                send(admin_email, subject, text, {})
                events.info("failure_alert_sent", f"已寄失敗通知給管理者 {admin_email}", "gmail")
            except Exception as e:  # noqa: BLE001
                events.error("failure_alert_failed", f"失敗通知寄送失敗：{type(e).__name__}: {e}", "gmail", type(e).__name__)
    # 9. 收尾：刪除 90 天前的 Log
    events.purge(now)
    return 1 if error else 0


def main_real(slot: str) -> int:
    missing = [k for k in REAL_RUN_ENV if not os.environ.get(k)]
    if missing:
        print(f"正式執行缺少環境變數：{', '.join(missing)}", file=sys.stderr)
        return 2
    from execution.price_check.integrations.gmail_smtp_sender import GmailSmtpSender
    from execution.price_check.integrations.google_flights_client import GoogleFlightsClient  # 載入 fli 較慢，用到才載入
    from execution.price_check.integrations.kiwi_mcp_client import KiwiMcpClient
    from execution.price_check.repositories.d1_http_repository import D1HttpRepository

    env = os.environ
    secrets = (env["GMAIL_APP_PASSWORD"], env["CF_API_TOKEN"])
    sender = GmailSmtpSender(env["GMAIL_USER"], env["GMAIL_APP_PASSWORD"])
    try:
        return run_real(D1HttpRepository.from_env(), GoogleFlightsClient(), sender.send, slot, datetime.now(timezone.utc),
                        env["SITE_BASE_URL"], env["ADMIN_EMAIL"], secrets=secrets, kiwi=KiwiMcpClient())
    except Exception as e:  # noqa: BLE001 D1 無法寫入 runs／run_events，只能留在 Actions 執行紀錄
        print(f"查價失敗（無法寫入執行紀錄）：{type(e).__name__}: {redact(str(e), secrets)}", file=sys.stderr)
        return 1
    finally:
        sender.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.dry_run:
        return main_real(args.slot)
    data_root = os.environ.get("PROJECT_DATA_ROOT")
    if not data_root:
        print("試跑需要環境變數 PROJECT_DATA_ROOT（本機 D1 與 outbox 所在）", file=sys.stderr)
        return 2
    from execution.price_check.integrations.google_flights_client import GoogleFlightsClient  # 載入 fli 較慢，用到才載入
    from execution.price_check.integrations.kiwi_mcp_client import KiwiMcpClient
    from execution.price_check.repositories.local_d1_repository import LocalD1Repository, wrangler_database_id

    started = time.monotonic()
    try:
        db = LocalD1Repository.from_data_root(data_root, wrangler_database_id())
        print(f"本機 D1：{db.path}")
        files = run_dry(db, GoogleFlightsClient(), args.slot, datetime.now(timezone.utc),
                        Path(data_root) / "temporary" / "outbox", os.environ.get("SITE_BASE_URL") or LOCAL_SITE,
                        kiwi=KiwiMcpClient())
    except Exception as e:  # noqa: BLE001 Google 與 Kiwi 掃描都失敗等整輪失敗
        print(f"查價失敗：{type(e).__name__}: {e}（耗時 {time.monotonic() - started:.1f} 秒）", file=sys.stderr)
        return 1
    print(f"試跑完成：彙整信 {len(files)} 封，整輪耗時 {time.monotonic() - started:.1f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
