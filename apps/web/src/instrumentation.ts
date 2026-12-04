// Server and edge error reporting (B10, D67). Off unless SENTRY_DSN is set.
import * as Sentry from "@sentry/nextjs";

export function register(): void {
  const dsn = process.env.SENTRY_DSN?.trim();
  if (!dsn) return;
  Sentry.init({
    dsn,
    environment: process.env.SENTRY_ENVIRONMENT || process.env.NODE_ENV,
    tracesSampleRate: Number(process.env.SENTRY_TRACES_SAMPLE_RATE || 0),
    initialScope: { tags: { service: "web", runtime: process.env.NEXT_RUNTIME ?? "nodejs" } },
  });
}

// Errors thrown while rendering server components, route handlers and middleware.
export const onRequestError = Sentry.captureRequestError;
