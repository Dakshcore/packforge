// Typechecks every workspace package and app with the root TypeScript.
// The API needs a generated Prisma client first: pnpm --filter @packforge/api exec prisma generate.
import { spawnSync } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";

const tsc = createRequire(import.meta.url).resolve("typescript/bin/tsc");
const dirs = [
  ...readdirSync("packages").map(d => join("packages", d)),
  join("apps", "api"),
  join("apps", "web"),
].filter(d => existsSync(join(d, "tsconfig.json")));
let failed = 0;
for (const d of dirs) {
  const r = spawnSync(process.execPath, [tsc, "--noEmit", "-p", d], { encoding: "utf8" });
  if (r.status === 0) console.log("ok   " + d);
  else { failed++; console.log("FAIL " + d + "\n" + (r.stdout + r.stderr).trim()); }
}
console.log(dirs.length - failed + "/" + dirs.length + " projects typecheck");
process.exit(failed ? 1 : 0);
