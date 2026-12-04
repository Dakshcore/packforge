/**
 * Minimal JSON-Schema-subset validator (dependency-free). See DECISIONS.md D4.
 * Supported keywords: type, required, properties, additionalProperties, enum,
 * minimum, maximum, minLength, maxLength, minItems, items.
 */
export interface ValidationIssue {
  path: string;
  keyword: string;
  message: string;
}

export interface JsonSchemaNode {
  type?: 'object' | 'array' | 'string' | 'number' | 'boolean';
  required?: string[];
  properties?: Record<string, JsonSchemaNode>;
  additionalProperties?: false;
  enum?: Array<string | number>;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  minItems?: number;
  items?: JsonSchemaNode;
}
function typeOf(value: unknown): string {
  if (value === null) return 'null';
  if (Array.isArray(value)) return 'array';
  return typeof value;
}

function joinPath(prefix: string, key: string): string {
  return prefix + '.' + key;
}
export function validateAgainstSchema(
  value: unknown,
  schema: JsonSchemaNode,
  path = '$',
): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  if (schema.type !== undefined && typeOf(value) !== schema.type) {
    issues.push({ path, keyword: 'type', message: path + ': expected ' + schema.type + ', got ' + typeOf(value) });
    return issues;
  }
  if (schema.enum !== undefined && !schema.enum.includes(value as never)) {
    issues.push({ path, keyword: 'enum', message: path + ': value not in enum' });
  }
  if (typeof value === 'number') {
    if (schema.minimum !== undefined && value < schema.minimum) {
      issues.push({ path, keyword: 'minimum', message: path + ': ' + value + ' < minimum ' + schema.minimum });
    }
    if (schema.maximum !== undefined && value > schema.maximum) {
      issues.push({ path, keyword: 'maximum', message: path + ': ' + value + ' > maximum ' + schema.maximum });
    }
  }
  if (typeof value === 'string') {
    checkStringBounds(value, schema, path, issues);
  }
  if (schema.type === 'object' && typeof value === 'object' && value !== null && !Array.isArray(value)) {
    const rec = value as Record<string, unknown>;
    for (const key of schema.required ?? []) {
      if (!(key in rec)) {
        issues.push({ path, keyword: 'required', message: path + ': missing required property ' + key });
      }
    }
    if (schema.properties) {
      for (const entry of Object.entries(schema.properties)) {
        const key = entry[0], sub = entry[1];
        if (key in rec) {
          for (const s of validateAgainstSchema(rec[key], sub, path + '.' + key)) issues.push(s);
        }
      }
    }
    if (schema.additionalProperties === false && schema.properties) {
      for (const key of Object.keys(rec)) {
        if (!(key in schema.properties)) {
          issues.push({ path, keyword: 'additionalProperties', message: path + ': unexpected property ' + key });
        }
      }
    }
  }
  if (schema.type === 'array' && Array.isArray(value)) {
    const arr = value as unknown[];
    if (schema.minItems !== undefined && arr.length < schema.minItems) {
      issues.push({ path, keyword: 'minItems', message: path + ': fewer than ' + schema.minItems + ' items' });
    }
    if (schema.items) {
      arr.forEach((item: unknown, i: number) => {
        for (const s of validateAgainstSchema(item, schema.items as JsonSchemaNode, path + '[' + i + ']')) issues.push(s);
      });
    }
  }
  return issues;
}

function strLen(value: unknown): number {
  return (value as string).length;
}

function pushLen(issues: ValidationIssue[], path: string, kw: string, msg: string): void {
  issues.push({ path, keyword: kw, message: path + ": " + msg });
}

function checkStringBounds(value: unknown, schema: JsonSchemaNode, path: string, issues: ValidationIssue[]): void {
  const n = strLen(value);
  guard(minOK(n, schema.minLength), issues, path, "minLength");
  guard(maxOK(n, schema.maxLength), issues, path, "maxLength");
}
function minOK(n: number, lim?: number): boolean {
  return lim === undefined || n >= lim;
}
function maxOK(n: number, lim?: number): boolean {
  return lim === undefined || n <= lim;
}
function guard(ok: boolean, issues: ValidationIssue[], path: string, kw: string): void {
  if (!ok) pushLen(issues, path, kw, "bound violated");
}
