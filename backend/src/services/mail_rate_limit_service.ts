// 同一 email 的確認信、管理連結信、後台登入信合計 5 分鐘內最多 1 封（Ticket 08 的登入信也走這裡）
import type { MailSender, OutgoingMail } from "../integrations/gmail_smtp_sender";
import { releaseMailSlot, reserveMailSlot } from "../repositories/mail_send_repository";
import { utcIso } from "./token_crypto";

export type MailKind = "confirm_subscription" | "manage_link" | "admin_login";
export const MAIL_INTERVAL_MS = 5 * 60_000;

export class MailSendError extends Error {}

/**
 * 先佔位再寄：5 分鐘內已寄過就不呼叫 prepare、回傳 false。
 * prepare 在佔位成功後才執行（建立 token 等寫入只在真的要寄時發生）；回傳 null 表示不寄，釋放佔位並回傳 false。
 * prepare 或寄信失敗時刪除佔位，讓使用者可立即重試；寄信失敗拋 MailSendError。
 */
export async function sendRateLimitedMail(
  db: D1Database,
  sender: MailSender,
  now: Date,
  email: string,
  kind: MailKind,
  prepare: () => Promise<OutgoingMail | null>,
): Promise<boolean> {
  const slot = await reserveMailSlot(db, email, kind, utcIso(now), utcIso(new Date(now.getTime() - MAIL_INTERVAL_MS)));
  if (slot === null) return false;
  let mail: OutgoingMail | null;
  try {
    mail = await prepare();
  } catch (e) {
    await releaseMailSlot(db, slot);
    throw e;
  }
  if (!mail) {
    await releaseMailSlot(db, slot);
    return false;
  }
  try {
    await sender(mail);
  } catch (e) {
    await releaseMailSlot(db, slot);
    throw new MailSendError(e instanceof Error ? e.message : String(e));
  }
  return true;
}
