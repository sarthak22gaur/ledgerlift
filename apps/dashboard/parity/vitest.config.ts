import path from "node:path";
import { defineConfig } from "vitest/config";

// Separate from the normal config so that `npm test` never runs the recorder.
export default defineConfig({
  test: { environment: "node", include: ["parity/record.ts"] },
  resolve: { alias: { "@": path.resolve(__dirname, "../src") } },
});
