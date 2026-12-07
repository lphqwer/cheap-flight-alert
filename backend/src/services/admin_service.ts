// 後台：登入（email 登入連結 → 7 天 session）與管理設定的驗證
import { destinationError } from "../../../shared/destination_validation";
import type { MailSender } from "../integrations/gmail_smtp_sender";
import {
  isValidAdminSession,
  listAllDestinations,
  listLegDaily,
  redeemAdminLoginToken,
  saveDestinations,
  updateAdminSettings,
  updateInviteCode,
  type AdminDestination,
  type AdminSettings,
} from "../repositories/admin_repository";
import { insertOneTimeToken } from "../repositories/token_repository";
import { inviteCodeHash } from "./invite_code_service";
import { sendRateLimitedMail } from "./mail_rate_limit_service";
import { generateToken, sha256Hex, utcIso } from "./token_crypto";

export const ADMIN_LOGIN_TTL_MS = 15 * 60_000;
export const ADMIN_SESSION_TTL_MS = 7 * 24 * 3600_000;

const normalizeEmail = (s: unknown) => (typeof s === "string" ? s.trim().toLowerCase() : "");

/** 只有 email 與 ADMIN_EMAIL 相同才寄登入信（經 5 分鐘限流）；呼叫端對任何輸入都回同一個回應 */
export async function requestLoginLink(
  deps: { db: D1Database; sender: MailSender; now: Date; siteUrl: string; adminEmail: string | undefined },
  email: unknown,
): Promise<void> {
  const admin = normalizeEmail(deps.adminEmail);
  if (!admin || normalizeEmail(email) !== admin) return;
  const { db, now } = deps;
  await sendRateLimitedMail(db, deps.sender, now, admin, "admin_login", async () => {
    const token = generateToken();
    await insertOneTimeToken(db, {
      tokenHash: await sha256Hex(token),
      purpose: "admin_login",
      subscriberId: null,
      email: admin,
      createdAt: utcIso(now),
      expiresAt: utcIso(new Date(now.getTime() + ADMIN_LOGIN_TTL_MS)),
    });
    return {
      to: admin,
      subject: "「便宜機票通知」後台登入連結",
      text: [
        "您好：",
        "",
        "請開啟下面的連結登入後台（15 分鐘內有效，只能使用一次）：",
        "",
        `${deps.siteUrl}/admin?token=${token}`,
        "",
        "如果不是您本人操作，請忽略這封信。",
      ].join("\n"),
    };
  });
}

/** 登入連結有效時核銷並建立 7 天 session，回傳 session token（只放進 cookie，資料庫存雜湊）；無效回傳 null */
export async function createSession(db: D1Database, token: string, now: Date): Promise<string | null> {
  if (!token) return null;
  const session = generateToken();
  const ok = await redeemAdminLoginToken(db, await sha256Hex(token), utcIso(now), await sha256Hex(session), utcIso(new Date(now.getTime() + ADMIN_SESSION_TTL_MS)));
  return ok ? session : null;
}

export async function isAdmin(db: D1Database, session: string | null, now: Date): Promise<boolean> {
  return !!session && isValidAdminSession(db, await sha256Hex(session), utcIso(now));
}

export type Saved<T> = { ok: true; value: T } | { ok: false; message: string };

const isInt = (v: unknown): v is number => Number.isSafeInteger(v);

export async function saveSettings(db: D1Database, input: unknown, now: Date): Promise<Saved<AdminSettings>> {
  const o = (input ?? {}) as Record<string, unknown>;
  const s = {
    defaultThresholdPct: o.defaultThresholdPct,
    thresholdMinPct: o.thresholdMinPct,
    thresholdMaxPct: o.thresholdMaxPct,
    subscriberLimit: o.subscriberLimit,
  };
  if (!Object.values(s).every(isInt)) return { ok: false, message: "請輸入整數" };
  const v = s as AdminSettings;
  if (!(1 <= v.thresholdMinPct && v.thresholdMinPct <= v.thresholdMaxPct && v.thresholdMaxPct <= 99))
    return { ok: false, message: "門檻範圍需在 1–99 之間，且最小值不大於最大值" };
  if (v.defaultThresholdPct < v.thresholdMinPct || v.defaultThresholdPct > v.thresholdMaxPct) return { ok: false, message: "預設門檻需在允許範圍內" };
  if (v.subscriberLimit < 1) return { ok: false, message: "名額上限至少 1" };
  await updateAdminSettings(db, v, utcIso(now));
  return { ok: true, value: v };
}

/** 換邀請碼：明文（去除前後空白）與雜湊一起寫入；已訂閱者不受影響 */
export async function changeInviteCode(db: D1Database, pepper: string | undefined, input: unknown, now: Date): Promise<Saved<string>> {
  if (!pepper) throw new Error("TOKEN_PEPPER 未設定");
  const raw = (input as { inviteCode?: unknown } | null)?.inviteCode;
  const code = typeof raw === "string" ? raw.trim() : "";
  if (!code || code.length > 100) return { ok: false, message: "邀請碼需為 1–100 個字元" };
  await updateInviteCode(db, code, await inviteCodeHash(pepper, code), utcIso(now));
  return { ok: true, value: code };
}

/** 以整份清單取代：須包含所有既有城市（只能停用、不能刪除），沒有 id 的為新增 */
export async function replaceDestinations(db: D1Database, input: unknown): Promise<Saved<AdminDestination[]>> {
  const list = (input as { destinations?: unknown } | null)?.destinations;
  if (!Array.isArray(list) || !list.every((d) => d && typeof d === "object")) return { ok: false, message: "格式錯誤" };
  for (const d of list) {
    const e = destinationError(d);
    if (e) return { ok: false, message: e };
  }
  const rows = (list as AdminDestination[]).map((d) => ({ ...d, cityName: d.cityName.trim(), countryName: d.countryName.trim() }));
  const existing = new Map((await listAllDestinations(db)).map((d) => [d.id, d]));
  const ids = rows.filter((d) => d.id !== undefined).map((d) => d.id);
  if (ids.length !== existing.size || new Set(ids).size !== ids.length || !ids.every((id) => existing.has(id)))
    return { ok: false, message: "清單需包含所有既有城市（城市不能刪除，請改為停用）" };
  if (rows.some((d) => d.id !== undefined && (existing.get(d.id)!.countryCode !== d.countryCode || existing.get(d.id)!.cityCode !== d.cityCode)))
    return { ok: false, message: "既有城市的國家代碼與城市代碼不能修改" };
  if (new Set(rows.map((d) => d.cityCode)).size !== rows.length) return { ok: false, message: "城市代碼重複" };
  const country = new Map<string, string>();
  for (const d of rows) {
    const key = `${d.countryName}|${d.countrySort}`;
    if ((country.get(d.countryCode) ?? key) !== key) return { ok: false, message: `${d.countryCode}：同一國家的名稱與排序需一致` };
    country.set(d.countryCode, key);
  }
  await saveDestinations(db, rows);
  return { ok: true, value: await listAllDestinations(db) };
}

export const TREND_DAYS = 365;

/**
 * 價格走勢：航段每天掃描到的整年日曆中的最低價（走勢圖每點＝一個掃描日）。
 * 查詢參數不完整或不合法 → 驗證失敗。
 */
export async function priceTrend(db: D1Database, q: URLSearchParams): Promise<Saved<{ scanDate: string; minPriceTwd: number | null }[]>> {
  const direction = q.get("direction"), originId = q.get("originId"), stops = q.get("stops"), rawId = q.get("destinationId");
  // 先驗原始字串：缺參數時 get 回 null，而 Number(null) 是 0（Review B-3）
  if (!["outbound", "return"].includes(direction!) || !originId || !/^[1-9]\d{0,9}$/.test(rawId ?? "") || !["nonstop", "one_stop"].includes(stops!))
    return { ok: false, message: "請選擇航線" };
  const destinationId = Number(rawId);
  const rows = await listLegDaily(db, { direction: direction!, originId, destinationId, stops: stops! }, TREND_DAYS);
  return {
    ok: true,
    value: rows.map((r) => {
      const prices = Object.values(JSON.parse(r.pricesJson) as Record<string, number>).filter((p) => typeof p === "number");
      return { scanDate: r.scanDate, minPriceTwd: prices.length ? Math.min(...prices) : null };
    }),
  };
}
