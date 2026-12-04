// Browser error reporting (B10, D67). next.config.mjs exposes SENTRY_DSN to the
// browser as NEXT_PUBLIC_SENTRY_DSN; a DSN only allows sending events, so it is public.
import * as Sentry from "@sentry/nextjs";

const dsn = process.env.NEXT_PUBLIC_SENTRY_DSN;
if (dsn) {
  Sentry.init({
    dsn,
    environment: process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT || process.env.NODE_ENV,
    tracesSampleRate: Number(process.env.NEXT_PUBLIC_SENTRY_TRACES_SAMPLE_RATE || 0),
    initialScope: { tags: { service: "web" } },
  });
}

export const onRouterTransitionStart = Sentry.captureRouterTransitionStart;
