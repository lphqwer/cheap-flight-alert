"""查價入口（GitHub Actions 執行）。

目前只支援 ``--dry-run``：以 Google Flights 與本機 D1（``$PROJECT_DATA_ROOT/databases``）跑完整一輪，
彙整信寫成檔案到 ``$PROJECT_DATA_ROOT/temporary/outbox/``，不寄信、不連正式 D1。
正式執行（寄信、寫正式 D1、notifications／runs 紀錄）由 Ticket 06 實作。
Kiwi（Ticket 07）：每個確認保留的行程附 Kiwi 第二意見；Google 掃描失敗時整輪改由 Kiwi 掃描，``RoundResult.source`` 記錄實際來源。
執行：uv run --env-file .env python -m execution.price_check.run_price_check --slot morning --dry-run
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from execution.price_check.services.candidate_selector import select_candidates
from execution.price_check.services.digest_composer import compose_digest
from execution.price_check.services.itinerary_composer import HORIZON_MONTHS, RoundTrip, add_months, compose_round_trips
from execution.price_check.services.live_price_confirmer import confirm_candidates
from execution.price_check.services.route_planner import Destination, Leg, Subscription, plan_legs
from execution.price_check.services.subscription_matcher import TAIPEI, ConfirmedOffer, Notification, match_offers
from execution.price_check.services.typical_price_calculator import typical_prices

LOCAL_SITE = "http://localhost:8787"  # wrangler dev 預設網址；未設 SITE_BASE_URL 時信中連結指向本機
DRY_RUN_TOKEN = "dry-run-preview"  # 不是 43 字元 token、manage_tokens 也沒有它的雜湊，連結必定無效


@dataclass(frozen=True)
class RoundResult:
    files: list[Path]  # 寫出的彙整信
    source: str  # 本輪價格表實際來源（runs.source）：google／kiwi
    offers: list[ConfirmedOffer]  # 即時確認保留的行程（confirmed_offers，含 kiwi_ 欄位）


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


def save_calendar(db, leg: Leg, prices: dict[date, int], origin_ids: dict[str, str],
                  cities: dict[str, dict], scan_date: date, scanned_at: str, source: str = "google") -> None:
    """寫入最新價格表；同一台灣日期的第一輪另存每日歷史（之後同日的輪次不覆蓋）。"""
    key = [leg.direction, origin_ids[leg.origin], cities[leg.city]["id"], leg.stops]
    prices_json = json.dumps({d.isoformat(): p for d, p in sorted(prices.items())}, separators=(",", ":"))
    db.query("INSERT INTO leg_calendars_latest (direction, origin_id, destination_id, stops, source, prices_json, scanned_at)"
             " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (direction, origin_id, destination_id, stops)"
             " DO UPDATE SET source = excluded.source, prices_json = excluded.prices_json, scanned_at = excluded.scanned_at",
             [*key, source, prices_json, scanned_at])
    db.query("INSERT OR IGNORE INTO leg_calendars_daily (scan_date, direction, origin_id, destination_id, stops, source,"
             " prices_json, scanned_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
             [scan_date.isoformat(), *key, source, prices_json, scanned_at])


def run_dry(db, client, slot: str, now: datetime, outbox: Path, site_base_url: str,
            clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc), log: Callable[[str], None] = print,
            kiwi=None) -> RoundResult:
    """跑一輪查價。``client`` 介面同 ``GoogleFlightsClient``（scan、quote）；``kiwi`` 同 ``KiwiMcpClient``（scan、quote），
    省略時不查第二意見，Google 掃描失敗即整輪失敗。"""
    today = now.astimezone(TAIPEI).date()
    destinations, cities = load_destinations(db)
    origin_ids = {r["airport_codes"]: r["id"] for r in db.query("SELECT id, airport_codes FROM origins")}
    subs = load_subscriptions(db)

    def airports(city: str) -> str:
        return cities[city]["airport_codes"]

    # 1–2. 整理航段、掃描並儲存價格表
    legs = plan_legs(subs, destinations)
    log(f"[{slot} {today}] active 訂閱者 {len(subs)} 位，需掃描航段 {len(legs)} 個：")
    for leg in legs:
        log(f"  {leg.departure}→{leg.arrival} {leg.stops}")
    end = add_months(today, HORIZON_MONTHS)

    def scan_all(scanner) -> dict:
        calendars = {}
        for leg in legs:
            ends = (leg.origin, airports(leg.city))
            calendars[leg] = scanner.scan(*(ends if leg.direction == "outbound" else ends[::-1]), leg.stops, today, end)
        return calendars

    source = "google"
    try:
        calendars = scan_all(client)
    except Exception as e:
        if kiwi is None:
            raise
        log(f"Google 掃描失敗，本輪改由 Kiwi 掃描：{type(e).__name__}: {e}")
        source, calendars = "kiwi", scan_all(kiwi)  # Kiwi 也失敗時整輪失敗
    for leg, prices in calendars.items():  # 掃描全部完成才寫入，同一輪的價格表只有一個來源
        save_calendar(db, leg, prices, origin_ids, cities, today, _iso(now), source)

    # 3–5. 組合、一般價格、候選
    trips = compose_round_trips(subs, destinations, calendars, today)
    typical = typical_prices(trips)
    candidates = select_candidates(trips, typical, subs, destinations)
    log(f"組合行程 {len(trips)} 個，一般價格 {len(typical)} 組，候選 {len(candidates)} 個")

    # 6. 即時確認
    def quote(trip: RoundTrip):
        t = trip.trip_type
        try:
            return client.quote(t.origin, airports(t.city), t.return_origin, trip.depart, trip.return_date, t.stops)
        except Exception as e:  # noqa: BLE001 單一候選確認失敗＝確認不到，不寄
            log(f"即時確認失敗，視為查不到：{trip.key} {type(e).__name__}: {e}")
            return None

    def second_opinion(trip: RoundTrip):
        t = trip.trip_type
        try:
            return kiwi.quote(t.origin, airports(t.city), t.return_origin, trip.depart, trip.return_date, t.stops)
        except Exception as e:  # noqa: BLE001 Kiwi 失敗不影響寄出，照常以 Google 結果
            log(f"Kiwi 第二意見失敗，照常以 Google 結果寄出：{trip.key} {type(e).__name__}: {e}")
            return None

    offers = confirm_candidates(candidates, quote, clock, second_opinion if kiwi else lambda _: None)
    log(f"即時確認後保留 {len(offers)} 個")

    # 7–8. 比對、彙整信寫入 outbox。試跑不產生真的管理 token（明文不得進檔案），連結用無效的預覽佔位值
    notifications = load_notifications(db)
    city_names = {code: r["city_name_zh"] for code, r in cities.items()}
    outbox.mkdir(parents=True, exist_ok=True)
    files = []
    for sub in subs:
        matched = match_offers(sub, offers, destinations, notifications, now)
        if not matched:
            continue
        digest = compose_digest(sub, matched, site_base_url, DRY_RUN_TOKEN, city_names)
        headers = {"To": digest.to, "Subject": digest.subject, **digest.headers}
        path = outbox / f"{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}_{slot}_subscriber{sub.id}.txt"
        path.write_text("".join(f"{k}: {v}\n" for k, v in headers.items()) + "\n" + digest.text, encoding="utf-8")
        files.append(path)
        log(f"彙整信（{len(matched)} 個行程）：{path}")
    return RoundResult(files, source, offers)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.dry_run:
        print("正式執行（寄信、寫正式 D1）尚未實作，屬 Ticket 06；目前只支援 --dry-run", file=sys.stderr)
        return 2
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
        result = run_dry(db, GoogleFlightsClient(), args.slot, datetime.now(timezone.utc),
                         Path(data_root) / "temporary" / "outbox", os.environ.get("SITE_BASE_URL") or LOCAL_SITE,
                         kiwi=KiwiMcpClient())
    except Exception as e:  # noqa: BLE001 Google 與 Kiwi 掃描都失敗等整輪失敗
        print(f"查價失敗：{type(e).__name__}: {e}（耗時 {time.monotonic() - started:.1f} 秒）", file=sys.stderr)
        return 1
    print(f"試跑完成：資料來源 {result.source}，彙整信 {len(result.files)} 封，整輪耗時 {time.monotonic() - started:.1f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
