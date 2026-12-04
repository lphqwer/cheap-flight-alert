# 01 — 專案骨架、資料庫與可行性實測

- Spec：`../spec.md`
- Blocked by：無

## 交付成果

- Code Root 依架構目錄建立，並推到管理者的 GitHub 私人儲存庫。
- Cloudflare Worker 部署在免費 `workers.dev` 子網址，開啟後顯示佔位首頁；正式 D1 資料庫已建立。
- `migrations/` 建立 Spec「資料與所有權」所列全部資料表，並寫入出發地、初始城市清單，以及 `settings` 初始值（預設門檻 20%、允許範圍 10%–60%、名額上限 50）。
- 管理者能設定一組初始邀請碼；資料庫只存雜湊，邀請碼明文不出現在 Git。
- GitHub Actions 能執行 Python 程式並透過 D1 HTTP API 讀寫資料庫。
- Spec「實測後定案項目」每一項都有 `scripts/smoke/` 下可重跑的冒煙測試；結果寫回 `docs/planning/architecture.md`「未決事項」表，標明成立，或不成立時採用的已核准備援。
- `config/.env.example` 列出所有環境變數與機密名稱（不含值）。

## 驗收條件

- 開啟 Worker 免費網址可看到頁面。
- 查詢正式 D1，可看到全部資料表、3 個出發地、14 個國家／地區的初始城市，以及 `settings` 初始值。
- Git 歷史與工作目錄中找不到邀請碼明文、密碼或金鑰。
- 在 GitHub Actions 手動觸發冒煙測試，可看到：
  - fli 的查詢結果，或被封鎖的明確錯誤。
  - Google Flights 連結能否開啟。
  - Kiwi `search-flight` 的回應。
  - D1 寫入後再讀出成功。
- GitHub Actions 端寄出一封測試信到管理者信箱；Worker 端也寄出一封，或記錄不成立並註明採用代寄備援。
- `architecture.md` 的實測結果表已更新，每一項都有結論。
- 使用的 Cloudflare 與 GitHub 服務皆為免費方案。

## 必要寫入範圍

- Python 專案設定檔（依賴清單、測試設定）：與 02 共用。
