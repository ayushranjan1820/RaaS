import Link from "next/link";
import { Button } from "@/components/ui/button";
import { BrandLogo } from "@/theme/brand";

export default function NotFound() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-2xl flex-col justify-center gap-6 px-6">
      <BrandLogo />
      <p className="eyebrow">Error 404</p>
      <h1 className="text-4xl text-ink-900">We couldn&apos;t find that page.</h1>
      <p className="text-ink-700">The link may be out of date, or you may not have access to this workspace resource.</p>
      <div>
        <Button asChild>
          <Link href="/dashboard">Back to dashboard</Link>
        </Button>
      </div>
    </main>
  );
}
