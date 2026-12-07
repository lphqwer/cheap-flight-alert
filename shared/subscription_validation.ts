// 訂閱條件驗證：前端（提示）與 Worker（判定）共用同一份，確保規則一致。
// 只放純函式，不得 import 任何執行環境專屬模組（前端由 Vite、Worker 由 wrangler 各自打包）。

export type Stops = "nonstop" | "one_stop";

export interface SubscriptionConditions {
  countries: string[]; // 整個國家（該國全部啟用城市）
  cityIds: number[]; // 個別城市（destinations.id）
  origins: string[]; // origins.id
  anyTime: boolean; // 隨時都行＝未來 12 個月
  dateRanges: { start: string; end: string }[]; // YYYY-MM-DD，anyTime 時為空
  minDays: number;
  maxDays: number;
  stops: Stops;
  thresholdPct: number;
  maxPriceTwd: number | null;
}

export interface SubscriptionInput extends SubscriptionConditions {
  inviteCode: string;
  email: string;
}

export interface ValidationContext {
  today: string; // 台灣日期 YYYY-MM-DD
  thresholdMin: number;
  thresholdMax: number;
  destinations: { id: number; countryCode: string }[]; // 只含啟用城市
  originIds: string[];
}

export interface FieldError {
  field: string;
  message: string;
}

export type ValidationResult<T> = { ok: true; value: T } | { ok: false; errors: FieldError[] };

const EMAIL_RE = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$/;

const isInt = (v: unknown): v is number => Number.isSafeInteger(v);
const strings = (v: unknown): string[] | null =>
  Array.isArray(v) && v.every((x) => typeof x === "string") ? [...new Set(v as string[])] : null;
const ints = (v: unknown): number[] | null => (Array.isArray(v) && v.every(isInt) ? [...new Set(v as number[])] : null);

function isDate(s: unknown): s is string {
  if (typeof s !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const t = Date.parse(`${s}T00:00:00Z`); // 2026-02-30 這類會被進位，用回轉比對擋掉
  return !Number.isNaN(t) && new Date(t).toISOString().startsWith(s);
}

/** 台灣日期 YYYY-MM-DD（UTC+8，無日光節約） */
export const taiwanDate = (d: Date) => new Date(d.getTime() + 8 * 3600_000).toISOString().slice(0, 10);

/** today 加 12 個月（2/29 → 隔年 2/28） */
export function maxBookableDate(today: string): string {
  const [y, m, d] = today.split("-").map(Number);
  const date = new Date(Date.UTC(y + 1, m - 1, d));
  if (date.getUTCMonth() !== m - 1) date.setUTCDate(0);
  return date.toISOString().slice(0, 10);
}

/** 驗證訂閱條件（不含邀請碼與 email），管理頁修改條件也用這個。 */
export function validateConditions(input: unknown, ctx: ValidationContext): ValidationResult<SubscriptionConditions> {
  const o = (typeof input === "object" && input !== null ? input : {}) as Record<string, unknown>;
  const errors: FieldError[] = [];
  const fail = (field: string, message: string) => errors.push({ field, message });

  const countries = strings(o.countries);
  const cityIds = ints(o.cityIds);
  const enabledCountries = new Set(ctx.destinations.map((d) => d.countryCode));
  const enabledCities = new Set(ctx.destinations.map((d) => d.id));
  if (!countries || !cityIds || countries.length + cityIds.length === 0) fail("destinations", "請至少選擇 1 個目的地");
  else if (!countries.every((c) => enabledCountries.has(c)) || !cityIds.every((c) => enabledCities.has(c)))
    fail("destinations", "目的地不在可選清單中，請重新整理頁面");

  const origins = strings(o.origins);
  if (!origins || origins.length === 0) fail("origins", "請至少選擇 1 個出發地");
  else if (!origins.every((id) => ctx.originIds.includes(id))) fail("origins", "出發地不在可選清單中");

  const anyTime = o.anyTime === true;
  const ranges = Array.isArray(o.dateRanges) ? (o.dateRanges as { start?: unknown; end?: unknown }[]) : null;
  const lastDate = maxBookableDate(ctx.today);
  if (!anyTime) {
    if (!ranges || ranges.length === 0) fail("dateRanges", "請至少選 1 段日期，或勾選「隨時都行」");
    else if (!ranges.every((r) => typeof r === "object" && r !== null && isDate(r.start) && isDate(r.end)))
      fail("dateRanges", "請選擇完整的開始與結束日期");
    else if (!ranges.every((r) => (r.start as string) <= (r.end as string)))
      fail("dateRanges", "開始日期不可晚於結束日期");
    else if (!ranges.every((r) => (r.start as string) >= ctx.today && (r.end as string) <= lastDate))
      fail("dateRanges", `日期須介於今天（${ctx.today}）與 12 個月後（${lastDate}）之間`);
  }

  const { minDays, maxDays } = o;
  if (!isInt(minDays) || !isInt(maxDays) || minDays < 1 || minDays > maxDays || maxDays > 30)
    fail("days", "天數須為整數，且 1 ≤ 最少天數 ≤ 最多天數 ≤ 30");

  if (o.stops !== "nonstop" && o.stops !== "one_stop") fail("stops", "請選擇「只要直飛」或「最多轉機 1 次」");

  const t = o.thresholdPct;
  if (!isInt(t) || t < ctx.thresholdMin || t > ctx.thresholdMax)
    fail("thresholdPct", `便宜門檻須為 ${ctx.thresholdMin}%–${ctx.thresholdMax}% 的整數`);

  const maxPrice = o.maxPriceTwd ?? null;
  if (maxPrice !== null && !(isInt(maxPrice) && maxPrice > 0)) fail("maxPriceTwd", "價格上限須為正整數，或留空表示不限");

  if (errors.length) return { ok: false, errors };
  return {
    ok: true,
    value: {
      countries: countries!,
      cityIds: cityIds!,
      origins: origins!,
      anyTime,
      dateRanges: anyTime ? [] : ranges!.map((r) => ({ start: r.start as string, end: r.end as string })),
      minDays: minDays as number,
      maxDays: maxDays as number,
      stops: o.stops as Stops,
      thresholdPct: t as number,
      maxPriceTwd: maxPrice as number | null,
    },
  };
}

/** 管理頁載入已存條件時，移除已下架的城市與已無啟用城市的國家（否則表單無法移除也無法通過驗證）；removed＝移除數 */
export function withoutUnavailableDestinations(
  c: Pick<SubscriptionConditions, "countries" | "cityIds">,
  destinations: ValidationContext["destinations"],
): { countries: string[]; cityIds: number[]; removed: number } {
  const countries = c.countries.filter((cc) => destinations.some((d) => d.countryCode === cc));
  const cityIds = c.cityIds.filter((id) => destinations.some((d) => d.id === id));
  return { countries, cityIds, removed: c.countries.length + c.cityIds.length - countries.length - cityIds.length };
}

/** 驗證訂閱表單：邀請碼（只檢查非空白，正確與否由 Worker 判定）、email、訂閱條件。 */
export function validateSubscription(input: unknown, ctx: ValidationContext): ValidationResult<SubscriptionInput> {
  const o = (typeof input === "object" && input !== null ? input : {}) as Record<string, unknown>;
  const errors: FieldError[] = [];
  const inviteCode = typeof o.inviteCode === "string" ? o.inviteCode.trim() : "";
  if (!inviteCode) errors.push({ field: "inviteCode", message: "請輸入邀請碼" });
  const email = typeof o.email === "string" ? o.email.trim().toLowerCase() : "";
  if (!email) errors.push({ field: "email", message: "請輸入 email" });
  else if (email.length > 254 || !EMAIL_RE.test(email)) errors.push({ field: "email", message: "email 格式不正確" });

  const conditions = validateConditions(input, ctx);
  if (!conditions.ok) errors.push(...conditions.errors);
  if (errors.length || !conditions.ok) return { ok: false, errors };
  return { ok: true, value: { ...conditions.value, inviteCode, email } };
}
