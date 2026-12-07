// 以 cloudflare:sockets 直接連 Gmail SMTP（465，TLS）寄信；沿用 scripts/smoke/worker_smtp 已驗證的流程。
// 寄送方式只在這一層：若改用代寄備援，只需換掉 gmailSmtpSender。
import { connect } from "cloudflare:sockets";

export interface OutgoingMail {
  to: string; // 已通過 email 格式驗證（不含空白、<>、CRLF）
  subject: string;
  text: string;
  headers?: Record<string, string>;
}

export type MailSender = (mail: OutgoingMail) => Promise<void>;

const encoder = new TextEncoder();
const b64 = (s: string) => btoa(String.fromCharCode(...encoder.encode(s)));

export function buildMessage(from: string, mail: OutgoingMail, now: Date): string {
  const extra = Object.entries(mail.headers ?? {}).map(([k, v]) => `${k}: ${v}`);
  return [
    `From: =?UTF-8?B?${b64("便宜機票通知")}?= <${from}>`,
    `To: ${mail.to}`,
    `Subject: =?UTF-8?B?${b64(mail.subject)}?=`,
    `Date: ${now.toUTCString()}`,
    "MIME-Version: 1.0",
    "Content-Type: text/plain; charset=UTF-8",
    "Content-Transfer-Encoding: base64",
    ...extra,
    "",
    // base64 每行 76 字元（RFC 2045），也避免超過 SMTP 單行 998 字元上限
    b64(mail.text.replace(/\r?\n/g, "\r\n")).replace(/.{76}/g, "$&\r\n").replace(/\r\n$/, ""),
    ".",
  ].join("\r\n");
}

// connectFn 只供測試注入假的 SMTP 連線
export function gmailSmtpSender(env: { GMAIL_USER: string; GMAIL_APP_PASSWORD: string }, connectFn: typeof connect = connect): MailSender {
  return async (mail) => {
    if (!env.GMAIL_USER || !env.GMAIL_APP_PASSWORD) throw new Error("GMAIL_USER 或 GMAIL_APP_PASSWORD 未設定");
    const socket = connectFn({ hostname: "smtp.gmail.com", port: 465 }, { secureTransport: "on", allowHalfOpen: false });
    const writer = socket.writable.getWriter();
    const reader = socket.readable.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";

    // SMTP 回應以「三位數字＋空白」的那一行結束（多行回應前面是「三位數字＋-」）
    async function readReply(): Promise<string> {
      for (;;) {
        const lines = buffer.split("\r\n");
        const end = lines.slice(0, -1).findIndex((line) => /^\d{3} /.test(line));
        if (end >= 0) {
          buffer = lines.slice(end + 1).join("\r\n");
          return lines.slice(0, end + 1).join("\n");
        }
        const { value, done } = await reader.read();
        if (done) throw new Error("SMTP 連線被關閉");
        buffer += value;
      }
    }

    // 錯誤只帶固定階段名與狀態碼：伺服器回覆可能回顯 email，指令可能含帳密或信件內容（token）
    async function step(line: string | null, expect: string, stage: string) {
      if (line !== null) await writer.write(encoder.encode(`${line}\r\n`));
      const reply = await readReply();
      if (!reply.startsWith(expect)) throw new Error(`SMTP ${stage} 預期 ${expect}，收到 ${reply.slice(0, 3)}`);
    }

    try {
      await step(null, "220", "連線");
      await step("EHLO cheap-flight-alert", "250", "EHLO");
      await step(`AUTH PLAIN ${b64(`\0${env.GMAIL_USER}\0${env.GMAIL_APP_PASSWORD}`)}`, "235", "AUTH");
      await step(`MAIL FROM:<${env.GMAIL_USER}>`, "250", "MAIL FROM");
      await step(`RCPT TO:<${mail.to}>`, "250", "RCPT TO");
      await step("DATA", "354", "DATA");
      await step(buildMessage(env.GMAIL_USER, mail, new Date()), "250", "信件內容");
    } catch (e) {
      await socket.close().catch(() => {});
      throw e; // 其餘為 socket／TLS 錯誤，訊息來自 runtime，不含信件或帳密
    }
    // 信件內容已獲 250＝伺服器已接受並負責投遞；QUIT 與關閉只是清理，失敗不算寄信失敗
    await step("QUIT", "221", "QUIT").catch(() => {});
    await socket.close().catch(() => {});
  };
}

/** 本機開發用（wrangler dev --var MAIL_LOG_ONLY:1）：不寄信，只把信件印到 console */
export const consoleMailSender: MailSender = async (mail) => {
  console.log(`[MAIL_LOG_ONLY] To: ${mail.to}\nSubject: ${mail.subject}\n${mail.text}`);
};
