import { test } from "node:test";
import assert from "node:assert/strict";
import { validateAgainstSchema } from "../src/schema/validator.ts";

test("nested required + additionalProperties", () => {
  const schema = {
    type: "object" as const,
    required: ["a"],
    additionalProperties: false as const,
    properties: { a: { type: "number" as const } },
  };
  assert.ok(validateAgainstSchema({}, schema).some(i => i.keyword === "required"));
  assert.ok(validateAgainstSchema({ a: 1, b: 2 }, schema).some(i => i.keyword === "additionalProperties"));
  assert.equal(validateAgainstSchema({ a: 1 }, schema).length, 0);
});

test("enum, bounds, minItems", () => {
  const s = { type: "string" as const, enum: ["x", "y"] };
  assert.ok(validateAgainstSchema("z", s).some(i => i.keyword === "enum"));
  const n = { type: "number" as const, minimum: 0, maximum: 10 };
  assert.ok(validateAgainstSchema(-1, n).some(i => i.keyword === "minimum"));
  assert.ok(validateAgainstSchema(11, n).some(i => i.keyword === "maximum"));
  const arr = { type: "array" as const, minItems: 2, items: { type: "number" as const } };
  assert.ok(validateAgainstSchema([1], arr).some(i => i.keyword === "minItems"));
  assert.ok(validateAgainstSchema(["a", 2], arr).some(i => i.path.includes("[0]")));
});
