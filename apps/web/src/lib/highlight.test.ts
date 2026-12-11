import { highlightSegments, queryTerms } from "./highlight";

describe("highlightSegments", () => {
  it("marks query terms case-insensitively, including word prefixes", () => {
    const segments = highlightSegments("Customer data is Encrypted at rest.", "encrypt data");
    expect(segments.filter((s) => s.match).map((s) => s.text)).toEqual(["data", "Encrypt"]);
    expect(segments.map((s) => s.text).join("")).toBe("Customer data is Encrypted at rest.");
  });

  it("ignores stopwords and does not match inside words", () => {
    expect(queryTerms("Is the data encrypted?")).toEqual(["encrypted", "data"]);
    expect(highlightSegments("metadata", "data").some((s) => s.match)).toBe(false);
  });

  it("treats punctuation in the query as a separator, never as regex syntax", () => {
    const matched = highlightSegments("Use TLS v1.2+ (or higher)", "tls (v1.2+").filter((s) => s.match);
    expect(matched.map((s) => s.text)).toEqual(["TLS", "v1"]);
  });
});
