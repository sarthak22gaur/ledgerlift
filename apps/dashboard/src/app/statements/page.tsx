"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import type { AccountsData } from "@/components/statements/accounts-editor";
import { AddFiles } from "@/components/statements/add-files";
import { ImportList } from "@/components/statements/import-list";
import { StatementList } from "@/components/statements/statement-list";
import { useApi, useIsSample, useViewApi } from "@/lib/api";
import type { Coverage, Statement } from "@/lib/statements";

function Statements({ statements }: { statements: Statement[] }) {
  const accounts = useApi<AccountsData>("/api/rules/accounts").data;
  const coverage = useViewApi<Coverage[]>("/api/coverage").data;
  const onlyProblems = useSearchParams().get("show") === "problems";
  const sample = useIsSample();
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {!sample && <><AddFiles kinds={accounts?.kinds.map((kind) => kind.label)} /><ImportList /></>}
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
