// Ticket 09 Review B-2：走勢圖 X 座標依日期距離，不依資料列位置
import { describe, expect, it } from "vitest";
import { trendXs } from "../../frontend/src/components/trend_scale";

describe("trendXs", () => {
  it("不連續的掃描日依天數等比例排列", () => {
    // 12-01→12-02 差 1 天、12-02→12-31 差 29 天；總跨度 30 天對應寬度 300
    expect(trendXs(["2026-12-01", "2026-12-02", "2026-12-31"], 0, 300)).toEqual([0, 10, 300]);
  });

  it("跨月、跨年也以實際天數計算，並加上左邊界", () => {
    expect(trendXs(["2026-12-31", "2027-01-01", "2027-01-02"], 64, 524)).toEqual([64, 326, 588]);
  });

  it("只有一天時置中", () => {
    expect(trendXs(["2026-12-01"], 64, 524)).toEqual([326]);
  });
});
