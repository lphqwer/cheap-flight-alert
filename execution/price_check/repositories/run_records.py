"""正式執行寫入 D1 的紀錄：``runs``、``confirmed_offers``、``manage_tokens``、``notifications``。

``db`` 介面同 ``D1HttpRepository.query``（測試用 ``LocalD1Repository``）。時間參數為 ISO-8601 UTC 文字。
管理連結 token 規則見 AGENTS.md「Token 雜湊」：32 bytes 隨機值的 base64url，D1 只存 SHA-256 hex，明文只放進信中。
"""

import hashlib
import json
import secrets
import uuid
from collections.abc import Iterable, Mapping
from datetime import date, timezone


def slot_runs(db, slot: str, slot_date: date) -> list[dict]:
    return db.query("SELECT id, attempt, status FROM runs WHERE slot_date = ? AND slot = ? ORDER BY attempt",
                    [slot_date.isoformat(), slot])


def start_run(db, slot: str, slot_date: date, attempt: int, started_at: str, source: str = "google") -> int:
    return db.query("INSERT INTO runs (slot, slot_date, attempt, status, source, started_at) VALUES (?, ?, ?, 'running', ?, ?)"
                    " RETURNING id", [slot, slot_date.isoformat(), attempt, source, started_at])[0]["id"]


def record_skipped(db, slot: str, slot_date: date, attempt: int, at: str) -> int:
    return db.query("INSERT INTO runs (slot, slot_date, attempt, status, started_at, finished_at) VALUES (?, ?, ?, 'skipped', ?, ?)"
                    " RETURNING id", [slot, slot_date.isoformat(), attempt, at, at])[0]["id"]


def finish_run(db, run_id: int, status: str, stats: Mapping, finished_at: str, source: str | None = None) -> None:
    """``source``：本輪實際資料來源（google／kiwi）；None 時保留 ``start_run`` 寫入的值。"""
    db.query("UPDATE runs SET status = ?, stats_json = ?, finished_at = ?, source = COALESCE(?, source) WHERE id = ?",
             [status, json.dumps(stats, ensure_ascii=False, separators=(",", ":")), finished_at, source, run_id])


def save_offers(db, run_id: int, offers: Iterable, origin_ids: Mapping[str, str], destination_ids: Mapping[str, int]) -> dict[str, int]:
    """寫入即時確認的行程，回傳 {行程鍵: confirmed_offers.id}。"""
    ids = {}
    for o in offers:
        t = o.trip.trip_type
        ids[o.trip.key] = db.query(
            "INSERT INTO confirmed_offers (run_id, itinerary_key, origin_id, destination_id, return_origin_id, depart_date,"
            " return_date, stops, price_twd, typical_price_twd, discount_pct, airlines, ticket_type, google_url, kiwi_price_twd,"
            " kiwi_url, kiwi_self_transfer, confirmed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            [run_id, o.trip.key, origin_ids[t.origin], destination_ids[t.city], origin_ids[t.return_origin],
             o.trip.depart.isoformat(), o.trip.return_date.isoformat(), t.stops, o.price, round(o.typical_price),
             float(o.discount_pct), ",".join(o.airlines), o.ticket_type, o.google_url, o.kiwi_price, o.kiwi_url,
             None if o.kiwi_self_transfer is None else int(o.kiwi_self_transfer),  # Kiwi 的票（不是 Google 的 self_transfer）
             o.confirmed_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")],
        )[0]["id"]
    return ids


def create_manage_token(db, subscriber_id: int, created_at: str) -> str:
    token = secrets.token_urlsafe(32)
    db.query("INSERT INTO manage_tokens (token_hash, subscriber_id, created_at) VALUES (?, ?, ?)",
             [hashlib.sha256(token.encode()).hexdigest(), subscriber_id, created_at])
    return token


def reserve_notifications(db, subscriber_id: int, run_id: int, items: Iterable[tuple[int, str, int]], sent_at: str) -> str:
    """寄信前先寫好整封彙整信的紀錄，回傳 digest_id。``items``：(offer_id, 行程鍵, 價格)。

    每個行程一列，共用 digest_id 與 sent_at（每日封數以此計）。以單一陳述式（json_each 展開）寫入，
    整封信全有或全無，也不受 D1 每個陳述式最多 100 個綁定參數的限制。
    """
    digest_id = uuid.uuid4().hex
    db.query("INSERT INTO notifications (subscriber_id, digest_id, run_id, offer_id, itinerary_key, price_twd, sent_at)"
             " SELECT ?, ?, ?, json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[2]'), ?"
             " FROM json_each(?)", [subscriber_id, digest_id, run_id, sent_at, json.dumps([list(i) for i in items])])
    return digest_id


def release_notifications(db, digest_id: str) -> None:
    """寄送失敗時刪除預先寫入的紀錄，下一輪（含重試）會再寄。"""
    db.query("DELETE FROM notifications WHERE digest_id = ?", [digest_id])
