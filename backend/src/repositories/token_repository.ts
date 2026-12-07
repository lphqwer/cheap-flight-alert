// one_time_tokens（確認連結、後台登入連結）與 manage_tokens（管理連結）；只存雜湊（D1）

export type OneTimePurpose = "confirm_subscription" | "admin_login";

export async function insertOneTimeToken(
  db: D1Database,
  t: { tokenHash: string; purpose: OneTimePurpose; subscriberId: number | null; email: string; createdAt: string; expiresAt: string },
): Promise<void> {
  await db
    .prepare("INSERT INTO one_time_tokens (token_hash, purpose, subscriber_id, email, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)")
    .bind(t.tokenHash, t.purpose, t.subscriberId, t.email, t.createdAt, t.expiresAt)
    .run();
}

/** 未使用且未過期的 token；過期判斷：expires_at > now */
export async function findUsableOneTimeToken(
  db: D1Database,
  tokenHash: string,
  purpose: OneTimePurpose,
  nowIso: string,
): Promise<{ subscriber_id: number | null; email: string } | null> {
  return db
    .prepare("SELECT subscriber_id, email FROM one_time_tokens WHERE token_hash = ? AND purpose = ? AND used_at IS NULL AND expires_at > ?")
    .bind(tokenHash, purpose, nowIso)
    .first();
}

/** 把該訂閱者所有未使用的確認連結標為已使用 */
export async function useConfirmTokens(db: D1Database, subscriberId: number, nowIso: string): Promise<void> {
  await db
    .prepare("UPDATE one_time_tokens SET used_at = ? WHERE subscriber_id = ? AND purpose = 'confirm_subscription' AND used_at IS NULL")
    .bind(nowIso, subscriberId)
    .run();
}

export async function insertManageToken(db: D1Database, tokenHash: string, subscriberId: number, nowIso: string): Promise<void> {
  await db.prepare("INSERT INTO manage_tokens (token_hash, subscriber_id, created_at) VALUES (?, ?, ?)").bind(tokenHash, subscriberId, nowIso).run();
}

/** 管理連結驗證：找不到即無效 */
export async function findManageTokenSubscriberId(db: D1Database, tokenHash: string): Promise<number | null> {
  return db.prepare("SELECT subscriber_id FROM manage_tokens WHERE token_hash = ?").bind(tokenHash).first<number>("subscriber_id");
}
