// 信件組裝（不連 SMTP）：標頭、UTF-8 主旨、base64 內文折行且可還原
import { describe, expect, it } from "vitest";
import { buildMessage } from "../../backend/src/integrations/gmail_smtp_sender";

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
