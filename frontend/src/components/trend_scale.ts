// 走勢圖的 X 座標：依掃描日期距首日的天數等比例排列（缺掃描日時保留空隙）。純函式，tests/backend/trend_scale.test.ts 測試。

const DAY_MS = 86_400_000;

/** dates 為由舊到新的 YYYY-MM-DD；回傳各點在 [left, left + width] 內的 X；只有一天時置中 */
export function trendXs(dates: string[], left: number, width: number): number[] {
  const days = dates.map((d) => Date.parse(`${d}T00:00:00Z`) / DAY_MS);
  const span = days.at(-1)! - days[0];
  return days.map((d) => (span === 0 ? left + width / 2 : left + ((d - days[0]) * width) / span));
}
