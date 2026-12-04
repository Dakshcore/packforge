import { defineConfig, devices } from "@playwright/test";

// Starts the web app on its own port (E2E_PORT, default 3100) so another app
// already on :3000 cannot answer the tests, unless E2E_BASE_URL points at a
// running deployment. Locally an already-running server on that port is reused.
const external = process.env.E2E_BASE_URL;
const port = Number(process.env.E2E_PORT ?? 3100);
const local = "http://127.0.0.1:" + port;
export default defineConfig({
  testDir: "./e2e",
  timeout: 60000,
  retries: process.env.CI ? 2 : 0,
  use: { baseURL: external ?? local, trace: "on-first-retry" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  ...(external ? {} : {
    webServer: {
      command: process.env.CI
        ? "pnpm build && pnpm start -H 127.0.0.1 -p " + port
        : "pnpm dev -H 127.0.0.1 -p " + port,
      url: local,
      reuseExistingServer: !process.env.CI,
      timeout: 300000,
    },
  }),
});
