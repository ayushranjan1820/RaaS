import { formatBytes, formatCount, formatCurrency, formatDate, formatPercent, formatRelative, initials } from "./utils";

describe("format helpers", () => {
  it("formats byte sizes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(25 * 1024 * 1024)).toBe("25 MB");
  });

  it("formats calendar dates in UTC", () => {
    expect(formatDate("2027-03-31")).toBe("31 Mar 2027");
  });

  it("formats counts with grouping below 10k and compact above", () => {
    expect(formatCount(1284)).toBe("1,284");
    expect(formatCount(12_940)).toBe("12.9K");
  });

  it("formats ratios as percentages", () => {
    expect(formatPercent(0.74)).toBe("74%");
    expect(formatPercent(0.745, 1)).toBe("74.5%");
  });

  it("keeps cents for small currency values only", () => {
    expect(formatCurrency(14.2)).toBe("$14.20");
    expect(formatCurrency(1250)).toBe("$1,250");
  });

  it("formats relative time in the largest sensible unit", () => {
    const now = new Date("2026-12-10T12:00:00Z");
    expect(formatRelative("2026-12-10T11:30:00Z", now)).toBe("30 minutes ago");
    expect(formatRelative("2026-12-10T09:00:00Z", now)).toBe("3 hours ago");
    expect(formatRelative("2026-12-08T12:00:00Z", now)).toBe("2 days ago");
  });

  it("builds initials from the first two names", () => {
    expect(initials("Priya Raman")).toBe("PR");
    expect(initials("  mei   tanaka  extra ")).toBe("MT");
  });
});
