// 信件組裝與 SMTP 對話（以假的連線取代 cloudflare:sockets，不連 Gmail）
import { describe, expect, it } from "vitest";
import { buildMessage, gmailSmtpSender } from "../../backend/src/integrations/gmail_smtp_sender";

const env = { GMAIL_USER: "sender@example.com", GMAIL_APP_PASSWORD: "app-password-secret" };
const mail = { to: "friend@example.com", subject: "主旨", text: "內容 token=SECRET_TOKEN" };

/** 依指令回覆的假 SMTP 伺服器；respond 回傳 null 表示伺服器直接斷線 */
function fakeConnect(respond: (cmd: string) => string | null) {
  const enc = new TextEncoder();
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const readable = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c;
      c.enqueue(enc.encode("220 fake ready\r\n"));
    },
  });
  const writable = new WritableStream<Uint8Array>({
    write(chunk) {
      const reply = respond(new TextDecoder().decode(chunk));
      if (reply === null) ctrl.close();
      else ctrl.enqueue(enc.encode(`${reply}\r\n`));
    },
  });
  return (() => ({ readable, writable, close: async () => {} })) as any;
}

const happy = (cmd: string): string | null => {
  if (cmd.startsWith("EHLO")) return "250-fake\r\n250 AUTH PLAIN";
  if (cmd.startsWith("AUTH")) return "235 ok";
  if (cmd.startsWith("MAIL FROM") || cmd.startsWith("RCPT TO")) return "250 ok";
  if (cmd.startsWith("DATA")) return "354 go";
  if (cmd.endsWith("\r\n.\r\n")) return "250 queued";
  if (cmd.startsWith("QUIT")) return "221 bye";
  return "500 unexpected";
};

describe("gmailSmtpSender", () => {
  it("完整對話成功", async () => {
    await expect(gmailSmtpSender(env, fakeConnect(happy))(mail)).resolves.toBeUndefined();
  });

  it("DATA 已回 250（信已被接受）後 QUIT 斷線，仍視為寄出成功", async () => {
    const connect = fakeConnect((cmd) => (cmd.startsWith("QUIT") ? null : happy(cmd)));
    await expect(gmailSmtpSender(env, connect)(mail)).resolves.toBeUndefined();
  });

  it("DATA 回 250 之前斷線，視為寄信失敗", async () => {
    const connect = fakeConnect((cmd) => (cmd.endsWith("\r\n.\r\n") ? null : happy(cmd)));
    await expect(gmailSmtpSender(env, connect)(mail)).rejects.toThrow();
  });

  it("失敗訊息只含 SMTP 階段與狀態碼，不含 email、密碼、信件內容（伺服器回覆會回顯地址）", async () => {
    const connect = fakeConnect((cmd) => (cmd.startsWith("RCPT TO") ? "550 5.1.1 <friend@example.com>: Recipient address rejected" : happy(cmd)));
    const err = await gmailSmtpSender(env, connect)(mail).then(
      () => null,
      (e: Error) => e,
    );
    expect(err).toBeInstanceOf(Error);
    expect(err!.message).toContain("RCPT TO");
    expect(err!.message).toContain("550");
    for (const secret of ["friend@example.com", "sender@example.com", "app-password-secret", "SECRET_TOKEN"]) expect(err!.message).not.toContain(secret);
  });
});

describe("buildMessage", () => {
  it("長內文以 76 字元折行，解碼後與原文相同，並帶自訂標頭", () => {
    const text = "便宜機票通知\n".repeat(200);
    const msg = buildMessage("sender@example.com", { to: "a@example.com", subject: "主旨", text, headers: { "List-Unsubscribe": "<https://x/manage?token=t&action=unsubscribe>" } }, new Date("2026-12-04T00:00:00Z"));
    const [head, body] = msg.split("\r\n\r\n");
    expect(head).toContain("To: a@example.com");
    expect(head).toContain("List-Unsubscribe: <https://x/manage?token=t&action=unsubscribe>");
    expect(head).toMatch(/^Subject: =\?UTF-8\?B\?[A-Za-z0-9+/=]+\?=$/m);
    const lines = body.split("\r\n");
    expect(lines.at(-1)).toBe(".");
    expect(lines.slice(0, -1).every((l) => l.length <= 76 && l.length > 0)).toBe(true);
    const bytes = Uint8Array.from(atob(lines.slice(0, -1).join("")), (c) => c.charCodeAt(0));
    expect(new TextDecoder().decode(bytes)).toBe(text.replace(/\n/g, "\r\n"));
  });
});
