-- Ticket 08（核准後變更 2026-12-04）：後台顯示目前邀請碼並可複製，因此另存明文。
-- invite_code 只經後台 session 讀取；訂閱驗證仍用 invite_code_hash。兩者由後台換碼或 scripts/set_invite_code.py 同時寫入。
-- NULL＝尚未以新方式設定（舊資料只有雜湊），後台顯示「未設定」，換一次碼即補上。
ALTER TABLE settings ADD COLUMN invite_code TEXT;
