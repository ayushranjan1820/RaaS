import type { Metadata } from "next";
import { DemoNote } from "@/components/domain/demo-note";
import { SearchPlayground } from "@/components/knowledge/search-playground";
import { PageHeader } from "@/components/layout/page-header";

export const metadata: Metadata = { title: "Search playground" };

export default function PlaygroundPage() {
  return (
    <>
      <PageHeader
        eyebrow="Knowledge"
        title="Search playground"
        description="Ask a question the way a questionnaire would and see exactly which passages the answering agent retrieves. Results respect your access groups; the questionnaire preview applies the stricter rules a run uses."
      />
      <DemoNote resource="search">Demo workspace: keyword search over sample passages. The live API runs hybrid retrieval with reranking.</DemoNote>
      <SearchPlayground />
    </>
  );
}
