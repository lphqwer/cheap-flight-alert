// subscribers 與訂閱條件明細（D1）
import type { SubscriptionConditions } from "../../../shared/subscription_validation";

export type SubscriberStatus = "pending" | "active" | "disabled" | "unsubscribed";

export interface SubscriberRow {
  id: number;
  status: SubscriberStatus;
}

export async function findSubscriberByEmail(db: D1Database, email: string): Promise<SubscriberRow | null> {
  return db.prepare("SELECT id, status FROM subscribers WHERE email = ?").bind(email).first<SubscriberRow>();
}

export async function findSubscriberById(db: D1Database, id: number): Promise<SubscriberRow | null> {
  return db.prepare("SELECT id, status FROM subscribers WHERE id = ?").bind(id).first<SubscriberRow>();
}

export async function countActiveSubscribers(db: D1Database): Promise<number> {
  return (await db.prepare("SELECT count(*) AS n FROM subscribers WHERE status = 'active'").first<number>("n")) ?? 0;
}

/**
 * 新增 pending 訂閱，或把既有 pending／unsubscribed 的同一 email 重設為 pending 並換成新條件（單一交易）。
 * 回傳 pending 訂閱者 id；該 email 在寫入當下是 active 或 disabled 時不改任何資料並回傳 null。
 */
export async function savePendingSubscriber(db: D1Database, email: string, c: SubscriptionConditions, nowIso: string): Promise<number | null> {
  // 條件明細只寫給「寫入當下仍為 pending」的列：並行確認已改成 active 時，以下陳述式都不影響任何列
  const statements = [
    db
      .prepare(
        `INSERT INTO subscribers (email, status, threshold_pct, max_price_twd, stops, min_days, max_days, any_time, created_at, updated_at)
         VALUES (?1, 'pending', ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?8)
         ON CONFLICT (email) DO UPDATE SET status = 'pending', threshold_pct = ?2, max_price_twd = ?3, stops = ?4,
           min_days = ?5, max_days = ?6, any_time = ?7, updated_at = ?8, confirmed_at = NULL
         WHERE subscribers.status IN ('pending', 'unsubscribed')`,
      )
      .bind(email, c.thresholdPct, c.maxPriceTwd, c.stops, c.minDays, c.maxDays, c.anyTime ? 1 : 0, nowIso),
    ...replaceConditionRows(db, "s.email = ?1 AND s.status = 'pending'", email, c),
    db.prepare("SELECT s.id FROM subscribers s WHERE s.email = ?1 AND s.status = 'pending'").bind(email),
  ];
  const results = await db.batch<{ id: number }>(statements);
  return results.at(-1)!.results[0]?.id ?? null;
}

/** 名額未滿時把 pending 改為 active；回傳是否有改到（單一陳述式，避免並行確認超出名額）。 */
export async function activateIfQuotaAvailable(db: D1Database, id: number, nowIso: string): Promise<boolean> {
  const result = await db
    .prepare(
      `UPDATE subscribers SET status = 'active', confirmed_at = ?2, updated_at = ?2
       WHERE id = ?1 AND status = 'pending'
         AND (SELECT count(*) FROM subscribers WHERE status = 'active') < (SELECT subscriber_limit FROM settings WHERE id = 1)`,
    )
    .bind(id, nowIso)
    .run();
  return result.meta.changes > 0;
}

/** 把條件明細（目的地、出發地、日期區間）整批換新；只作用於符合 where（別名 s、參數 ?1＝key）的訂閱者列 */
function replaceConditionRows(db: D1Database, where: string, key: string | number, c: SubscriptionConditions): D1PreparedStatement[] {
  const target = `FROM subscribers s WHERE ${where}`;
  return [
    ...["subscriber_destinations", "subscriber_origins", "subscriber_date_ranges"].map((table) =>
      db.prepare(`DELETE FROM ${table} WHERE subscriber_id IN (SELECT s.id ${target})`).bind(key),
    ),
    ...c.countries.map((cc) =>
      db.prepare(`INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id) SELECT s.id, ?2, NULL ${target}`).bind(key, cc),
    ),
    ...c.cityIds.map((id) =>
      db
        .prepare(
          `INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id)
           SELECT s.id, d.country_code, d.id FROM subscribers s JOIN destinations d ON d.id = ?2 WHERE ${where}`,
        )
        .bind(key, id),
    ),
    ...c.origins.map((o) => db.prepare(`INSERT INTO subscriber_origins (subscriber_id, origin_id) SELECT s.id, ?2 ${target}`).bind(key, o)),
    ...c.dateRanges.map((r) =>
      db.prepare(`INSERT INTO subscriber_date_ranges (subscriber_id, start_date, end_date) SELECT s.id, ?2, ?3 ${target}`).bind(key, r.start, r.end),
    ),
  ];
}

export interface ManagedSubscription {
  email: string;
  status: SubscriberStatus;
  conditions: SubscriptionConditions;
  unavailableDestinations: string[]; // 已選但已下架的目的地名稱（公開選項只含啟用中的，管理頁無從得知名稱）
}

/** 管理頁讀取：訂閱者 email、狀態與全部條件 */
export async function getManagedSubscription(db: D1Database, id: number): Promise<ManagedSubscription | null> {
  const [sub, dests, origins, ranges] = await db.batch<Record<string, any>>([
    db.prepare("SELECT email, status, threshold_pct, max_price_twd, stops, min_days, max_days, any_time FROM subscribers WHERE id = ?").bind(id),
    db
      .prepare(
        `SELECT sd.country_code, sd.destination_id, c.city_name_zh AS city, c.enabled AS city_enabled,
           (SELECT d.country_name_zh FROM destinations d WHERE d.country_code = sd.country_code LIMIT 1) AS country,
           EXISTS (SELECT 1 FROM destinations d WHERE d.country_code = sd.country_code AND d.enabled = 1) AS country_enabled
         FROM subscriber_destinations sd LEFT JOIN destinations c ON c.id = sd.destination_id
         WHERE sd.subscriber_id = ? ORDER BY sd.id`,
      )
      .bind(id),
    db.prepare("SELECT origin_id FROM subscriber_origins WHERE subscriber_id = ? ORDER BY origin_id").bind(id),
    db.prepare("SELECT start_date, end_date FROM subscriber_date_ranges WHERE subscriber_id = ? ORDER BY start_date, end_date").bind(id),
  ]);
  const s = sub.results[0];
  if (!s) return null;
  return {
    email: s.email,
    status: s.status,
    conditions: {
      countries: dests.results.filter((d) => d.destination_id === null).map((d) => d.country_code),
      cityIds: dests.results.filter((d) => d.destination_id !== null).map((d) => d.destination_id),
      origins: origins.results.map((o) => o.origin_id),
      anyTime: s.any_time === 1,
      dateRanges: ranges.results.map((r) => ({ start: r.start_date, end: r.end_date })),
      minDays: s.min_days,
      maxDays: s.max_days,
      stops: s.stops,
      thresholdPct: s.threshold_pct,
      maxPriceTwd: s.max_price_twd,
    },
    unavailableDestinations: dests.results
      .filter((d) => (d.destination_id === null ? !d.country_enabled : !d.city_enabled))
      .map((d) => (d.destination_id === null ? `${d.country}（全部城市）` : d.city)),
  };
}

/** 只改 active 訂閱者的條件（單一交易）；回傳是否有改到 */
export async function updateActiveConditions(db: D1Database, id: number, c: SubscriptionConditions, nowIso: string): Promise<boolean> {
  // 明細先依 active 條件寫入，最後才更新主列，主列的 changes 即代表整批是否生效
  const where = "s.id = ?1 AND s.status = 'active'";
  const results = await db.batch([
    ...replaceConditionRows(db, where, id, c),
    db
      .prepare(
        `UPDATE subscribers SET threshold_pct = ?2, max_price_twd = ?3, stops = ?4, min_days = ?5, max_days = ?6, any_time = ?7, updated_at = ?8
         WHERE id = ?1 AND status = 'active'`,
      )
      .bind(id, c.thresholdPct, c.maxPriceTwd, c.stops, c.minDays, c.maxDays, c.anyTime ? 1 : 0, nowIso),
  ]);
  return results.at(-1)!.meta.changes > 0;
}

/** 取消訂閱：active／pending → unsubscribed，同一交易讓未用的確認連結失效（否則重新申請後舊連結又能用）；回傳之後的狀態 */
export async function unsubscribe(db: D1Database, id: number, nowIso: string): Promise<SubscriberStatus | null> {
  await db.batch([
    db.prepare("UPDATE subscribers SET status = 'unsubscribed', updated_at = ?1 WHERE id = ?2 AND status IN ('active', 'pending')").bind(nowIso, id),
    db
      .prepare(
        `UPDATE one_time_tokens SET used_at = ?1 WHERE subscriber_id = ?2 AND purpose = 'confirm_subscription' AND used_at IS NULL
         AND EXISTS (SELECT 1 FROM subscribers WHERE id = ?2 AND status = 'unsubscribed')`,
      )
      .bind(nowIso, id),
  ]);
  return (await findSubscriberById(db, id))?.status ?? null;
}
