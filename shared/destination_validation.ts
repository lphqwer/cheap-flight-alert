// 後台目的地清單的單列驗證：Worker 儲存時判定、前端「加入清單」前提示，用同一份

const isInt = (v: unknown): v is number => Number.isSafeInteger(v);
const text = (v: unknown) => typeof v === "string" && v.trim() !== "" && v.length <= 50;

/** 單一城市列的格式錯誤訊息；正確回傳 null */
export function destinationError(d: Record<string, unknown>): string | null {
  if (d.id !== undefined && !isInt(d.id)) return "id 格式錯誤";
  if (typeof d.countryCode !== "string" || !/^[A-Z]{2}$/.test(d.countryCode)) return "國家代碼需為 2 個大寫英文字母";
  if (typeof d.cityCode !== "string" || !/^[A-Z]{3}$/.test(d.cityCode)) return "城市代碼需為 3 個大寫英文字母";
  if (!text(d.countryName) || !text(d.cityName)) return `${d.cityCode}：國家與城市名稱不可空白`;
  if (typeof d.airportCodes !== "string" || !/^[A-Z]{3}(,[A-Z]{3})*$/.test(d.airportCodes))
    return `${d.cityCode}：機場代碼需為 3 個大寫英文字母，多個以逗號分隔`;
  if (typeof d.enabled !== "boolean" || !isInt(d.countrySort) || !isInt(d.sortOrder)) return `${d.cityCode}：啟用或排序格式錯誤`;
  return null;
}

/** 新城市加入草稿前：格式錯誤或城市代碼已在清單中（含未儲存的列）就拒絕 */
export function newDestinationError(list: { cityCode: string }[], d: Record<string, unknown>): string | null {
  return destinationError(d) ?? (list.some((x) => x.cityCode === d.cityCode) ? `城市代碼 ${d.cityCode} 已在清單中` : null);
}
