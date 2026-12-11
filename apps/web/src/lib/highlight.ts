/** Split `text` into plain and matched segments for the query's terms (case-insensitive, whole terms ≥ 2 chars). */
export interface Segment {
  text: string;
  match: boolean;
}

const STOPWORDS = new Set(
  "a an and any are as at be by can do does for from has have how in is it of on or our that the this to we what when which who with you your".split(" "),
);

export function queryTerms(query: string): string[] {
  const terms = query
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter((t) => t.length >= 2 && !STOPWORDS.has(t));
  // Longest first so "encryption" wins over "encrypt" in the alternation.
  return [...new Set(terms)].sort((a, b) => b.length - a.length);
}

export function highlightSegments(text: string, query: string): Segment[] {
  const terms = queryTerms(query);
  if (terms.length === 0 || !text) return [{ text, match: false }];
  const escaped = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(${escaped.join("|")})`, "giu");
  const segments: Segment[] = [];
  let last = 0;
  for (const m of text.matchAll(pattern)) {
    const start = m.index ?? 0;
    if (start > last) segments.push({ text: text.slice(last, start), match: false });
    segments.push({ text: m[0], match: true });
    last = start + m[0].length;
  }
  if (last < text.length) segments.push({ text: text.slice(last), match: false });
  return segments.length ? segments : [{ text, match: false }];
}
