# Porting notes

Running log for the FastAPI rewrite. Each prompt adds what it noticed. Rule: port
behaviour as-is and record oddities here; fixes happen in separate, later PRs so
the parity tests stay meaningful.

Format: what the TypeScript API does, why it matters, and what to do in Python.

## Found while writing CONTRACT.md (prompt 0)

1. **The same error comes back in different shapes.** NestJS's built-in
   exceptions give `{message, error, statusCode}` (shape A), while
   `new HttpException("text", code)` gives `{statusCode, message}` (shape B).
   Some routes use one for "missing" and the other for "not yours", with the same
   message: `rfq not found`, `quote not found`, `sample not found`, `order not found`.
   Some 409s are shape B (duplicate GSTIN, duplicate quote, duplicate sample).
   Approvals answer a Viewer with 403 shape B; every other 403 is shape A.
   *Python:* reproduce each shape exactly as CONTRACT.md says. The frontend only
   reads `message`, so standardising later is safe, but do it as its own PR.

2. **Errors raised inside a job always come back as shape B**, inline or queued
   (`Jobs.process` stores `{status, message}` and `unwrap` re-raises it).

3. **POST routes answer 201 even when nothing is created**, for example
   `POST /comments/:id/resolve`. That's NestJS's default. *Python:* set
   `status_code=201` on every POST route the contract marks 201.

4. **Admin actions are audited under the admin's org, not the target's.** Credit
   grants (`credits.grant`) and factory verification (`factory.verify`) write the
   audit row with the admin's `orgId`, so the affected org never sees them in
   `GET /audit`. Port as-is; likely worth fixing later.

5. **Exports contain only the dieline.** `runExport` builds the file from
   `templateCode` + `params`; artwork and text in the document are ignored. The
   FREE-plan watermark is only applied to SVG, so DXF/CF2/PDF exports from FREE
   orgs have `watermarkRequired: true, watermarked: false`. Engine-phase work.

6. **AI provider checks are inconsistent.** `POST /ai/directions` checks the
   provider configuration before queueing, but a misconfigured provider throws a
   plain error, so the caller gets a generic 500. `POST /ai/artwork` checks
   nothing up front, so the job fails with a 500.

7. **Races that hit unique constraints become 500s.**
   - Two simultaneous factory sign-ups with the same GSTIN: the existence check is
     not locked, so the second insert fails.
   - Two simultaneous sample requests for one quote: no lock either.

   *Python:* port as-is (a unique-violation error becomes a 500). Consider a 409
   later.

8. **Request bodies are limited to about 100 KB** (Express default, never raised).
   A design version with Replicate artwork embedded as base64 data URIs will
   exceed it. The editor doesn't save to the API yet, so nobody has hit it.
   *Python:* FastAPI has no built-in body limit; choose one deliberately
   (configurable) and tell Daksh. Do not silently copy 100 KB.

9. **Invalid JSON is reported to Sentry as a 500.** The Sentry filter treats any
   error that is not a NestJS exception as status 500. The client gets a 400, but
   Sentry logs it as a server error. *Python:* report only real 5xx errors.

10. **Dev-headers mode fixes a user's role and org the first time they're seen.**
    Later `x-role` headers are ignored; a different `x-org-id` gets 403. Tests that
    switch roles must use a different `x-user-id` per role.

11. **Viewers can post comments.** `POST /designs/:id/comments` has no role check.
    Probably intended (reviewers comment); confirm with Daksh.

12. **`GET /designs/:id/diff` without `from` or `to` answers 404 "design version
    not found"** instead of 400.

13. **Factory registration numbers are visible to every member.** `GET /factories`
    and `POST /match` return verified factories' full records, including `gstin`
    and `udyamReg`, to any signed-in user of any org.

14. **An export's file is uploaded to S3 before the credits are spent.** If the
    spend is then refused, the uploaded object is left with no `Export` row. The TS
    code says so in a comment; keep the order (the alternative is a paid export
    with no file).

15. **Razorpay's event id header is not covered by the signature.** This is handled
    by the unique `(provider, paymentRef)` key, so a replay under a new event id
    still can't pay twice. The Python version must keep that second unique key.

## Known domain bugs to carry over unchanged (from the code review)

- **EPR classifier** (`packages/rules/src/india-food.ts:39`): the substring regex
  `/pe|pp|pet|…/` matches "paper", so any substrate name containing "paper" is
  classed as flexible plastic. "PET bottle" and "HDPE jar" come out as flexible,
  not rigid.
- **FSSAI** (`india-food.ts:23-25`): missing nutrition panel and missing allergen
  declaration are `WARN`, so they don't block approval.
- **STE dieline** (engine, later): four tuck lids instead of two, and no tuck
  tongues on any tuck template.

## Things CONTRACT.md could not confirm from the code alone

- The exact response body for invalid JSON and for oversized bodies (Express body
  parser errors). Check against the running TypeScript API in prompt 11.
- The exact zod wording for each validation issue. The frontend doesn't show it,
  so it isn't a parity requirement.
