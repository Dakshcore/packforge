// Records how @clerk/backend's verifyToken treats a set of session tokens, so
// the Python port (backend/app/auth/clerk.py) is checked against the real
// library the TS API uses (apps/api/src/common.ts, clerkIdentity).
//
//   node backend/tools/dump_clerk_fixtures.mjs [output folder]
//
// Needs @clerk/backend installed: either `pnpm install` in the repo (it is a
// dependency of apps/api), or set CLERK_NODE_MODULES to a folder whose
// node_modules contains it, e.g.
//   mkdir /tmp/clerk && cd /tmp/clerk && npm install --ignore-scripts @clerk/backend@<locked version>
//   CLERK_NODE_MODULES=/tmp/clerk node backend/tools/dump_clerk_fixtures.mjs
// Writes backend/tests/fixtures/clerk_tokens.json by default.
//
// Nothing goes over the network: fetch is replaced before Clerk loads, and
// serves a fake JWKS. The clock (Date.now) is pinned, so expiry checks are
// repeatable. Fresh keys are made on every run, so the tokens differ from run
// to run; tests/test_clerk_fixtures.py compares the verdicts, case by case.
// No private key is written: the fixture holds public keys and signed tokens.

import { createSign, generateKeyPairSync, sign as cryptoSign } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const repo = join(here, "..", "..");
const outDir = process.argv[2] ?? join(here, "..", "tests", "fixtures");

// ------------------------------------------------------- fake fetch, clock ---

let NOW = Date.UTC(2026, 11, 5, 9, 30, 0, 250); // ms; the .250 checks that only whole seconds count
const realDateNow = Date.now;
Date.now = () => NOW;

let jwksResponse = { status: 200, body: { keys: [] } };
const fetchLog = [];
globalThis.fetch = async (url, init = {}) => {
  fetchLog.push({ url: String(url), headers: { ...(init.headers ?? {}) } });
  return new Response(JSON.stringify(jwksResponse.body), {
    status: jwksResponse.status,
    headers: { "content-type": "application/json" },
  });
};

const require = createRequire(
  process.env.CLERK_NODE_MODULES ? join(process.env.CLERK_NODE_MODULES, "index.js") : join(repo, "apps", "api", "package.json"),
);
const clerkVersion = require("@clerk/backend/package.json").version;
const { verifyToken } = require("@clerk/backend"); // loaded after fetch is replaced: Clerk binds fetch on load

// ----------------------------------------------------------------- tokens ---

const b64 = (data) => Buffer.from(data).toString("base64url");
const rsaA = generateKeyPairSync("rsa", { modulusLength: 2048 });
const rsaB = generateKeyPairSync("rsa", { modulusLength: 2048 });
const rsa4096 = generateKeyPairSync("rsa", { modulusLength: 4096 });
const ecP256 = generateKeyPairSync("ec", { namedCurve: "P-256" });
const pem = (pair) => pair.publicKey.export({ type: "spki", format: "pem" });
const jwk = (pair, extra) => ({ ...pair.publicKey.export({ format: "jwk" }), ...extra });

function signWith(alg, privateKey, input) {
  if (alg === "ES256") return cryptoSign("sha256", Buffer.from(input), { key: privateKey, dsaEncoding: "ieee-p1363" });
  const hash = { RS256: "RSA-SHA256", RS384: "RSA-SHA384", RS512: "RSA-SHA512" }[alg] ?? "RSA-SHA256";
  return createSign(hash).update(input).sign(privateKey);
}

const nowS = () => Math.floor(NOW / 1000);
const HEADER = { alg: "RS256", typ: "JWT", kid: "ins_a", cat: "cl_B7d4PD111AAA" };
const claims = (extra = {}) => ({
  azp: "http://localhost:3000", exp: nowS() + 60, iat: nowS() - 5, iss: "https://test.clerk.accounts.dev",
  nbf: nowS() - 5, sid: "sess_1", sub: "user_a", v: 2, ...extra,
});

// Builds a token. `payloadText`/`headerText` give the JSON text exactly (for
// values JSON.stringify cannot write, like 1e400); `drop` removes claims.
function token({ header = {}, dropHeader = [], payload = {}, drop = [], payloadText, headerText, payloadBytes, key = rsaA.privateKey, alg, pad = "", tamper } = {}) {
  const h = { ...HEADER, ...header };
  for (const name of dropHeader) delete h[name];
  const p = claims(payload);
  for (const name of drop) delete p[name];
  const rawHeader = b64(headerText ?? JSON.stringify(h));
  const rawPayload = b64(payloadBytes ?? payloadText ?? JSON.stringify(p)) + pad;
  const input = rawHeader + "." + rawPayload;
  let signature = b64(signWith(alg ?? h.alg, key, input));
  if (tamper) signature = tamper(signature);
  return input + "." + signature;
}

// --------------------------------------------------------------- configs ---

const PARTIES = ["http://localhost:3000"];
const configs = {
  rsa: { jwtKey: pem(rsaA), authorizedParties: PARTIES },
  rsaNoParties: { jwtKey: pem(rsaA) },
  rsaEscapedNewlines: { jwtKey: pem(rsaA).replace(/\n/g, "\\n"), authorizedParties: PARTIES },
  rsaPkcs1: { jwtKey: rsaA.publicKey.export({ type: "pkcs1", format: "pem" }), authorizedParties: PARTIES },
  rsa4096: { jwtKey: pem(rsa4096), authorizedParties: PARTIES },
  es256: { jwtKey: pem(ecP256), authorizedParties: PARTIES },
};

// Exactly how common.ts calls verifyToken.
async function verify(tok, config) {
  const options = {
    ...(config.secretKey ? { secretKey: config.secretKey } : {}),
    ...(config.jwtKey ? { jwtKey: config.jwtKey } : {}),
    ...(config.authorizedParties?.length ? { authorizedParties: config.authorizedParties } : {}),
  };
  try {
    const payload = await verifyToken(tok, options);
    return { ok: true, payload: JSON.stringify(payload) };
  } catch (e) {
    return { ok: false, reason: e?.reason ?? String(e?.message ?? e) };
  }
}

const cases = [];
async function add(name, config, tok) {
  cases.push({ name, config, token: tok, ...(await verify(tok, configs[config])) });
}

// Signature, algorithm, key handling.
await add("valid v2 token with an org", "rsa", token({ payload: { o: { id: "org_acme", rol: "admin", slg: "acme" } } }));
await add("valid v1 token", "rsa", token({ payload: { v: 1, org_id: "org_acme", org_role: "org:member" } }));
await add("signed by another key", "rsa", token({ key: rsaB.privateKey }));
await add("signature tampered", "rsa", token({ tamper: (s) => (s[5] === "A" ? "B" : "A") + s.slice(1) }));
await add("signature with non-zero leftover bits", "rsa", token({ tamper: (s) => s + "B" }));
await add("signature with one extra character", "rsa", token({ tamper: (s) => s + "A" }));
await add("RS384 with the local RSA key", "rsa", token({ header: { alg: "RS384" } }));
await add("RS512 with the local RSA key", "rsa", token({ header: { alg: "RS512" } }));
await add("alg none", "rsa", token({ header: { alg: "none" }, tamper: () => "" }));
await add("alg HS256", "rsa", token({ header: { alg: "HS256" } }));
await add("alg missing", "rsa", token({ dropHeader: ["alg"], alg: "RS256" }));
await add("ES256 with a P-256 key", "es256", token({ header: { alg: "ES256" }, key: ecP256.privateKey }));
await add("RS256 against a P-256 key", "es256", token());
await add("ES256 against an RSA key", "rsa", token({ header: { alg: "ES256" }, key: ecP256.privateKey }));
await add("jwtKey with escaped newlines", "rsaEscapedNewlines", token());
await add("jwtKey in PKCS#1 form", "rsaPkcs1", token());
await add("4096-bit RSA jwtKey", "rsa4096", token({ key: rsa4096.privateKey }));
await add("kid is ignored with a local key", "rsa", token({ header: { kid: "something_else" } }));
await add("kid missing with a local key", "rsa", token({ dropHeader: ["kid"] }));

// Header fields.
await add("typ missing", "rsa", token({ dropHeader: ["typ"] }));
await add("typ lower case", "rsa", token({ header: { typ: "jwt" } }));
await add("typ null", "rsa", token({ header: { typ: null } }));
await add("cat missing", "rsa", token({ dropHeader: ["cat"] }));
await add("cat JWT template", "rsa", token({ header: { cat: "cl_B7d4PD222AAA" } }));
await add("cat M2M token", "rsa", token({ header: { cat: "cl_B7d4PD333AAA" } }));
await add("header is an array", "rsa", token({ headerText: "[1]" }));

// Shape and encoding.
await add("two parts", "rsa", token().split(".").slice(0, 2).join("."));
await add("four parts", "rsa", token() + ".x");
await add("empty token", "rsa", "");
await add("bad base64 character in payload", "rsa", (() => { const [h, p, s] = token().split("."); return h + "." + p.slice(0, -1) + "*." + s; })());
await add("padding after the payload, signed with it", "rsa", token({ pad: "==" }));
await add("payload starts with a byte order mark", "rsa", token({ payloadBytes: Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from(JSON.stringify(claims()))]) }));
await add("invalid UTF-8 in a claim", "rsa", token({ payloadBytes: Buffer.from(JSON.stringify(claims({ org_slug: "ACME" })).replace("ACME", "ACÿE"), "latin1") }));
await add("payload is an array", "rsa", token({ payloadText: "[1]" }));
await add("payload uses NaN", "rsa", token({ payloadText: JSON.stringify(claims()).replace(/"exp":\d+/, '"exp":NaN') }));
await add("duplicate sub claim", "rsa", token({ payloadText: JSON.stringify(claims()).replace('"sub":"user_a"', '"sub":"user_a","sub":"user_b"') }));
await add("integer-like claim names", "rsa", token({ payload: { 10: "ten", 2: "two", o: { id: "org_x", 1: "one" } } }));

// Time claims (clock skew is 5 s; only whole seconds count).
await add("expired 10 minutes ago", "rsa", token({ payload: { exp: nowS() - 600 } }));
await add("expired exactly at the skew", "rsa", token({ payload: { exp: nowS() - 5 } }));
await add("expires just inside the skew", "rsa", token({ payload: { exp: nowS() - 4 } }));
await add("fractional exp is cut to whole seconds", "rsa", token({ payload: { exp: nowS() - 4.5 } }));
await add("exp missing", "rsa", token({ drop: ["exp"] }));
await add("exp null", "rsa", token({ payload: { exp: null } }));
await add("exp as a string", "rsa", token({ payload: { exp: String(nowS() + 60) } }));
await add("exp true", "rsa", token({ payload: { exp: true } }));
await add("exp 1e400 (Infinity)", "rsa", token({ payloadText: JSON.stringify(claims()).replace(/"exp":\d+/, '"exp":1e400') }));
await add("exp far in the past beyond the Date range", "rsa", token({ payload: { exp: -1e20 } }));
await add("exp above 2^53", "rsa", token({ payloadText: JSON.stringify(claims()).replace(/"exp":\d+/, '"exp":9007199254740993') }));
await add("nbf at the skew", "rsa", token({ payload: { nbf: nowS() + 5 } }));
await add("nbf past the skew", "rsa", token({ payload: { nbf: nowS() + 6 } }));
await add("nbf missing", "rsa", token({ drop: ["nbf"] }));
await add("nbf null", "rsa", token({ payload: { nbf: null } }));
await add("iat at the skew", "rsa", token({ payload: { iat: nowS() + 5 } }));
await add("iat past the skew", "rsa", token({ payload: { iat: nowS() + 6 } }));
await add("iat as a string", "rsa", token({ payload: { iat: "1" } }));

// Subject and authorized party.
await add("sub missing", "rsa", token({ drop: ["sub"] }));
await add("sub is a number", "rsa", token({ payload: { sub: 123 } }));
await add("sub empty", "rsa", token({ payload: { sub: "" } }));
await add("azp not allowed", "rsa", token({ payload: { azp: "https://evil.example" } }));
await add("azp missing", "rsa", token({ drop: ["azp"] }));
await add("azp empty", "rsa", token({ payload: { azp: "" } }));
await add("azp missing, no parties configured", "rsaNoParties", token({ drop: ["azp"] }));
await add("azp anything, no parties configured", "rsaNoParties", token({ payload: { azp: "https://evil.example" } }));
await add("audience is not checked", "rsa", token({ payload: { aud: "someone-else" } }));
await add("issuer is not checked", "rsa", token({ payload: { iss: "https://evil.example" } }));
await add("pending session", "rsa", token({ payload: { sts: "pending" } }));

// --------------------------------------------------- keys from Clerk's API ---

// Each scenario uses its own secret key: Clerk caches keys per secret key.
const scenarios = [];
async function scenario(name, config, jwks, steps) {
  const out = { name, config, jwks, steps: [] };
  for (const step of steps) {
    if (step.advanceMs) NOW += step.advanceMs;
    jwksResponse = step.jwksResponse ?? { status: 200, body: jwks };
    const before = fetchLog.length;
    const tok = step.token();
    const result = await verify(tok, config);
    out.steps.push({ name: step.name, advanceMs: step.advanceMs ?? 0, response: jwksResponse, token: tok, ...result, fetches: fetchLog.slice(before) });
  }
  scenarios.push(out);
}

const far = { exp: nowS() + 7200 };
const keyA = jwk(rsaA, { kid: "ins_a", alg: "RS256", use: "sig" });
await scenario("cache", { secretKey: "fake_secret_cache", authorizedParties: PARTIES }, { keys: [keyA] }, [
  { name: "first token loads the keys", token: () => token({ payload: far }) },
  { name: "same kid a second later: cached", advanceMs: 1000, token: () => token({ payload: far }) },
  { name: "unknown kid fetches again and fails", token: () => token({ header: { kid: "ins_unknown" }, payload: far }) },
  { name: "no kid fetches again and fails", token: () => token({ dropHeader: ["kid"], payload: far }) },
  { name: "just under 5 minutes later: cached", advanceMs: 299_999, token: () => token({ payload: far }) },
  { name: "5 minutes after the last load: fetched again", advanceMs: 1, token: () => token({ payload: far }) },
]);
await scenario("keys unavailable", { secretKey: "fake_secret_down" }, { keys: [keyA] }, [
  { name: "server error, retried, then refused", jwksResponse: { status: 500, body: { errors: [{ code: "internal" }] } }, token: () => token({ payload: far }) },
  { name: "invalid secret key", jwksResponse: { status: 401, body: { errors: [{ code: "clerk_key_invalid", message: "bad key" }] } }, token: () => token({ payload: far }) },
  { name: "empty key list", jwksResponse: { status: 200, body: { keys: [] } }, token: () => token({ payload: far }) },
  { name: "back up", token: () => token({ payload: far }) },
]);
await scenario("key details", { secretKey: "fake_secret_details" }, {
  keys: [
    jwk(rsaA, { kid: "ins_rs384", alg: "RS384", use: "sig" }),
    jwk(rsaA, { kid: "ins_enc", alg: "RS256", use: "enc" }),
    jwk(rsaA, { kid: "ins_noalg", use: "sig" }),
    jwk(rsaA, { kid: "ins_ops", alg: "RS256", key_ops: ["encrypt"] }),
    jwk(ecP256, { kid: "ins_ec", alg: "ES256", use: "sig" }),
    { kty: "RSA", alg: "RS256", n: keyA.n, e: keyA.e },
  ],
}, [
  { name: "RS256 token, key says RS384", token: () => token({ header: { kid: "ins_rs384" }, payload: far }) },
  { name: "RS384 token, key says RS384", token: () => token({ header: { kid: "ins_rs384", alg: "RS384" }, payload: far }) },
  { name: "key for encryption", token: () => token({ header: { kid: "ins_enc" }, payload: far }) },
  { name: "key without alg", token: () => token({ header: { kid: "ins_noalg", alg: "RS512" }, payload: far }) },
  { name: "key_ops without verify", token: () => token({ header: { kid: "ins_ops" }, payload: far }) },
  { name: "EC key", token: () => token({ header: { kid: "ins_ec", alg: "ES256" }, key: ecP256.privateKey, payload: far }) },
  { name: "RS256 token for the EC key", token: () => token({ header: { kid: "ins_ec" }, payload: far }) },
]);
await scenario("local and remote keys", { secretKey: "fake_secret_both", jwtKey: pem(rsaA) }, {
  keys: [jwk(rsaA, { kid: "ins_rs384", alg: "RS384", use: "sig" })],
}, [
  { name: "RS256 uses the local key, no fetch", token: () => token({ header: { kid: "ins_rs384" }, payload: far }) },
  { name: "RS384 falls back to the JWKS", token: () => token({ header: { kid: "ins_rs384", alg: "RS384" }, payload: far }) },
]);

Date.now = realDateNow;

// ------------------------------------------------------------------ write ---

mkdirSync(outDir, { recursive: true });
writeFileSync(
  join(outDir, "clerk_tokens.json"),
  JSON.stringify({ clerkBackendVersion: clerkVersion, nowMs: Date.UTC(2026, 11, 5, 9, 30, 0, 250), configs, cases, scenarios }, null, 2) + "\n",
);
