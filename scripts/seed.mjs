// Seed a running API with demo data through its own HTTP endpoints, so every
// record passes the same validation as real traffic. Idempotent: re-running
// skips what already exists. Needs AUTH_MODE=dev-headers (local only).
//
//   pnpm api:start            (in another terminal)
//   pnpm api:seed
//
// Factories stay "pending". Verification needs a confirmed registry lookup
// (BLOCKERS B8); with REGISTRY_LOOKUP=stub and SEED_ADMIN_ID listed in
// ADMIN_USER_IDS on the API, the seed verifies them too.

const API = (process.env.API_URL ?? "http://localhost:" + (process.env.PORT ?? 4000)).replace(/\/$/, "");
const ADMIN = process.env.SEED_ADMIN_ID ?? "";

const who = (userId, orgId) => ({ "x-user-id": userId, "x-org-id": orgId, "x-role": "Owner" });
async function call(method, route, headers, body) {
  const res = await fetch(API + route, {
    method,
    headers: { ...headers, ...(body === undefined ? {} : { "content-type": "application/json" }) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  return { status: res.status, data };
}
function expectOk(r, what) {
  if (r.status >= 200 && r.status < 300) return r.data;
  throw new Error(what + " failed with " + r.status + ": " + JSON.stringify(r.data));
}

const BUYER = who("u-demo", "org-demo");
const PROJECT = "Ashwagandha Gummies";
const DESIGN = { templateCode: "STE", params: { L: 90, W: 40, H: 150 }, substrate: "SBS", gsm: 350 };

const FACTORIES = [
  {
    owner: who("u-capital", "org-capital"),
    body: {
      legalName: "Capital Cartons Pvt Ltd", gstin: "07AAECC1234E1Z5", udyamReg: "UDYAM-DL-09-0012345",
      location: { lat: 28.6139, lng: 77.209, city: "New Delhi", state: "Delhi" }, processes: ["offset", "digital"],
      substrates: ["SBS", "KRAFT"], maxSheetSizeMm: { w: 720, h: 1020 }, minQty: 500, certifications: ["ISO-9001"],
      finishes: ["foil", "spot-uv"], leadTimeDays: 12, capacityPerMonth: 400000, dielineFamilies: ["tuck-end"],
      description: "Offset and digital folding cartons for food and personal care.",
    },
  },
  {
    owner: who("u-sabarmati", "org-sabarmati"),
    body: {
      legalName: "Sabarmati Flexo Works", gstin: "24AABCS1234F1Z9", udyamReg: "UDYAM-GJ-01-0023456",
      location: { lat: 23.0225, lng: 72.5714, city: "Ahmedabad", state: "Gujarat" }, processes: ["flexo", "corrugation"],
      substrates: ["CORRUGATED", "KRAFT"], maxSheetSizeMm: { w: 1200, h: 1600 }, minQty: 1000, certifications: [],
      finishes: [], leadTimeDays: 15, capacityPerMonth: 250000, dielineFamilies: ["tuck-end", "mailer"],
      description: "Flexo-printed corrugated mailers and shipper boxes.",
    },
  },
];

async function main() {
  const health = await call("GET", "/health", {}).catch(e => { throw new Error("API not reachable at " + API + " (" + e.message + "). Start it with pnpm api:start."); });
  expectOk(health, "health check");

  // Demo buyer project + one carton design.
  const projects = expectOk(await call("GET", "/projects", BUYER), "list projects");
  let project = projects.find(p => p.name === PROJECT);
  if (!project) {
    project = expectOk(await call("POST", "/projects", BUYER, { name: PROJECT }), "create project");
    console.log("created project " + PROJECT + " (" + project.id + ")");
  } else console.log("project " + PROJECT + " exists (" + project.id + ")");
  const full = expectOk(await call("GET", "/projects/" + project.id, BUYER), "load project");
  if (full.designs.length === 0) {
    const d = expectOk(await call("POST", "/projects/" + project.id + "/designs", BUYER, DESIGN), "create design");
    console.log("created design " + d.id + " (" + DESIGN.templateCode + " " + JSON.stringify(DESIGN.params) + ")");
  } else console.log("design exists (" + full.designs[0].id + ")");

  // Factories, each owned by its own org.
  for (const f of FACTORIES) {
    const mine = expectOk(await call("GET", "/factories", f.owner), "list factories");
    let row = mine.find(x => x.gstin === f.body.gstin);
    if (!row) {
      row = expectOk(await call("POST", "/factories", f.owner, f.body), "onboard " + f.body.legalName);
      console.log("onboarded " + row.legalName + " (" + row.id + ", " + row.status + ")");
    } else console.log("factory " + row.legalName + " exists (" + row.status + ")");
    if (ADMIN && row.status !== "verified") {
      const v = await call("POST", "/admin/factories/" + row.id + "/verify", who(ADMIN, "org-platform"), { docsChecked: true });
      console.log(v.status === 200 ? "verified " + row.legalName : "not verified " + row.legalName + ": " + v.status + " " + JSON.stringify(v.data?.message ?? v.data));
    }
  }
  console.log("seed done against " + API);
}

main().catch(e => { console.error(e.message); process.exit(1); });
