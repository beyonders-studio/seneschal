import { execFile } from "node:child_process";
import { readFileSync } from "node:fs";
import type { IncomingMessage } from "node:http";
import path from "node:path";

import tailwindcss from "@tailwindcss/vite";
import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import { loadEnv, type Plugin } from "vite";
import { defineConfig } from "vitest/config";

// The UI kit's files import each other as `@/ui/…` and its API types as
// `@/api/generated/initiativeAPI.schemas`, as they do in Initiative. Those
// resolve to the copy in packages/ui; every other `@/` is Hoard's own src.
// tsconfig.json says the same for TypeScript.
const kit = path.resolve(import.meta.dirname, "../../../packages/ui/src");
// What every Seneschal app's pages share: the session, however the app was
// opened, and the phone app's runtime (packages/app).
const shared = path.resolve(import.meta.dirname, "../../../packages/app/src");
const src = path.resolve(import.meta.dirname, "src");

// Hoard's image serves its API and these pages from one origin. In dev the
// pages are served here and the API and plug-in routes are proxied to the
// backend, so the pages still reach them on their own origin.
const backend = "http://localhost:8300";

// In dev without Initiative, Hoard can't offer Sign in with Initiative, so this
// answers the page's own sign-in instead: a list of the seeded people to sign
// in as (apps/hoard/backend/scripts/dev.py), then the chosen one's session
// cookie. A session that has ended goes there too, rather than to a renewal
// Hoard can't make. Only the dev server does this, never a build, only for a
// browser on this machine, and not when .env sets HOARD_SEALING_KEY: then
// Hoard offers the real sign-in itself. Choosing is a POST from this origin,
// as every change carrying Hoard's cookie is, so no other site signs the
// browser in.
const repository = path.resolve(import.meta.dirname, "../../..");
const loopback = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);
const SIGN_IN = "/api/v1/auth/sign-in/start";
const REFRESH = "/api/v1/auth/refresh";

interface Person {
  key: string;
  name: string;
}

const devScript = (args: string[]) =>
  new Promise<string>((resolve, reject) => {
    execFile(
      "uv",
      ["run", "--no-sync", "python", "apps/hoard/backend/scripts/dev.py", ...args],
      { cwd: repository },
      (error, stdout, stderr) =>
        error ? reject(new Error(stderr || error.message)) : resolve(stdout.trim())
    );
  });

const people = async (): Promise<Person[]> => JSON.parse(await devScript(["people"]));

// A path on this site to come back to, never another site's.
const backTo = (next: string | null) =>
  next?.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : "/stock";

const escapeHtml = (text: string) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

const picker = (everyone: Person[], back: string) => `<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>Hoard: sign in</title>
<style>
  body { font: 16px system-ui, sans-serif; max-width: 28rem; margin: 4rem auto; padding: 0 1rem; color-scheme: light dark; }
  button { display: block; width: 100%; text-align: left; font: inherit; padding: 0.75rem 1rem; margin: 0.5rem 0; border: 1px solid #8886; border-radius: 0.5rem; background: none; color: inherit; cursor: pointer; }
  button:hover { background: #8882; }
  p { opacity: 0.7; font-size: 0.875rem; }
</style>
<h1>Sign in to Hoard as</h1>
<form method="post" action="${SIGN_IN}?${escapeHtml(new URLSearchParams({ next: back }).toString())}">
${everyone.map(({ key, name }) => `<button name="as" value="${escapeHtml(key)}">${escapeHtml(name)}</button>`).join("\n")}
</form>
<p>The seeded organization on this machine, without Initiative.</p>
</html>`;

const formField = async (request: IncomingMessage, name: string) => {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  return new URLSearchParams(Buffer.concat(chunks).toString()).get(name);
};

const devSignIn = (): Plugin => ({
  name: "hoard-dev-sign-in",
  apply: "serve",
  configureServer(server) {
    if (loadEnv("development", repository, "HOARD_SEALING_KEY").HOARD_SEALING_KEY?.trim()) return;
    server.middlewares.use(async (request, response, next) => {
      const url = new URL(request.url ?? "/", "http://localhost");
      if (url.pathname === REFRESH) {
        response.statusCode = 401;
        response.setHeader("Content-Type", "application/problem+json");
        response.end(JSON.stringify({ title: "Unauthorized", status: 401, code: "SIGN_IN_ENDED" }));
        return;
      }
      if (url.pathname !== SIGN_IN) return next();
      const refuse = (status: number, why: string) => {
        response.statusCode = status;
        response.end(why);
      };
      if (!loopback.has(request.socket.remoteAddress ?? "")) {
        return refuse(403, "The dev sign-in answers only this machine.");
      }
      const back = backTo(url.searchParams.get("next"));
      try {
        const everyone = await people();
        if (request.method !== "POST") {
          response.setHeader("Content-Type", "text/html; charset=utf-8");
          response.end(picker(everyone, back));
          return;
        }
        const origin = request.headers.origin;
        if (!origin || new URL(origin).host !== request.headers.host) {
          return refuse(403, "Choose who to sign in as from the sign-in page.");
        }
        const chosen = await formField(request, "as");
        if (!everyone.some(({ key }) => key === chosen)) {
          return refuse(400, "Nobody seeded by that name.");
        }
        response.statusCode = 303;
        response.setHeader("Set-Cookie", await devScript(["cookie", chosen as string]));
        response.setHeader("Location", back);
        response.end();
      } catch (error) {
        refuse(500, error instanceof Error ? error.message : String(error));
      }
    });
  },
});

// The pages' version, which the phone app compares with the bundle its
// server serves: the image build sets it with a dev image's suffix, and
// otherwise it is apps/hoard/VERSION.
process.env.VITE_APP_VERSION ??= readFileSync(
  path.resolve(import.meta.dirname, "../VERSION"),
  "utf8"
).trim();

export default defineConfig({
  plugins: [tanstackRouter({ target: "react" }), react(), tailwindcss(), devSignIn()],
  resolve: {
    alias: [
      { find: /^@\/ui\//, replacement: `${kit}/ui/` },
      {
        find: /^@\/api\/generated\/initiativeAPI\.schemas$/,
        replacement: `${kit}/api/generated/initiativeAPI.schemas.ts`,
      },
      { find: /^@seneschal\/app\//, replacement: `${shared}/` },
      { find: /^@\//, replacement: `${src}/` },
    ],
  },
  server: {
    // Every interface, so a browser outside a virtual machine reaches it too.
    host: true,
    port: 5300,
    strictPort: true,
    proxy: { "/api": backend, "/v1": backend },
  },
  build: { sourcemap: false },
  test: {
    environment: "jsdom",
    // Testing Library unmounts after each test where `afterEach` is global.
    globals: true,
    css: false,
    restoreMocks: true,
    unstubGlobals: true,
    setupFiles: ["./src/test/setup.ts"],
    // Many tests open the whole app, which takes longer than the default
    // five seconds when CI runs every file at once.
    testTimeout: 15_000,
  },
});
