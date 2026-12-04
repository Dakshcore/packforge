// Stable 32-bit FNV-1a hash -> 8 hex chars. Canonical version-hash primitive
// for DesignDocuments (mirrors packages/dielines fnv1a; kept here so shared
// stays dependency-free without importing the geometry package).
export function fnv1a(s: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = (h + ((h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24))) >>> 0;
  }
  return h.toString(16).padStart(8, "0");
}

export function canonicalHash(value: unknown): string {
  return fnv1a(JSON.stringify(value));
}
