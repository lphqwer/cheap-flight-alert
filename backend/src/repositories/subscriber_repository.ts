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
  const pending = "FROM subscribers s WHERE s.email = ?1 AND s.status = 'pending'";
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
    ...["subscriber_destinations", "subscriber_origins", "subscriber_date_ranges"].map((table) =>
      db.prepare(`DELETE FROM ${table} WHERE subscriber_id IN (SELECT s.id ${pending})`).bind(email),
    ),
    ...c.countries.map((cc) =>
      db.prepare(`INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id) SELECT s.id, ?2, NULL ${pending}`).bind(email, cc),
    ),
    ...c.cityIds.map((id) =>
      db
        .prepare(
          `INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id)
           SELECT s.id, d.country_code, d.id FROM subscribers s JOIN destinations d ON d.id = ?2 WHERE s.email = ?1 AND s.status = 'pending'`,
        )
        .bind(email, id),
    ),
    ...c.origins.map((o) => db.prepare(`INSERT INTO subscriber_origins (subscriber_id, origin_id) SELECT s.id, ?2 ${pending}`).bind(email, o)),
    ...c.dateRanges.map((r) =>
      db.prepare(`INSERT INTO subscriber_date_ranges (subscriber_id, start_date, end_date) SELECT s.id, ?2, ?3 ${pending}`).bind(email, r.start, r.end),
    ),
    db.prepare(`SELECT s.id ${pending}`).bind(email),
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
