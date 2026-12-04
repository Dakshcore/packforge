import { withSentryConfig } from "@sentry/nextjs/config"; // Sentry 11 moved build config out of the main entry.

/** @type {import('next').NextConfig} */
const nextConfig = {
  // NEXT_DIST_DIR lets a production build run beside a dev server that owns .next.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  webpack: (config) => {
    // Konva's Node entry requires the optional native "canvas" package. The 2D
    // editor only renders in the browser, so keep it out of the bundle.
    config.externals = [...(config.externals ?? []), { canvas: "canvas" }];
    return config;
  },
  // The browser talks to the API through /api so no CORS setup is needed.
  async rewrites() {
    const api = process.env.API_URL ?? "http://localhost:4000";
    return [{ source: "/api/:path*", destination: api + "/:path*" }];
  },
  // One SENTRY_DSN serves server and browser (src/instrumentation*.ts).
  env: {
    NEXT_PUBLIC_SENTRY_DSN: process.env.NEXT_PUBLIC_SENTRY_DSN || process.env.SENTRY_DSN || "",
    NEXT_PUBLIC_SENTRY_ENVIRONMENT: process.env.SENTRY_ENVIRONMENT || "",
    NEXT_PUBLIC_SENTRY_TRACES_SAMPLE_RATE: process.env.SENTRY_TRACES_SAMPLE_RATE || "0",
  },
};

// Source maps are uploaded only when SENTRY_AUTH_TOKEN, SENTRY_ORG and SENTRY_PROJECT are set.
const upload = Boolean(process.env.SENTRY_AUTH_TOKEN && process.env.SENTRY_ORG && process.env.SENTRY_PROJECT);
export default withSentryConfig(nextConfig, {
  ...(upload ? { org: process.env.SENTRY_ORG, project: process.env.SENTRY_PROJECT, authToken: process.env.SENTRY_AUTH_TOKEN } : {}),
  sourcemaps: { disable: !upload },
  silent: !process.env.CI,
  telemetry: false,
});
