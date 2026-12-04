// Runs every CLI demo in apps/cli/src and fails if any of them fails.
import { spawnSync } from "node:child_process";
import { readdirSync } from "node:fs";

const dir = "apps/cli/src";
const demos = readdirSync(dir).filter(f => /^demo-.*\.ts$/.test(f)).sort();
let failed = 0;
for (const f of demos) {
  const r = spawnSync(process.execPath, ["--experimental-strip-types", "--no-warnings", dir + "/" + f], { stdio: ["ignore", "ignore", "pipe"], encoding: "utf8" });
  const ok = r.status === 0;
  if (!ok) failed++;
  console.log((ok ? "ok   " : "FAIL ") + f + (ok ? "" : "\n" + (r.stderr ?? "").slice(-1500)));
}
console.log(demos.length - failed + "/" + demos.length + " demos passed");
process.exit(failed === 0 ? 0 : 1);
