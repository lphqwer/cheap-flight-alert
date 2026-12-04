export interface Env {
  ASSETS: Fetcher;
  DB: D1Database;
  GMAIL_USER: string;
  GMAIL_APP_PASSWORD: string;
  ADMIN_EMAIL: string;
  TOKEN_PEPPER: string;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const { pathname } = new URL(request.url);
    if (pathname === "/api" || pathname.startsWith("/api/")) {
      return Response.json({ error: "not_found" }, { status: 404 });
    }
    return env.ASSETS.fetch(request);
  },
} satisfies ExportedHandler<Env>;
