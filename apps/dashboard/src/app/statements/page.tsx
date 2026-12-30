"use client";

import Link from "next/link";
import DataPage from "@/components/layout/data-page";
import { AccountsEditor, type AccountsData } from "@/components/statements/accounts-editor";
import { AddFiles } from "@/components/statements/add-files";
import { ImportList } from "@/components/statements/import-list";
import { StatementList } from "@/components/statements/statement-list";
import { buttonVariants } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useApi } from "@/lib/api";
import { count, type Repeats, type Statement } from "@/lib/statements";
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

function StatementsTab({ statements }: { statements: Statement[] }) {
  const accounts = useApi<AccountsData>("/api/rules/accounts").data;
  return (
    <div className="space-y-6">
      <AddFiles kinds={accounts?.kinds.map((kind) => kind.label) ?? []} />
      <RepeatsNotice />
      <ImportList />
      <StatementList statements={statements} accounts={accounts?.accounts ?? []} />
    </div>
  );
}

function AccountsTab() {
  const { data, error } = useApi<AccountsData>("/api/rules/accounts");
  if (error) return <p role="alert" className="text-sm text-destructive">{error.message}</p>;
  return data ? <AccountsEditor {...data} /> : <p role="status" className="text-sm text-muted-foreground">Loading…</p>;
}

export default function StatementsPage() {
  return (
    <DataPage<Statement[]> title="Statements" path="/api/statements" worksWithoutTransactions>
      {(statements) => (
        <Tabs defaultValue="statements" className="mx-auto max-w-5xl">
          <TabsList>
            <TabsTrigger value="statements">Statements</TabsTrigger>
            <TabsTrigger value="accounts">Accounts</TabsTrigger>
          </TabsList>
          <TabsContent value="statements" className="mt-4" keepMounted><StatementsTab statements={statements} /></TabsContent>
          <TabsContent value="accounts" className="mt-4"><AccountsTab /></TabsContent>
        </Tabs>
      )}
    </DataPage>
  );
}
