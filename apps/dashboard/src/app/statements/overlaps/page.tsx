"use client";

import { useState } from "react";
import Link from "next/link";
import DataPage from "@/components/layout/data-page";
import { PurchaseList, Questions } from "@/components/statements/questions";
import { Button, buttonVariants } from "@/components/ui/button";
import { postJson, refetchAll, request, useAccountLabels } from "@/lib/api";
import { count, type Answers, type Repeats } from "@/lib/statements";
import { cn } from "@/lib/utils";

type Overlaps = { accounts: Repeats[] };

function OverlapCheck({ found }: { found: Repeats[] }) {
  const accountLabel = useAccountLabels();
  const [accounts, setAccounts] = useState(found);
  const [answers, setAnswers] = useState<Answers>({});
  const [fixed, setFixed] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const questions = accounts.flatMap((account) => account.questions);
  const repeated = accounts.some((account) => account.repeated.length > 0);

  async function merge(given: Answers) {
    const all = { ...answers, ...given };
    setBusy(true);
    setError(null);
    try {
      // Answering one question can lead to another, for example about which category to keep.
      const result = await postJson<Overlaps>("/api/statements/overlaps", { answers: all });
      // An account with questions left was not changed yet.
      const done = result.accounts.filter((account) => !account.questions.length);
      setFixed((n) => n + done.reduce((sum, account) => sum + account.repeated.length, 0));
      setAccounts([
        ...result.accounts.filter((account) => account.questions.length),
        ...done.filter((account) => account.unlinked.length).map((account) => ({ ...account, repeated: [] })),
      ]);
      setAnswers(all);
      void refetchAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work. Nothing was changed.");
    } finally {
      setBusy(false);
    }
  }

  async function readAgain(files: Repeats["unlinked"]) {
    setBusy(true);
    setError(null);
    const problems: string[] = [];
    for (const file of files) {
      try {
        const { problem } = await postJson<{ problem: string | null }>(`/api/statements/${file.id}/reprocess`, {});
        if (problem) problems.push(`${file.name}: ${problem}`);
      } catch (e) {
        problems.push(`${file.name}: ${e instanceof Error ? e.message : "It couldn't be read."}`);
      }
    }
    try {
      setAccounts((await request<Overlaps>("/api/statements/overlaps")).accounts);
    } catch (e) {
      problems.push(e instanceof Error ? e.message : "The check didn't work.");
    }
    setError(problems.join(" ") || null);
    setBusy(false);
    void refetchAll();
  }

  const back = <Link href="/statements" className={cn(buttonVariants({ variant: "outline" }))}>Back to statements</Link>;
  if (!accounts.length) {
    return (
      <div role="status" className="space-y-4 rounded-lg border border-dashed p-8 text-center">
        <p className="font-medium">{fixed ? `Done. ${count(fixed, "purchase")} ${fixed === 1 ? "is" : "are"} no longer counted twice.` : "Nothing is counted twice."}</p>
        {back}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <p className="text-sm text-muted-foreground">
        These files cover some of the same days, so some purchases are in your ledger twice. LedgerLift can count each one once.
        Your own categories and the files themselves are kept.
      </p>
      {accounts.map((account) => (
        <section key={`${account.institution}/${account.account}`} className="space-y-3 rounded-lg border p-4">
          <h2 className="font-semibold">{accountLabel(`${account.institution}/${account.account}`)}</h2>
          {account.repeated.length > 0 && (
            <details className="text-sm" open={account.repeated.length <= 10}>
              <summary className="cursor-pointer">{count(account.repeated.length, "purchase")} counted twice</summary>
              <div className="mt-2"><PurchaseList purchases={account.repeated} /></div>
            </details>
          )}
          {account.questions.length > 0 && (
            <p className="text-sm">{count(account.questions.length, "question")} below {account.questions.length === 1 ? "needs" : "need"} your answer.</p>
          )}
          {account.unlinked.length > 0 && (
            <div className="space-y-2 text-sm">
              <p className="break-words">
                {account.unlinked.length === 1 ? "This file has" : "These files have"} to be read again before LedgerLift can
                compare {account.unlinked.length === 1 ? "it" : "them"}: {account.unlinked.map((file) => file.name).join(", ")}
              </p>
              <Button variant="outline" disabled={busy} onClick={() => void readAgain(account.unlinked)}>Read again</Button>
            </div>
          )}
        </section>
      ))}
      {error && <p role="alert" className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      {questions.length ? (
        <Questions
          key={questions.map((question) => question.id).join()}
          questions={questions}
          sides={{ ledger: "From an earlier file", file: "From a later file" }}
          submitLabel="Count each purchase once"
          busy={busy}
          onAnswer={(given) => void merge(given)}
        />
      ) : (
        repeated && <Button disabled={busy} onClick={() => void merge({})}>Count each purchase once</Button>
      )}
    </div>
  );
}

export default function OverlapsPage() {
  return (
    <DataPage<Overlaps> title="Statements" path="/api/statements/overlaps" worksWithoutTransactions>
      {({ accounts }) => <div className="mx-auto max-w-3xl space-y-4"><h2 className="text-lg font-semibold">Files that cover the same days</h2><OverlapCheck found={accounts} /></div>}
    </DataPage>
  );
}
