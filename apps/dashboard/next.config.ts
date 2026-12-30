import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

const common: NextConfig = { trailingSlash: true };

export default function config(phase: string): NextConfig {
  if (phase !== PHASE_DEVELOPMENT_SERVER) return { ...common, output: "export" };
  // The exported pages are served by the Python app itself, so only development needs this.
  const app = process.env.LEDGERLIFT_DEV_URL ?? "http://127.0.0.1:8437";
  return {
    ...common,
    skipTrailingSlashRedirect: true,
    rewrites: async () => [{ source: "/api/:path*", destination: `${app}/api/:path*` }],
  };
}
