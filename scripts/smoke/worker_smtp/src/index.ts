import { connect } from "cloudflare:sockets";

interface Env {
  GMAIL_USER: string;
  GMAIL_APP_PASSWORD: string;
  ADMIN_EMAIL: string;
}

const encoder = new TextEncoder();
const b64 = (s: string) => btoa(String.fromCharCode(...encoder.encode(s)));

async function sendTestMail(env: Env, log: string[]): Promise<void> {
  const socket = connect({ hostname: "smtp.gmail.com", port: 465 }, { secureTransport: "on" });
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
      if (done) throw new Error(`SMTP 連線被關閉：${buffer}`);
      buffer += value;
    }
  }

  async function step(line: string | null, expect: string, shown = line ?? "(連線)") {
    if (line !== null) await writer.write(encoder.encode(`${line}\r\n`));
    const reply = await readReply();
    log.push(`> ${shown}`, `< ${reply}`);
    if (!reply.startsWith(expect)) throw new Error(`預期 ${expect}，收到：${reply}`);
  }

  try {
    await step(null, "220");
    await step("EHLO cheap-flight-alert", "250");
    await step(`AUTH PLAIN ${b64(`\0${env.GMAIL_USER}\0${env.GMAIL_APP_PASSWORD}`)}`, "235", "AUTH PLAIN ***");
    await step(`MAIL FROM:<${env.GMAIL_USER}>`, "250");
    await step(`RCPT TO:<${env.ADMIN_EMAIL}>`, "250");
    await step("DATA", "354");
    const message = [
      `From: ${env.GMAIL_USER}`,
      `To: ${env.ADMIN_EMAIL}`,
      `Subject: =?UTF-8?B?${b64("[cheap-flight-alert] 冒煙測試（Worker TCP socket）")}?=`,
      `Date: ${new Date().toUTCString()}`,
      "MIME-Version: 1.0",
      "Content-Type: text/plain; charset=UTF-8",
      "Content-Transfer-Encoding: base64",
      "",
      b64(`這是 Cloudflare Worker 以 cloudflare:sockets 寄出的測試信。\n時間（UTC）：${new Date().toISOString()}`),
      ".",
    ].join("\r\n");
    await step(message, "250", "(信件內容)");
    await step("QUIT", "221");
  } finally {
    await socket.close();
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (request.method !== "POST") return new Response("用 POST 觸發冒煙測試\n", { status: 405 });
    const missing = (["GMAIL_USER", "GMAIL_APP_PASSWORD", "ADMIN_EMAIL"] as const).filter((k) => !env[k]);
    if (missing.length) return new Response(`結論：不成立：缺少 ${missing.join(", ")}\n`, { status: 500 });
    const log: string[] = [];
    try {
      await sendTestMail(env, log);
      return new Response(`${log.join("\n")}\n結論：成立：Worker 以 TCP socket 經 Gmail SMTP 寄出測試信，請到 ADMIN_EMAIL 確認\n`);
    } catch (e) {
      return new Response(`${log.join("\n")}\n結論：不成立：${e instanceof Error ? e.message : String(e)}\n`, { status: 500 });
    }
  },
};
