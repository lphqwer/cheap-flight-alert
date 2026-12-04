# 07 — Kiwi 第二意見與備援掃描

- Spec：`../spec.md`
- Blocked by：05 — Google Flights 掃描、即時確認與試跑

## 交付成果

已確認的行程會附上 Kiwi 的價格與訂票連結，自行轉機的票加上警告。Google 掃描失敗或被擋時，該輪改由 Kiwi 掃描，系統不會停擺。

## 驗收條件

- 已確認行程在 Kiwi 有結果時，`confirmed_offers` 與信件（試跑輸出）含 Kiwi 價格與連結。
- Kiwi 的結果是自行轉機時，信中有警告。
- Kiwi 查詢失敗時，該行程照常以 Google 的結果寄出。
- 模擬 Google 失敗時，該輪改用 Kiwi 掃描並產生候選；`runs` 記錄實際使用的資料來源。
- `kiwi_mcp_client` 以 fixtures 測試。

## 必要寫入範圍

- 查價主流程入口（`run_price_check`）與彙整信組裝：與 06 共用。
