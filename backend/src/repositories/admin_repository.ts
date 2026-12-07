// 後台：登入連結核銷、session、設定、邀請碼、訂閱者名單、目的地清單（D1）
import type { SubscriberStatus } from "./subscriber_repository";

const VALID_LOGIN_TOKEN = "token_hash = ?1 AND purpose = 'admin_login' AND used_at IS NULL AND expires_at > ?2";

/**
 * 登入連結未使用且未過期時，建立 session 並核銷連結；回傳是否成功。
 * 兩個陳述式在同一交易（batch）：任一失敗都不核銷；同一連結並行兌換只會成功一次。
 */
export async function redeemAdminLoginToken(db: D1Database, tokenHash: string, nowIso: string, sessionHash: string, expiresAt: string): Promise<boolean> {
  const [inserted] = await db.batch([
    db
      .prepare(`INSERT INTO admin_sessions (session_hash, created_at, expires_at) SELECT ?3, ?2, ?4 WHERE EXISTS (SELECT 1 FROM one_time_tokens WHERE ${VALID_LOGIN_TOKEN})`)
      .bind(tokenHash, nowIso, sessionHash, expiresAt),
    db.prepare(`UPDATE one_time_tokens SET used_at = ?2 WHERE ${VALID_LOGIN_TOKEN}`).bind(tokenHash, nowIso),
  ]);
  return inserted.meta.changes > 0;
}

export async function isValidAdminSession(db: D1Database, sessionHash: string, nowIso: string): Promise<boolean> {
  return (await db.prepare("SELECT 1 AS ok FROM admin_sessions WHERE session_hash = ? AND expires_at > ?").bind(sessionHash, nowIso).first("ok")) !== null;
}

export interface AdminSettings {
  defaultThresholdPct: number;
  thresholdMinPct: number;
  thresholdMaxPct: number;
  subscriberLimit: number;
}

export async function getAdminSettings(db: D1Database): Promise<AdminSettings> {
  return (await db
    .prepare(
      `SELECT default_threshold_pct AS defaultThresholdPct, threshold_min_pct AS thresholdMinPct,
         threshold_max_pct AS thresholdMaxPct, subscriber_limit AS subscriberLimit FROM settings WHERE id = 1`,
    )
    .first<AdminSettings>())!;
}

export async function updateAdminSettings(db: D1Database, s: AdminSettings, nowIso: string): Promise<void> {
  await db
    .prepare(
      `UPDATE settings SET default_threshold_pct = ?, threshold_min_pct = ?, threshold_max_pct = ?, subscriber_limit = ?, updated_at = ?
       WHERE id = 1`,
    )
    .bind(s.defaultThresholdPct, s.thresholdMinPct, s.thresholdMaxPct, s.subscriberLimit, nowIso)
    .run();
}

export async function getInviteCode(db: D1Database): Promise<string | null> {
  return db.prepare("SELECT invite_code FROM settings WHERE id = 1").first<string | null>("invite_code");
}

/** 明文與雜湊一起換（單一陳述式），兩者不會不一致 */
export async function updateInviteCode(db: D1Database, code: string, hash: string, nowIso: string): Promise<void> {
  await db.prepare("UPDATE settings SET invite_code = ?, invite_code_hash = ?, updated_at = ? WHERE id = 1").bind(code, hash, nowIso).run();
}

export interface AdminSubscriber {
  id: number;
  email: string;
  status: SubscriberStatus;
  createdAt: string;
  confirmedAt: string | null;
}

export async function listSubscribers(db: D1Database): Promise<AdminSubscriber[]> {
  const { results } = await db
    .prepare("SELECT id, email, status, created_at AS createdAt, confirmed_at AS confirmedAt FROM subscribers ORDER BY id")
    .all<AdminSubscriber>();
  return results;
}

/** 回傳是否找到該訂閱者 */
export async function disableSubscriber(db: D1Database, id: number, nowIso: string): Promise<boolean> {
  const r = await db.prepare("UPDATE subscribers SET status = 'disabled', updated_at = ? WHERE id = ?").bind(nowIso, id).run();
  return r.meta.changes > 0;
}

export interface AdminDestination {
  id?: number; // 新增的城市沒有 id
  countryCode: string;
  countryName: string;
  countrySort: number;
  cityCode: string;
  cityName: string;
  airportCodes: string;
  enabled: boolean;
  sortOrder: number;
}

export async function listAllDestinations(db: D1Database): Promise<AdminDestination[]> {
  const { results } = await db
    .prepare(
      `SELECT id, country_code AS countryCode, country_name_zh AS countryName, country_sort AS countrySort, city_code AS cityCode,
         city_name_zh AS cityName, airport_codes AS airportCodes, enabled, sort_order AS sortOrder
       FROM destinations ORDER BY country_sort, sort_order, id`,
    )
    .all<Omit<AdminDestination, "enabled"> & { enabled: number }>();
  return results.map((r) => ({ ...r, enabled: r.enabled === 1 }));
}

/** 有 id 的更新、沒有 id 的新增（單一交易）。既有城市的國家代碼與城市代碼不改（訂閱條件與查價以此識別），也不刪除。 */
export async function saveDestinations(db: D1Database, list: AdminDestination[]): Promise<void> {
  await db.batch(
    list.map((d) =>
      d.id === undefined
        ? db
            .prepare(
              `INSERT INTO destinations (country_code, country_name_zh, country_sort, city_code, city_name_zh, airport_codes, enabled, sort_order)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
            )
            .bind(d.countryCode, d.countryName, d.countrySort, d.cityCode, d.cityName, d.airportCodes, d.enabled ? 1 : 0, d.sortOrder)
        : db
            .prepare(
              `UPDATE destinations SET country_name_zh = ?, country_sort = ?, city_name_zh = ?, airport_codes = ?, enabled = ?, sort_order = ?
               WHERE id = ?`,
            )
            .bind(d.countryName, d.countrySort, d.cityName, d.airportCodes, d.enabled ? 1 : 0, d.sortOrder, d.id),
    ),
  );
}

// ---- 監控（Ticket 09）：runs、notifications、leg_calendars_daily 由查價程式寫入，這裡只讀 ----

export interface AdminRun {
  id: number;
  slot: "morning" | "evening";
  slotDate: string;
  attempt: number; // 1＝主排程、2 以上＝重試
  status: "running" | "success" | "failed" | "skipped";
  source: "google" | "kiwi" | null;
  startedAt: string;
  finishedAt: string | null;
}

/** 最近 limit 輪（新到舊）與最後一次成功的時間 */
export async function listRuns(db: D1Database, limit: number): Promise<{ lastSuccessAt: string | null; runs: AdminRun[] }> {
  const [last, runs] = await db.batch([
    db.prepare("SELECT MAX(COALESCE(finished_at, started_at)) AS t FROM runs WHERE status = 'success'"),
    db
      .prepare(
        `SELECT id, slot, slot_date AS slotDate, attempt, status, source, started_at AS startedAt, finished_at AS finishedAt
         FROM runs ORDER BY started_at DESC, id DESC LIMIT ?`,
      )
      .bind(limit),
  ]);
  return { lastSuccessAt: (last.results[0] as { t: string | null }).t, runs: runs.results as AdminRun[] };
}

export interface AdminNotification {
  id: number;
  email: string;
  itineraryKey: string; // 出發機場群|目的地城市|回程機場群|去程日期|回程日期|轉機類別
  // 以下取自 confirmed_offers；offer_id 為 NULL 時皆為 null，前端改顯示行程鍵
  originName: string | null;
  cityName: string | null;
  returnOriginName: string | null;
  departDate: string | null;
  returnDate: string | null;
  stops: "nonstop" | "one_stop" | null;
  priceTwd: number;
  sentAt: string;
}

export async function listNotifications(db: D1Database, limit: number): Promise<AdminNotification[]> {
  const { results } = await db
    .prepare(
      `SELECT n.id, s.email, n.itinerary_key AS itineraryKey, o.name_zh AS originName, d.city_name_zh AS cityName,
         r.name_zh AS returnOriginName, c.depart_date AS departDate, c.return_date AS returnDate, c.stops,
         n.price_twd AS priceTwd, n.sent_at AS sentAt
       FROM notifications n
       JOIN subscribers s ON s.id = n.subscriber_id
       LEFT JOIN confirmed_offers c ON c.id = n.offer_id
       LEFT JOIN origins o ON o.id = c.origin_id
       LEFT JOIN destinations d ON d.id = c.destination_id
       LEFT JOIN origins r ON r.id = c.return_origin_id
       ORDER BY n.sent_at DESC, n.id DESC LIMIT ?`,
    )
    .bind(limit)
    .all<AdminNotification>();
  return results;
}

export interface TrendRoute {
  direction: "outbound" | "return";
  originId: string;
  originName: string;
  destinationId: number;
  cityName: string;
  stops: "nonstop" | "one_stop";
}

/** 每日歷史表中出現過的航段 */
export async function listTrendRoutes(db: D1Database): Promise<TrendRoute[]> {
  const { results } = await db
    .prepare(
      `SELECT DISTINCT l.direction, l.origin_id AS originId, o.name_zh AS originName, l.destination_id AS destinationId,
         d.city_name_zh AS cityName, l.stops, o.sort_order AS os, d.country_sort AS cs, d.sort_order AS ds
       FROM leg_calendars_daily l JOIN origins o ON o.id = l.origin_id JOIN destinations d ON d.id = l.destination_id
       ORDER BY os, cs, ds, l.direction, l.stops`,
    )
    .all<TrendRoute & Record<string, unknown>>();
  return results.map(({ direction, originId, originName, destinationId, cityName, stops }) => ({ direction, originId, originName, destinationId, cityName, stops }));
}

/** 某航段最近 limit 天的每日歷史（舊到新） */
export async function listLegDaily(
  db: D1Database,
  route: { direction: string; originId: string; destinationId: number; stops: string },
  limit: number,
): Promise<{ scanDate: string; pricesJson: string }[]> {
  const { results } = await db
    .prepare(
      `SELECT scanDate, pricesJson FROM (
         SELECT scan_date AS scanDate, prices_json AS pricesJson FROM leg_calendars_daily
         WHERE direction = ? AND origin_id = ? AND destination_id = ? AND stops = ? ORDER BY scan_date DESC LIMIT ?
       ) ORDER BY scanDate`,
    )
    .bind(route.direction, route.originId, route.destinationId, route.stops, limit)
    .all<{ scanDate: string; pricesJson: string }>();
  return results;
}
