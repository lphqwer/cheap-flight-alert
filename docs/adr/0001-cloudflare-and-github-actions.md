# 0001 網站放 Cloudflare，查價放 GitHub Actions

- 狀態：已核准（2026-12-04）

## 背景

需求要求每月 0 元、管理者電腦關機也要運作、訂閱者 ≤ 50 人。系統包含網站、資料庫、每天兩次的查價與寄信。

## 決策

- 網站（React 前端＋API）與資料庫使用 Cloudflare Worker 與 D1。
- 查價、比對、寄彙整信使用 GitHub Actions（私人儲存庫）執行 Python 程式。

## 理由

- 兩者皆有足夠的免費方案，且不需自行維護主機。
- 查價使用 fli 最主要、最穩定的 Python 版本。
- 已比較的其他方案：
  - 全部放 Cloudflare（fli 的 JavaScript 版本）：免費方案每次執行的運算時間太短，查價可能跑不完。
  - 單一免費雲端主機（如 Oracle 永久免費）：需信用卡驗證、需自行維護，且低負載主機可能被判定閒置而回收。

## 主要後果

- 兩個平台、兩種語言（TypeScript、Python）。
- 查價程式透過 Cloudflare D1 HTTP API 存取資料庫，需要一組只給 D1 權限的 API token。
- 受免費額度限制：GitHub Actions 私人儲存庫每月 2,000 分鐘；D1 每日寫入筆數有限。
- 雲端主機的 IP 可能被 Google 封鎖，需備援（見 0002）。
