// 後台目的地：Worker 儲存驗證與前端「加入清單」共用（shared/destination_validation.ts，Review A-3）
import { describe, expect, it } from "vitest";
import { newDestinationError } from "../../shared/destination_validation";

const tokyo = { id: 1, countryCode: "JP", countryName: "日本", countrySort: 1, cityCode: "TYO", cityName: "東京", airportCodes: "NRT,HND", enabled: true, sortOrder: 1 };
const city = (patch: object) => ({ countryCode: "JP", countryName: "日本", countrySort: 1, cityCode: "SDJ", cityName: "仙台", airportCodes: "SDJ", enabled: true, sortOrder: 2, ...patch });

describe("newDestinationError：加入草稿前檢查", () => {
  it("格式正確且代碼未重複 → null", () => {
    expect(newDestinationError([tokyo], city({}))).toBeNull();
  });

  it("城市代碼與清單中既有（含未儲存）列重複 → 拒絕", () => {
    expect(newDestinationError([tokyo], city({ cityCode: "TYO" }))).toBe("城市代碼 TYO 已在清單中");
  });

  it.each([
    [{ countryCode: "J" }, "國家代碼需為 2 個大寫英文字母"],
    [{ cityCode: "SD" }, "城市代碼需為 3 個大寫英文字母"],
    [{ cityName: " " }, "SDJ：國家與城市名稱不可空白"],
    [{ airportCodes: "SDJ,," }, "SDJ：機場代碼需為 3 個大寫英文字母，多個以逗號分隔"],
  ])("格式錯誤 %o → %s", (patch, message) => {
    expect(newDestinationError([tokyo], city(patch))).toBe(message);
  });
});
