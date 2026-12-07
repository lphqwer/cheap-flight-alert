"""彙整信：把一位訂閱者本輪符合的行程組成一封繁體中文純文字信。

輸入
- ``sub``：訂閱者（取 ``email``）。
- ``offers``：``subscription_matcher.match_offers`` 的結果（不可為空）；本函式依便宜 % 由高到低排序。
- ``site_base_url``：網站根網址（``SITE_BASE_URL``），結尾斜線可有可無。
- ``manage_token``：該訂閱者的管理 token 明文，只在記憶體中使用，不得寫入 Log。
- ``city_names``：選填 ``{城市鍵: 顯示名稱}``（例如 ``{"TYO": "東京"}``）；沒有對應時直接顯示城市鍵。

輸出 ``Digest``
- ``to``、``subject``、``text``（純文字內文；Gmail 會自動把網址變成連結）。
- ``headers``：``{"List-Unsubscribe": "<取消訂閱網址>"}``，由寄信端原樣加進信件標頭。
- ``manage_url``：``<SITE_BASE_URL>/manage?token=<token>``（管理訂閱頁）。
- ``unsubscribe_url``：``<SITE_BASE_URL>/manage?token=<token>&action=unsubscribe``；
  管理訂閱頁看到 ``action=unsubscribe`` 時應直接呈現取消訂閱確認（Ticket 04 實作）。
  未提供 ``List-Unsubscribe-Post`` one-click：頁面是 GET，不接受 POST 取消。

每個行程列出：路線、去回日期與天數、航空公司、直飛或轉機次數、價格、一般價格、便宜 %、票種、
Google Flights 連結（兩張單程時去回各一）、確認時間（台灣時間）；有 Kiwi 結果時附 Kiwi 價格與連結；兩張單程註明需分別訂購；
由 Kiwi 確認的行程（``google_url`` 為 None）標明確認來源並只列 Kiwi 訂票連結；
自行轉機加警告；任一航空公司代碼屬於 ``LOW_COST_CARRIERS`` 時提醒可能不含托運行李。
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from urllib.parse import urlencode

from execution.price_check.services.route_planner import Subscription
from execution.price_check.services.subscription_matcher import TAIPEI, ConfirmedOffer

ORIGIN_NAMES = {"TPE,TSA": "台北", "RMQ": "台中", "KHH": "高雄"}

# 廉航判定：以 IATA 代碼清單比對（台灣出發常見航線的廉航，含日韓、東南亞、中港、美澳歐主要廉航）。
# shortcut: 清單寫死，新廉航或代碼變動時需手動補上；若後台要能編輯再改存 D1。
LOW_COST_CARRIERS = frozenset({
    "IT", "MM", "GK", "JQ", "3K", "TR", "AK", "D7", "FD", "XJ", "Z2", "QZ", "5J", "DG", "VJ", "VZ", "7C", "LJ", "TW",
    "BX", "ZE", "RS", "UO", "9C", "IJ", "ZG", "SL", "DD", "JT", "BL", "TO", "HV", "FR", "U2", "W6", "VY", "NK", "F9", "G4",
})

WEEKDAYS = "一二三四五六日"


@dataclass(frozen=True)
class Digest:
    to: str
    subject: str
    text: str
    headers: dict[str, str]
    manage_url: str
    unsubscribe_url: str


def manage_links(site_base_url: str, manage_token: str) -> tuple[str, str]:
    manage = f"{site_base_url.rstrip('/')}/manage?{urlencode({'token': manage_token})}"
    return manage, f"{manage}&action=unsubscribe"


def _place(origin: str) -> str:
    return f"{ORIGIN_NAMES.get(origin, origin)}（{origin}）"


def _day(d) -> str:
    return f"{d.isoformat()}（{WEEKDAYS[d.weekday()]}）"


def _offer_lines(i: int, o: ConfirmedOffer, city_names: Mapping[str, str]) -> list[str]:
    t = o.trip.trip_type
    lines = [
        f"{i}. {_place(t.origin)} → {city_names.get(t.city, t.city)} → {_place(t.return_origin)}",
        f"   去程：{_day(o.trip.depart)}　回程：{_day(o.trip.return_date)}，共 {o.trip.days} 天",
        f"   航空公司：{'、'.join(o.airlines)}｜{'直飛' if o.stops == 0 else f'轉機 {o.stops} 次'}",
        f"   價格：NT${o.price:,}（一般價格 NT${o.typical_price:,.0f}，便宜 {int(o.discount_pct)}%）",
        f"   票種：{'兩張單程（需分別訂購）' if o.ticket_type == 'two_one_way' else '來回票'}",
    ]
    if o.google_url is None:  # Google 報價失敗、由 Kiwi 確認：價格與連結都是 Kiwi 的，不另附第二意見
        lines += ["   確認來源：Kiwi（Google Flights 本輪無法查詢，價格為 Kiwi 報價）", f"   Kiwi 訂票：{o.kiwi_url}"]
    elif o.google_return_url:
        lines += [f"   Google Flights（去程）：{o.google_url}", f"   Google Flights（回程）：{o.google_return_url}"]
    else:
        lines.append(f"   Google Flights：{o.google_url}")
    if o.google_url and o.kiwi_price is not None and o.kiwi_url:
        lines.append(f"   Kiwi：NT${o.kiwi_price:,}　{o.kiwi_url}")
    lines.append(f"   確認時間：{o.confirmed_at.astimezone(TAIPEI):%Y-%m-%d %H:%M}（台灣時間）")
    if o.self_transfer or o.kiwi_self_transfer:  # 警告只出現一次，標明適用的票源
        source = " 與 ".join(s for s, flag in (("Google Flights", o.self_transfer), ("Kiwi", o.kiwi_self_transfer)) if flag)
        lines.append(f"   ⚠ 自行轉機（{source} 的票）：這是兩張不同的票拼成的行程，前段延誤導致趕不上後段時，航空公司不負責。")
    if LOW_COST_CARRIERS.intersection(o.airlines):
        lines.append("   ※ 含廉價航空，票價可能不含托運行李。")
    return lines


def compose_digest(sub: Subscription, offers: Iterable[ConfirmedOffer], site_base_url: str, manage_token: str,
                   city_names: Mapping[str, str] = {}) -> Digest:  # noqa: B006 唯讀
    ranked = sorted(offers, key=lambda o: (-o.discount_pct, o.price, o.trip.key))
    if not ranked:
        raise ValueError("彙整信至少需要一個行程")
    manage_url, unsubscribe_url = manage_links(site_base_url, manage_token)
    top = ranked[0]
    subject = f"便宜機票通知：{len(ranked)} 個行程，{city_names.get(top.trip.trip_type.city, top.trip.trip_type.city)} NT${top.price:,} 起（便宜 {int(top.discount_pct)}%）"
    body = [f"您好，本次查價找到 {len(ranked)} 個符合您條件、且已即時確認的便宜行程（依便宜程度排序）：", ""]
    for i, o in enumerate(ranked, 1):
        body += [*_offer_lines(i, o, city_names), ""]
    body += [
        "價格與座位以訂票頁為準：確認後到您開啟訂票頁之間，仍可能售完或變價。",
        "",
        f"管理訂閱：{manage_url}",
        f"取消訂閱：{unsubscribe_url}",
    ]
    return Digest(sub.email, subject, "\n".join(body) + "\n", {"List-Unsubscribe": f"<{unsubscribe_url}>"},
                  manage_url, unsubscribe_url)
