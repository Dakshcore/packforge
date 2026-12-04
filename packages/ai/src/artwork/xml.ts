// Minimal, dependency-free XML reader/writer for panel artwork SVG. It runs in
// Node (tests, API) and the browser alike, so the Konva bridge never needs a
// DOM. Attribute values are entity-decoded on read and re-encoded on write;
// everything else (comments, CDATA, processing instructions, doctype) is kept
// verbatim so unsupported markup survives a round trip unchanged.

export interface XmlElement { type: "element"; name: string; attrs: Array<[string, string]>; children: XmlNode[] }
export interface XmlText { type: "text"; text: string }
export interface XmlRaw { type: "raw"; text: string }
export type XmlNode = XmlElement | XmlText | XmlRaw;

const ENTITIES: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: "\"", apos: "'" };

export function decodeEntities(s: string): string {
  if (!s.includes("&")) return s;
  return s.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|[a-zA-Z]+);/g, (m, ent: string) => {
    if (ent.startsWith("#x")) return String.fromCodePoint(parseInt(ent.slice(2), 16));
    if (ent.startsWith("#")) return String.fromCodePoint(parseInt(ent.slice(1), 10));
    return ENTITIES[ent] ?? m;
  });
}

export function escapeAttr(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;");
}

export function escapeText(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

export function parseXml(src: string): XmlNode[] {
  let i = 0;
  const root: XmlNode[] = [];
  const stack: XmlElement[] = [];
  const push = (n: XmlNode): void => {
    const top = stack[stack.length - 1];
    if (top) top.children.push(n); else root.push(n);
  };
  const rawUntil = (end: string): void => {
    const j = src.indexOf(end, i);
    if (j < 0) throw new Error("unterminated markup at " + i);
    push({ type: "raw", text: src.slice(i, j + end.length) });
    i = j + end.length;
  };
  while (i < src.length) {
    if (src[i] !== "<") {
      const j = src.indexOf("<", i);
      const end = j < 0 ? src.length : j;
      push({ type: "text", text: decodeEntities(src.slice(i, end)) });
      i = end;
      continue;
    }
    if (src.startsWith("<!--", i)) { rawUntil("-->"); continue; }
    if (src.startsWith("<![CDATA[", i)) { rawUntil("]]>"); continue; }
    if (src.startsWith("<?", i)) { rawUntil("?>"); continue; }
    if (src.startsWith("<!", i)) { rawUntil(">"); continue; }
    if (src.startsWith("</", i)) {
      const j = src.indexOf(">", i);
      if (j < 0) throw new Error("unterminated closing tag at " + i);
      const name = src.slice(i + 2, j).trim();
      const open = stack.pop();
      if (!open || open.name !== name) throw new Error("mismatched </" + name + "> at " + i);
      i = j + 1;
      continue;
    }
    // Opening tag: name, then attributes until > or />.
    i++;
    const nameMatch = /^[^\s/>]+/.exec(src.slice(i, i + 256));
    if (!nameMatch) throw new Error("bad tag at " + i);
    const el: XmlElement = { type: "element", name: nameMatch[0], attrs: [], children: [] };
    i += nameMatch[0].length;
    let selfClosing = false;
    for (;;) {
      while (i < src.length && /\s/.test(src[i] as string)) i++;
      if (i >= src.length) throw new Error("unterminated tag <" + el.name + ">");
      if (src.startsWith("/>", i)) { selfClosing = true; i += 2; break; }
      if (src[i] === ">") { i++; break; }
      const eq = src.indexOf("=", i);
      if (eq < 0) throw new Error("attribute without value in <" + el.name + ">");
      const key = src.slice(i, eq).trim();
      i = eq + 1;
      while (/\s/.test(src[i] as string)) i++;
      const q = src[i];
      if (q !== "\"" && q !== "'") throw new Error("unquoted attribute " + key + " in <" + el.name + ">");
      const close = src.indexOf(q, i + 1);
      if (close < 0) throw new Error("unterminated attribute " + key);
      el.attrs.push([key, decodeEntities(src.slice(i + 1, close))]);
      i = close + 1;
    }
    push(el);
    if (!selfClosing) stack.push(el);
  }
  if (stack.length > 0) throw new Error("unclosed <" + (stack[stack.length - 1] as XmlElement).name + ">");
  return root;
}

export function writeXml(nodes: XmlNode[]): string {
  let out = "";
  for (const n of nodes) {
    if (n.type === "text") out += escapeText(n.text);
    else if (n.type === "raw") out += n.text;
    else {
      out += "<" + n.name;
      for (const [k, v] of n.attrs) out += " " + k + "=\"" + escapeAttr(v) + "\"";
      out += n.children.length === 0 ? "/>" : ">" + writeXml(n.children) + "</" + n.name + ">";
    }
  }
  return out;
}

export function getAttr(el: XmlElement, key: string): string | undefined {
  for (const [k, v] of el.attrs) if (k === key) return v;
  return undefined;
}
