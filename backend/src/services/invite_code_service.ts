// 邀請碼：hex(HMAC-SHA256(key=TOKEN_PEPPER, msg=trim(邀請碼)))，區分大小寫（AGENTS.md「邀請碼雜湊」）
import { hmacSha256Hex, timingSafeEqualStr } from "./token_crypto";

export const inviteCodeHash = (pepper: string, code: string) => hmacSha256Hex(pepper, code.trim());

/** storedHash 為 NULL（尚未設定邀請碼）或 pepper 未設定時一律不通過 */
export async function inviteCodeMatches(storedHash: string | null, pepper: string | undefined, code: string): Promise<boolean> {
  if (!storedHash || !pepper) return false;
  return timingSafeEqualStr(await inviteCodeHash(pepper, code), storedHash);
}
