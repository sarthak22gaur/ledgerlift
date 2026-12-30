"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { request, useIsSample } from "@/lib/api";

/** Shown on every page while the made-up ledger is open. */
export default function SampleBar() {
  const sample = useIsSample();
  const [leaving, setLeaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!sample) return null;

  async function exit() {
    setLeaving(true);
    try {
      await request("/api/demo", { method: "DELETE" });
      window.location.assign("/"); // nothing of the sample stays on the page
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work.");
      setLeaving(false);
    }
  }

  return (
    <section aria-label="Sample data" className="flex shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b bg-amber-100 px-4 py-2 text-sm text-amber-950 sm:px-6 dark:bg-amber-950 dark:text-amber-100">
      <p className="min-w-0 flex-1"><strong className="font-semibold">Sample data.</strong> Everything here is made up. {error}</p>
      <Button variant="outline" disabled={leaving} onClick={() => void exit()}>Exit<span className="sr-only"> sample data</span></Button>
    </section>
  );
}
