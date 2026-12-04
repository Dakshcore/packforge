"use client";
// Last-resort error screen for errors in the root layout; reports them to Sentry.
import * as Sentry from "@sentry/nextjs";
import { useEffect } from "react";

export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => { Sentry.captureException(error); }, [error]);
  return (
    <html lang="en">
      <body style={{ margin: 0, fontFamily: "system-ui, sans-serif", padding: 32 }}>
        <h1 style={{ fontSize: 20 }}>Something went wrong</h1>
        <p>The error has been recorded{error.digest ? " (reference " + error.digest + ")" : ""}.</p>
        <button onClick={reset}>Try again</button>
      </body>
    </html>
  );
}
