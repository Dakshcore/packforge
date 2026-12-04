// Lets Node load the TypeScript workspace packages (packages/*) without
// `pnpm install`: every import of "@packforge/<name>" goes to
// packages/<name>/src/index.ts. Node 22.18+ runs the .ts files directly.
//
// Use it as the FIRST import of a script, then load packages with a dynamic
// import (static imports are resolved before this hook is installed):
//
//   import "./packforge_modules.mjs";
//   const collab = await import("@packforge/collab");

import { registerHooks } from "node:module";

const packagesDir = new URL("../../packages/", import.meta.url);

registerHooks({
  resolve(specifier, context, nextResolve) {
    const match = /^@packforge\/([a-z0-9-]+)$/.exec(specifier);
    if (match) {
      return { url: new URL(`${match[1]}/src/index.ts`, packagesDir).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});
