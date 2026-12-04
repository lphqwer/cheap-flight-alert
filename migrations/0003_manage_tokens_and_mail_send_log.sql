-- Ticket 03：管理連結 token 與寄信頻率限制。演算法與跨 Ticket 約定見 AGENTS.md「Token 雜湊」「寄信頻率限制」。

-- 管理連結 token：一位訂閱者可有多個（每封管理連結信、彙整信各產生一個），永久有效，舊信連結不失效。
-- token_hash＝小寫 hex(SHA-256(token 的 UTF-8))，不需 TOKEN_PEPPER，查價程式也能自行產生。
-- subscribers.manage_token_hash（0001）不使用，一律為 NULL。
CREATE TABLE manage_tokens (
  token_hash TEXT PRIMARY KEY,
  subscriber_id INTEGER NOT NULL REFERENCES subscribers (id) ON DELETE CASCADE,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_manage_tokens_subscriber ON manage_tokens (subscriber_id);

-- 同一 email 的確認信、管理連結信、後台登入信合計 5 分鐘內最多 1 封；寄出前先寫一列佔位，寄信失敗時刪除。
CREATE TABLE mail_send_log (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL COLLATE NOCASE,
  kind TEXT NOT NULL CHECK (kind IN ('confirm_subscription', 'manage_link', 'admin_login')),
  sent_at TEXT NOT NULL
);
CREATE INDEX idx_mail_send_log_email ON mail_send_log (email, sent_at);
