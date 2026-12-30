"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import type { AccountsData } from "@/components/statements/accounts-editor";
import { AddFiles } from "@/components/statements/add-files";
import { ImportList } from "@/components/statements/import-list";
import { StatementList } from "@/components/statements/statement-list";
import { buttonVariants } from "@/components/ui/button";
import { useApi, useIsSample } from "@/lib/api";
import { count, type Coverage, type Repeats, type Statement } from "@/lib/statements";
import { cn } from "@/lib/utils";

/** Points to the check of files saved by versions that didn't compare them. */
function RepeatsNotice() {
  const { data } = useApi<{ accounts: Repeats[] }>("/api/statements/overlaps");
  if (!data?.accounts.length) return null;
  const repeated = data.accounts.reduce((sum, account) => sum + account.repeated.length, 0);
  const questions = data.accounts.reduce((sum, account) => sum + account.questions.length, 0);
  const unlinked = data.accounts.reduce((sum, account) => sum + account.unlinked.length, 0);
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-muted/50 p-4 text-sm">
      <p className="min-w-0 flex-1 basis-60">
        Some files you imported earlier cover the same days.{" "}
        {[
          repeated && `${count(repeated, "purchase")} ${repeated === 1 ? "is" : "are"} counted twice.`,
          questions && `${count(questions, "question")} ${questions === 1 ? "needs" : "need"} your answer.`,
          unlinked && `${count(unlinked, "file")} ${unlinked === 1 ? "has" : "have"} to be read again first.`,
        ].filter(Boolean).join(" ")}
      </p>
      <Link href="/statements/overlaps" className={cn(buttonVariants({ variant: "outline" }))}>Check them</Link>
    </div>
  );
}

function Statements({ statements }: { statements: Statement[] }) {
  const accounts = useApi<AccountsData>("/api/rules/accounts").data;
  const coverage = useApi<Coverage[]>("/api/coverage").data;
  const onlyProblems = useSearchParams().get("show") === "problems";
  const sample = useIsSample();
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {!sample && <><AddFiles kinds={accounts?.kinds.map((kind) => kind.label)} /><RepeatsNotice /><ImportList /></>}
      <StatementList statements={statements} accounts={accounts?.accounts ?? []} coverage={coverage} onlyProblems={onlyProblems} />
    </div>
  );
}

export default function StatementsPage() {
  return (
    <DataPage<Statement[]> title="Statements" path="/api/statements" worksWithoutTransactions>
      {(statements) => <Statements statements={statements} />}
    </DataPage>
  );
}
