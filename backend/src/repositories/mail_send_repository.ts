// mail_send_log：寄信頻率限制的佔位紀錄（D1）
import type { MailKind } from "../services/mail_rate_limit_service";

/** 該 email 在 sinceIso 之後沒有寄信紀錄時寫入一列並回傳 id，否則回傳 null（單一陳述式，並行請求不會都通過）。 */
export async function reserveMailSlot(db: D1Database, email: string, kind: MailKind, nowIso: string, sinceIso: string): Promise<number | null> {
  // shortcut: 舊紀錄不清除（每位 email 每 5 分鐘最多 1 列），量大時再加定期刪除
  return db
    .prepare(
      `INSERT INTO mail_send_log (email, kind, sent_at)
       SELECT ?1, ?2, ?3 WHERE NOT EXISTS (SELECT 1 FROM mail_send_log WHERE email = ?1 AND sent_at > ?4)
       RETURNING id`,
    )
    .bind(email, kind, nowIso, sinceIso)
    .first<number>("id");
}

export async function releaseMailSlot(db: D1Database, id: number): Promise<void> {
  await db.prepare("DELETE FROM mail_send_log WHERE id = ?").bind(id).run();
}
