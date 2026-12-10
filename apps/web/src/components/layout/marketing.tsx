import Link from "next/link";
import { Button } from "@/components/ui/button";
import { BRAND, BrandLogo } from "@/theme/brand";

const NAV = [
  { href: "/#how-it-works", label: "How it works" },
  { href: "/#platform", label: "Platform" },
  { href: "/#trust", label: "Trust & security" },
  { href: "/#insights", label: "Insights" },
];

export function MarketingHeader() {
  return (
    <header className="sticky top-0 z-40 border-b border-line bg-canvas/95 backdrop-blur supports-[backdrop-filter]:bg-canvas/85">
      <div className="h-[3px] bg-ember-600" aria-hidden="true" />
      <div className="mx-auto flex h-[4.5rem] max-w-7xl items-center gap-10 px-6">
        <Link href="/" aria-label={`${BRAND.name} home`}>
          <BrandLogo />
        </Link>
        <nav aria-label="Main" className="hidden lg:block">
          <ul className="flex items-center gap-8">
            {NAV.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  className="relative py-6 text-sm font-medium text-ink-800 transition-colors hover:text-ember-700"
                >
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <div className="ml-auto flex items-center gap-3">
          <Button asChild variant="ghost" size="md" className="hidden sm:inline-flex">
            <Link href="/login">Sign in</Link>
          </Button>
          <Button asChild>
            <Link href="/login">Book a demo</Link>
          </Button>
        </div>
      </div>
    </header>
  );
}

const FOOTER_COLUMNS = [
  {
    title: "Platform",
    links: ["Questionnaire automation", "Answer library", "Live verification", "Review workflows", "Exports"],
  },
  { title: "Frameworks", links: ["SOC 2", "ISO/IEC 27001", "CAIQ v4", "HECVAT", "GDPR & DPAs"] },
  { title: "Company", links: ["About", "Careers", "Partners", "Contact"] },
  { title: "Trust", links: ["Security overview", "Subprocessors", "Data processing", "Status"] },
];

export function MarketingFooter() {
  return (
    <footer className="bg-ink-900 text-ink-300">
      <div className="mx-auto grid max-w-7xl gap-12 px-6 py-16 lg:grid-cols-[1.4fr_repeat(4,1fr)]">
        <div className="flex flex-col gap-5">
          <BrandLogo inverted />
          <p className="max-w-xs text-sm leading-relaxed text-ink-300">{BRAND.description}</p>
        </div>
        {FOOTER_COLUMNS.map((col) => (
          <div key={col.title} className="flex flex-col gap-4">
            <h2 className="font-sans text-xs font-semibold tracking-[0.08em] text-white uppercase">{col.title}</h2>
            <ul className="flex flex-col gap-2.5">
              {col.links.map((label) => (
                <li key={label}>
                  <span className="text-sm text-ink-300">{label}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="border-t border-white/10">
        <div className="mx-auto flex max-w-7xl flex-col gap-3 px-6 py-6 text-xs text-ink-300 md:flex-row md:items-center md:justify-between">
          <p>© {new Date().getFullYear()} {BRAND.name}. All rights reserved.</p>
          <p>Privacy · Terms · Cookie settings · Accessibility</p>
        </div>
      </div>
    </footer>
  );
}
