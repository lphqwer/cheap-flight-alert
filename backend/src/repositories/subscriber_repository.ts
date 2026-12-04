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
 * active、disabled 不會被改動：條件明細以「該 email 且 status = pending」找 id，找不到時 NOT NULL 使整批失敗。
 */
export async function savePendingSubscriber(db: D1Database, email: string, c: SubscriptionConditions, nowIso: string): Promise<number> {
  const pendingId = "(SELECT id FROM subscribers WHERE email = ?1 AND status = 'pending')";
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
    db.prepare(`DELETE FROM subscriber_destinations WHERE subscriber_id = ${pendingId}`).bind(email),
    db.prepare(`DELETE FROM subscriber_origins WHERE subscriber_id = ${pendingId}`).bind(email),
    db.prepare(`DELETE FROM subscriber_date_ranges WHERE subscriber_id = ${pendingId}`).bind(email),
    ...c.countries.map((cc) =>
      db.prepare(`INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id) VALUES (${pendingId}, ?2, NULL)`).bind(email, cc),
    ),
    ...c.cityIds.map((id) =>
      db
        .prepare(
          `INSERT INTO subscriber_destinations (subscriber_id, country_code, destination_id)
           SELECT ${pendingId}, country_code, id FROM destinations WHERE id = ?2`,
        )
        .bind(email, id),
    ),
    ...c.origins.map((o) => db.prepare(`INSERT INTO subscriber_origins (subscriber_id, origin_id) VALUES (${pendingId}, ?2)`).bind(email, o)),
    ...c.dateRanges.map((r) =>
      db
        .prepare(`INSERT INTO subscriber_date_ranges (subscriber_id, start_date, end_date) VALUES (${pendingId}, ?2, ?3)`)
        .bind(email, r.start, r.end),
    ),
    db.prepare(`SELECT ${pendingId} AS id`).bind(email),
  ];
  const results = await db.batch<{ id: number | null }>(statements);
  const id = results.at(-1)!.results[0]?.id;
  if (id == null) throw new Error("訂閱者不是 pending，無法寫入條件");
  return id;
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
