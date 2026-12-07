// 訂閱與確認
import { taiwanDate, validateSubscription, type FieldError, type ValidationContext } from "../../../shared/subscription_validation";
import type { MailSender, OutgoingMail } from "../integrations/gmail_smtp_sender";
import { getSettings, listEnabledDestinations, listOrigins, type SettingsRow } from "../repositories/settings_repository";
import { activateIfQuotaAvailable, findSubscriberByEmail, findSubscriberById, savePendingSubscriber } from "../repositories/subscriber_repository";
import { findUsableOneTimeToken, insertManageToken, insertOneTimeToken, useConfirmTokens } from "../repositories/token_repository";
import { inviteCodeMatches } from "./invite_code_service";
import { sendRateLimitedMail } from "./mail_rate_limit_service";
import { isQuotaFull } from "./quota_service";
import { generateToken, sha256Hex, utcIso } from "./token_crypto";

export interface SubscriptionDeps {
  db: D1Database;
  pepper: string | undefined;
  sender: MailSender;
  now: Date;
  siteUrl: string; // 信中連結的站台網址，取自請求的 origin
}

export const CONFIRM_TTL_MS = 24 * 3600_000;

export async function getPublicOptions(db: D1Database, now: Date) {
  const [settings, destinations, origins, full] = await Promise.all([getSettings(db), listEnabledDestinations(db), listOrigins(db), isQuotaFull(db)]);
  return {
    destinations,
    origins,
    threshold: { default: settings.default_threshold_pct, min: settings.threshold_min_pct, max: settings.threshold_max_pct },
    full,
    today: taiwanDate(now),
    now: utcIso(now), // 前端以此校正本機時鐘，送出當下的「今天」與 Worker 一致
  };
}

/** 訂閱與管理頁修改共用的驗證依據：台灣今天、settings 的門檻範圍、啟用的目的地與出發地 */
export async function loadValidationContext(db: D1Database, now: Date): Promise<{ settings: SettingsRow; ctx: ValidationContext }> {
  const [settings, destinations, origins] = await Promise.all([getSettings(db), listEnabledDestinations(db), listOrigins(db)]);
  const ctx: ValidationContext = {
    today: taiwanDate(now),
    thresholdMin: settings.threshold_min_pct,
    thresholdMax: settings.threshold_max_pct,
    destinations,
    originIds: origins.map((o) => o.id),
  };
  return { settings, ctx };
}

export type SubscribeResult =
  | { kind: "accepted" } // 新訂閱、已訂閱、頻率限制、停用者都回這個，不透露 email 是否存在
  | { kind: "invalid"; errors: FieldError[] }
  | { kind: "invalid_invite_code" }
  | { kind: "quota_full" };

export async function subscribe(deps: SubscriptionDeps, input: unknown): Promise<SubscribeResult> {
  const { db, now } = deps;
  const { settings, ctx } = await loadValidationContext(db, now);
  const v = validateSubscription(input, ctx);
  if (!v.ok) return { kind: "invalid", errors: v.errors };
  if (!(await inviteCodeMatches(settings.invite_code_hash, deps.pepper, v.value.inviteCode))) return { kind: "invalid_invite_code" };
  // 額滿時不分 email 一律拒絕，避免以回應差異判斷 email 是否已訂閱
  if (await isQuotaFull(db)) return { kind: "quota_full" };

  const { email } = v.value;
  const existing = await findSubscriberByEmail(db, email);
  if (existing?.status === "disabled") return { kind: "accepted" }; // 被管理者停用：不寄信、不改狀態
  const nowIso = utcIso(now);
  // kind 只用於頻率限制紀錄；實際寄哪一種信，依寫入當下的狀態決定（避免與並行的確認交錯）
  const kind = existing?.status === "active" ? "manage_link" : "confirm_subscription";
  await sendRateLimitedMail(db, deps.sender, now, email, kind, async () => {
    const pendingId = await savePendingSubscriber(db, email, v.value, nowIso);
    if (pendingId !== null) {
      const token = generateToken();
      await insertOneTimeToken(db, {
        tokenHash: await sha256Hex(token),
        purpose: "confirm_subscription",
        subscriberId: pendingId,
        email,
        createdAt: nowIso,
        expiresAt: utcIso(new Date(now.getTime() + CONFIRM_TTL_MS)),
      });
      return confirmMail(email, deps.siteUrl, token);
    }
    // 寫入當下已是 active（含剛被並行確認）：只寄管理連結，不改條件
    const current = await findSubscriberByEmail(db, email);
    if (current?.status !== "active") return null; // 期間被停用
    const token = generateToken();
    await insertManageToken(db, await sha256Hex(token), current.id, nowIso);
    return manageLinkMail(email, deps.siteUrl, token);
  });
  return { kind: "accepted" };
}

export type ConfirmResult = "confirmed" | "invalid_token" | "quota_full";

export async function confirmSubscription(db: D1Database, token: string, now: Date): Promise<ConfirmResult> {
  if (!token) return "invalid_token";
  const nowIso = utcIso(now);
  const row = await findUsableOneTimeToken(db, await sha256Hex(token), "confirm_subscription", nowIso);
  if (!row || row.subscriber_id === null) return "invalid_token";
  if (await activateIfQuotaAvailable(db, row.subscriber_id, nowIso)) {
    await useConfirmTokens(db, row.subscriber_id, nowIso);
    return "confirmed";
  }
  // 額滿時不消耗 token：24 小時內空出名額仍可用同一連結確認
  return (await findSubscriberById(db, row.subscriber_id))?.status === "pending" ? "quota_full" : "invalid_token";
}

function confirmMail(to: string, siteUrl: string, token: string): OutgoingMail {
  const url = `${siteUrl}/confirm?token=${token}`;
  return {
    to,
    subject: "請確認訂閱「便宜機票通知」",
    text: [
      "您好：",
      "",
      "我們收到以這個 email 訂閱「便宜機票通知」的申請。請在 24 小時內開啟下面的連結完成確認：",
      "",
      url,
      "",
      "連結只能使用一次。如果不是您本人申請，請忽略這封信，訂閱不會生效。",
    ].join("\n"),
  };
}

/** 管理連結格式與 Ticket 04、06 共用：<站台>/manage?token=<token>，取消訂閱加 &action=unsubscribe */
function manageLinkMail(to: string, siteUrl: string, token: string): OutgoingMail {
  const manage = `${siteUrl}/manage?token=${token}`;
  const unsubscribe = `${manage}&action=unsubscribe`;
  return {
    to,
    subject: "「便宜機票通知」管理訂閱連結",
    text: [
      "您好：",
      "",
      "這個 email 已經訂閱「便宜機票通知」，因此這次沒有建立新的訂閱。",
      "",
      "查看或修改訂閱條件：",
      manage,
      "",
      "取消訂閱：",
      unsubscribe,
      "",
      "這是您專屬的連結，請勿轉寄。如果不是您本人操作，請忽略這封信。",
    ].join("\n"),
    headers: { "List-Unsubscribe": `<${unsubscribe}>` },
  };
}
