import { defineConfig } from "@playwright/test";
import path from "node:path";

const baseURL = "http://127.0.0.1:8013";

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  use: {
    baseURL,
    channel: process.env.CONCILIA_E2E_BROWSER,
    trace: "retain-on-failure",
  },
  webServer: {
    command: "python tests/e2e_server.py",
    cwd: path.resolve(__dirname, "../backend"),
    url: `${baseURL}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      CONCILIA_E2E_EMAIL: "teste@example.test",
      CONCILIA_E2E_PASSWORD: "senha-exclusiva-do-banco-sintetico",
    },
  },
});
