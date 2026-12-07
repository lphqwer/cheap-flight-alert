// 前端提示與 Worker 判定共用的訂閱條件驗證（shared/subscription_validation.ts）
import { describe, expect, it } from "vitest";
import { taiwanDate, validateSubscription, withoutUnavailableDestinations, type ValidationContext } from "../../shared/subscription_validation";

const ctx: ValidationContext = {
  today: "2026-12-04",
  thresholdMin: 10,
  thresholdMax: 60,
  destinations: [
    { id: 1, countryCode: "JP" },
    { id: 2, countryCode: "JP" },
    { id: 7, countryCode: "KR" },
  ],
  originIds: ["taipei", "taichung", "kaohsiung"],
};

const valid = {
  inviteCode: "test-invite",
  email: "friend@example.com",
  countries: ["JP"],
  cityIds: [7],
  origins: ["taipei"],
  anyTime: false,
  dateRanges: [{ start: "2026-12-04", end: "2027-12-04" }],
  minDays: 4,
  maxDays: 6,
  stops: "nonstop",
  thresholdPct: 20,
  maxPriceTwd: null,
};

const fieldsOf = (input: unknown) => {
  const r = validateSubscription(input, ctx);
  return r.ok ? [] : r.errors.map((e) => e.field);
};

describe("validateSubscription", () => {
  it("有效條件通過，並回傳整理過的值", () => {
    const r = validateSubscription({ ...valid, email: " Friend@Example.com " }, ctx);
    expect(r.ok).toBe(true);
    if (r.ok) expect(r.value.email).toBe("friend@example.com");
  });

  it("隨時都行時不需要日期區間", () => {
    expect(fieldsOf({ ...valid, anyTime: true, dateRanges: [] })).toEqual([]);
  });

  it("日期區間段數不設上限（Spec 只要求一段或多段）", () => {
    const ranges = Array.from({ length: 21 }, (_, i) => ({ start: `2027-01-${String(i + 1).padStart(2, "0")}`, end: `2027-01-${String(i + 1).padStart(2, "0")}` }));
    expect(fieldsOf({ ...valid, dateRanges: ranges })).toEqual([]);
  });

  it("價格上限可為正整數", () => {
    expect(fieldsOf({ ...valid, maxPriceTwd: 12000 })).toEqual([]);
  });

  it.each([
    ["邀請碼空白", { inviteCode: "   " }, "inviteCode"],
    ["email 空白", { email: "" }, "email"],
    ["email 格式錯誤", { email: "a@b" }, "email"],
    ["email 含 SMTP 特殊字元", { email: "a<b>@example.com" }, "email"],
    ["沒有目的地", { countries: [], cityIds: [] }, "destinations"],
    ["不存在的國家", { countries: ["XX"], cityIds: [] }, "destinations"],
    ["不存在的城市", { countries: [], cityIds: [999] }, "destinations"],
    ["沒有出發地", { origins: [] }, "origins"],
    ["不存在的出發地", { origins: ["tokyo"] }, "origins"],
    ["沒有日期也沒選隨時都行", { dateRanges: [] }, "dateRanges"],
    ["區間早於今天", { dateRanges: [{ start: "2026-12-03", end: "2026-12-10" }] }, "dateRanges"],
    ["區間超過 12 個月後", { dateRanges: [{ start: "2026-12-10", end: "2027-12-05" }] }, "dateRanges"],
    ["區間起訖顛倒", { dateRanges: [{ start: "2026-12-20", end: "2026-12-10" }] }, "dateRanges"],
    ["日期格式錯誤", { dateRanges: [{ start: "2026-13-01", end: "2027-01-01" }] }, "dateRanges"],
    ["天數最小值 0", { minDays: 0 }, "days"],
    ["天數最小值大於最大值", { minDays: 7, maxDays: 6 }, "days"],
    ["天數最大值 31", { maxDays: 31 }, "days"],
    ["天數非整數", { minDays: 4.5 }, "days"],
    ["轉機類別不明", { stops: "two_stops" }, "stops"],
    ["門檻低於範圍", { thresholdPct: 9 }, "thresholdPct"],
    ["門檻高於範圍", { thresholdPct: 61 }, "thresholdPct"],
    ["價格上限為 0", { maxPriceTwd: 0 }, "maxPriceTwd"],
    ["價格上限非整數", { maxPriceTwd: 99.5 }, "maxPriceTwd"],
  ])("%s → 拒絕", (_name, patch, field) => {
    expect(fieldsOf({ ...valid, ...patch })).toEqual([field]);
  });

  it("非物件輸入不會丟例外", () => {
    expect(validateSubscription(null, ctx).ok).toBe(false);
    expect(validateSubscription({ countries: "JP" }, ctx).ok).toBe(false);
  });

  it("每條錯誤都有繁體中文訊息", () => {
    const r = validateSubscription({}, ctx);
    expect(r.ok).toBe(false);
    if (!r.ok) for (const e of r.errors) expect(e.message).toMatch(/[一-鿿]/);
  });
});

describe("withoutUnavailableDestinations（管理頁載入已存條件，Review B-2）", () => {
  it("已下架的城市與已無啟用城市的國家被移除，回傳移除數；移除後驗證可通過", () => {
    const stored = { ...valid, countries: ["JP", "TH"], cityIds: [7, 99] }; // TH、99 已下架
    expect(fieldsOf(stored)).toEqual(["destinations"]);
    const r = withoutUnavailableDestinations(stored, ctx.destinations);
    expect(r).toEqual({ countries: ["JP"], cityIds: [7], removed: 2 });
    expect(fieldsOf({ ...stored, countries: r.countries, cityIds: r.cityIds })).toEqual([]);
  });
});

describe("taiwanDate（前端以伺服器時間換算送出當下的台灣日期，Review A-2）", () => {
  it("UTC 16:00 起為台灣隔天", () => {
    expect(taiwanDate(new Date("2026-12-04T15:59:59Z"))).toBe("2026-12-04");
    expect(taiwanDate(new Date("2026-12-04T16:00:00Z"))).toBe("2026-12-05");
  });

  it("跨午夜後，前一天開頁時會被擋的日期在送出當下的日期判定為有效", () => {
    const later = { ...valid, dateRanges: [{ start: "2027-12-04", end: "2027-12-05" }] };
    expect(validateSubscription(later, { ...ctx, today: "2026-12-04" }).ok).toBe(false);
    expect(validateSubscription(later, { ...ctx, today: taiwanDate(new Date("2026-12-04T16:00:00Z")) }).ok).toBe(true);
  });
});
