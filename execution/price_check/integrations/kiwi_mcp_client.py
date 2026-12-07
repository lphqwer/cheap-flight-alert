"""Kiwi 介接：直接以 MCP 呼叫 ``https://mcp.kiwi.com`` 的 ``search-flight``；Kiwi 回應欄位只出現在這一層。

- ``quote``：確切日期的來回票（第二意見），回傳最低價的 ``KiwiQuote``；查無結果回傳 ``None``。
  只採用去程、回程起飛日（當地日期）與查詢相同的行程，避免附上其他日期的訂票連結。
  開口行程（A 出 B 回）``search-flight`` 只能查回到出發地的來回票，不查、回傳 ``None``。
  Kiwi 回應沒有自行轉機欄位：最低價行程有轉機時，以 ``allow_self_transfer=false`` 再查一次，
  不在結果中＝自行轉機（不允許自行轉機的結果是允許時的子集，最低價若不是自行轉機必定也在其中）。
- ``scan``：Google 掃描失敗時的備援，單程每日最低價 ``{date: 新台幣 int}``（介面同 ``GoogleFlightsClient.scan``）。
  每次查 7 天（ADR 0002：Kiwi 每次只能查 ±3 天）；Kiwi 每次最多回 15 筆、依價格排序，
  某天只要有一筆進前 15 名，該天的最低價必定也在其中，所以有出現的日期價格正確，只是較貴的日期會缺。
- 機場群為逗號分隔的 IATA 代碼字串（``"TPE,TSA"``，Kiwi 直接接受），轉機類別為 ``"nonstop"``／``"one_stop"``。
- 每次呼叫之間間隔 ``pause_s`` 秒；回應 ``is_error`` 或帶 ``error`` 時拋 ``KiwiError``；呼叫拋例外（連線中斷、逾時）時
  依 ``CALL_RETRY_WAITS_S`` 重試，用完仍失敗才原樣拋出。
"""

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

KIWI_MCP_URL = "https://mcp.kiwi.com"
BASE_ARGS = {"currency": "TWD", "locale": "en", "adults": 1, "cabinClass": "M"}
MAX_STOPOVERS = {"nonstop": 0, "one_stop": 1}
SCAN_WINDOW_DAYS = 7
CALL_RETRY_WAITS_S = (5, 20)  # 呼叫拋例外時重試前的等待秒數；用完仍失敗才往外拋


class KiwiError(RuntimeError):
    pass


@dataclass(frozen=True)
class KiwiQuote:
    price: int  # 新台幣
    url: str  # Kiwi 訂票連結
    self_transfer: bool
    airlines: tuple[str, ...] = ()  # IATA 代碼，依出現順序（Google 報價失敗、由 Kiwi 確認時用）
    stops: int = 0  # 去回取較多者


async def _call_async(args: dict) -> dict:
    from mcp import Client  # 只有真的連線才載入

    async with Client(KIWI_MCP_URL, read_timeout_seconds=90) as client:
        result = await client.call_tool("search-flight", args)
    if result.is_error:
        raise KiwiError("search-flight 回傳 is_error")
    if result.structured_content is not None:
        return result.structured_content
    texts = [c.text for c in result.content if getattr(c, "text", None)]
    return json.loads(texts[0]) if texts else {}


def mcp_call(args: dict) -> dict:
    """真實 MCP 呼叫，回傳 ``search-flight`` 的結構化回應。"""
    return asyncio.run(_call_async(args))


def _dmy(d: date) -> str:
    return d.strftime("%d/%m/%Y")


class KiwiMcpClient:
    def __init__(self, call: Callable[[dict], dict] = mcp_call, sleep: Callable[[float], None] = time.sleep,
                 pause_s: float = 1.0, log: Callable[[str], None] = print) -> None:
        self._call_fn, self._sleep, self._pause_s, self._log = call, sleep, pause_s, log
        self._called = False

    def _search(self, describe: str, args: dict) -> list[dict]:
        if self._called:
            self._sleep(self._pause_s)
        self._called = True
        t0 = time.monotonic()
        for wait in (*CALL_RETRY_WAITS_S, None):
            try:
                body = self._call_fn({**args, **BASE_ARGS})
                break
            except Exception as e:  # 連線中斷、逾時：備援掃描上千次呼叫，一次暫時失敗不該讓整輪失敗
                if wait is None:
                    raise
                self._log(f"Kiwi search-flight {describe} 失敗（{type(e).__name__}），{wait} 秒後重試")
                self._sleep(wait)
        if not isinstance(body, dict) or body.get("error"):
            raise KiwiError(f"search-flight 錯誤：{body.get('error') if isinstance(body, dict) else '回應格式不明'}")
        items = [i for i in body.get("itineraries") or [] if i.get("price") is not None and i.get("outbound")]
        self._log(f"Kiwi search-flight {describe}：{len(items)} 筆（{time.monotonic() - t0:.1f}s）")
        return items

    def quote(self, origin: str, dest: str, return_to: str, depart: date, back: date, stops: str) -> KiwiQuote | None:
        if origin != return_to:
            return None
        args = {"flyFrom": origin, "flyTo": dest, "departureDate": _dmy(depart), "returnDate": _dmy(back),
                "max_sector_stopovers": MAX_STOPOVERS[stops]}
        describe = f"來回 {origin}→{dest} {stops} {depart}~{back}"
        items = [i for i in self._search(describe, args) if i.get("bookingUrl")
                 and (i["outbound"].get("departureTime") or "")[:10] == depart.isoformat()
                 and ((i.get("inbound") or {}).get("departureTime") or "")[:10] == back.isoformat()]
        if not items:
            return None
        best = min(items, key=lambda i: i["price"])
        legs = [best[leg] for leg in ("outbound", "inbound") if best.get(leg)]
        stops = max((leg.get("stops") or 0) for leg in legs)
        airlines = tuple(dict.fromkeys(s["carrier"] for leg in legs for s in leg.get("segments") or [] if s.get("carrier")))
        self_transfer = False
        if stops:
            strict = self._search(f"{describe} 不含自行轉機", {**args, "allow_self_transfer": False})
            self_transfer = best.get("id") not in {i.get("id") for i in strict}
        return KiwiQuote(round(best["price"]), best["bookingUrl"], self_transfer, airlines, stops)

    def scan(self, departure: str, arrival: str, stops: str, start: date, end: date) -> dict[date, int]:
        prices: dict[date, int] = {}
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + timedelta(days=SCAN_WINDOW_DAYS - 1), end)
            items = self._search(f"單程 {departure}→{arrival} {stops} {chunk_start}~{chunk_end}",
                                 {"flyFrom": departure, "flyTo": arrival, "departureDate": _dmy(chunk_start),
                                  "departureDateTo": _dmy(chunk_end), "max_sector_stopovers": MAX_STOPOVERS[stops]})
            for i in items:
                d = date.fromisoformat(i["outbound"]["departureTime"][:10])
                if chunk_start <= d <= chunk_end:
                    prices[d] = min(prices.get(d, round(i["price"])), round(i["price"]))
            chunk_start = chunk_end + timedelta(days=1)
        return prices
