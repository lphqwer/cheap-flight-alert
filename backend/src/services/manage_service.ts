// 管理訂閱：以管理連結 token 讀取、修改條件或取消訂閱（token 演算法見 AGENTS.md「Token 雜湊」）
import { validateConditions, type FieldError } from "../../../shared/subscription_validation";
import { getManagedSubscription, unsubscribe, updateActiveConditions, type ManagedSubscription } from "../repositories/subscriber_repository";
import { findManageTokenSubscriberId } from "../repositories/token_repository";
import { loadValidationContext } from "./subscription_service";
import { sha256Hex, utcIso } from "./token_crypto";

/** token 對應的訂閱者 id；缺少、亂造或被竄改的 token 都找不到 */
export async function resolveManageToken(db: D1Database, token: string): Promise<number | null> {
  return token ? findManageTokenSubscriberId(db, await sha256Hex(token)) : null;
}

export const readSubscription = (db: D1Database, id: number): Promise<ManagedSubscription | null> => getManagedSubscription(db, id);

export type UpdateResult = { kind: "updated" } | { kind: "invalid"; errors: FieldError[] } | { kind: "not_active" };

/** 驗證規則與訂閱頁同一份（shared/subscription_validation.ts）；只有 active 訂閱可修改 */
export async function updateConditions(db: D1Database, id: number, input: unknown, now: Date): Promise<UpdateResult> {
  const { ctx } = await loadValidationContext(db, now);
  const v = validateConditions(input, ctx);
  if (!v.ok) return { kind: "invalid", errors: v.errors };
  return (await updateActiveConditions(db, id, v.value, utcIso(now))) ? { kind: "updated" } : { kind: "not_active" };
}

/** 取消訂閱；重複取消視為成功。被管理者停用者不可藉此改變狀態（否則可繞過停用重新訂閱） */
export async function cancelSubscription(db: D1Database, id: number, now: Date): Promise<boolean> {
  return (await unsubscribe(db, id, utcIso(now))) === "unsubscribed";
}
