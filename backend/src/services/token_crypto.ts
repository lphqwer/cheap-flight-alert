// 隨機 token、雜湊與時間格式（演算法見 AGENTS.md「Token 雜湊」）

const toHex = (buf: ArrayBuffer) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
const utf8 = (s: string) => new TextEncoder().encode(s);

/** 32 bytes 隨機值的 base64url（43 字元，不含 =） */
export function generateToken(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** 小寫 hex(SHA-256(UTF-8))：確認連結、登入連結、管理連結 token 的雜湊，不需 pepper */
export async function sha256Hex(s: string): Promise<string> {
  return toHex(await crypto.subtle.digest("SHA-256", utf8(s)));
}

/** 小寫 hex(HMAC-SHA256(key, message))：邀請碼雜湊用 */
export async function hmacSha256Hex(key: string, message: string): Promise<string> {
  const k = await crypto.subtle.importKey("raw", utf8(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return toHex(await crypto.subtle.sign("HMAC", k, utf8(message)));
}

/** 同長度字串的固定時間比較 */
export function timingSafeEqualStr(a: string, b: string): boolean {
  const x = utf8(a);
  const y = utf8(b);
  return x.length === y.length && crypto.subtle.timingSafeEqual(x, y);
}

/** ISO-8601 UTC，到秒：2026-12-04T01:17:00Z */
export const utcIso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "Z");

/** 台灣日期 YYYY-MM-DD */
export const taiwanDate = (d: Date) => new Date(d.getTime() + 8 * 3600_000).toISOString().slice(0, 10);
