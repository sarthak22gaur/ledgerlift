"use client";

import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAccountLabels, useApi, useReviewCounts } from "@/lib/api";
import { monthRanges } from "@/lib/months";
import { count, type Coverage, type Repeats, type Statement } from "@/lib/statements";

const SHOWN_RANGES = 3;
const SHOWN_ACCOUNTS = 5;
const link = "underline underline-offset-4 hover:text-foreground";

function Loading() {
  return <p role="status" className="text-sm text-muted-foreground">Loading…</p>;
}

/** Statements that the bank should have by now. */
export function WhatsMissing() {
  const accountLabel = useAccountLabels();
  const { data, error } = useApi<Coverage[]>("/api/coverage");
  const missing = (data ?? []).filter((account) => account.missing_months.length > 0);
  const row = (account: Coverage) => {
    const ranges = monthRanges(account.missing_months);
    return (
      <li key={`${account.institution}/${account.account_name}`}>
        <span className="font-medium">{accountLabel(`${account.institution}/${account.account_name}`)}:</span>{" "}
        {ranges.slice(0, SHOWN_RANGES).join(", ")}
        {ranges.length > SHOWN_RANGES && `, and ${ranges.length - SHOWN_RANGES} earlier`}
      </li>
    );
  };

  return (
    <Card>
      <CardHeader><CardTitle><h2>What&apos;s missing</h2></CardTitle></CardHeader>
      <CardContent className="space-y-3">
        {error ? <p role="alert" className="text-destructive">{error.message}</p> : !data ? <Loading /> : !missing.length ? (
          <p className="text-muted-foreground">Nothing. You have every statement that should be out by now.</p>
        ) : (
          <>
            <ul className="space-y-1.5">{missing.slice(0, SHOWN_ACCOUNTS).map(row)}</ul>
            {missing.length > SHOWN_ACCOUNTS && (
              <details>
                <summary className="w-fit cursor-pointer text-muted-foreground hover:text-foreground">{missing.length - SHOWN_ACCOUNTS} more</summary>
                <ul className="mt-1.5 space-y-1.5">{missing.slice(SHOWN_ACCOUNTS).map(row)}</ul>
              </details>
            )}
            <p className="text-xs text-muted-foreground">
              Closed one of these? Set its closing date under <Link href="/accounts" className={link}>Accounts</Link>.
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** Everything that may make the numbers wrong, with where to settle it. */
export function NeedsAttention() {
  const statements = useApi<Statement[]>("/api/statements");
  const repeats = useApi<{ accounts: Repeats[] }>("/api/statements/overlaps");
  const counts = useReviewCounts();
  const error = statements.error ?? repeats.error;
  const files = statements.data ?? [];
  const number = (test: (statement: Statement) => boolean) => files.filter(test).length;
  const unreadable = number((statement) => !!statement.parse_error);
  const unbalanced = number((statement) => statement.balance_check?.matches === false);
  const wrongDates = number((statement) => statement.wrong_dates);
  const overlapping = repeats.data?.accounts.length ?? 0;

  const items = [
    { n: unreadable, text: `${count(unreadable, "statement")} couldn't be read`, href: "/statements?show=problems" },
    { n: unbalanced, text: `${count(unbalanced, "statement")} where the balances don't add up`, href: "/statements?show=problems" },
    { n: wrongDates, text: `${count(wrongDates, "statement")} that may have wrong dates`, href: "/statements" },
    { n: overlapping, text: "Some files cover the same days", href: "/statements/overlaps" },
    { n: counts?.unresolved ?? 0, text: `${count(counts?.unresolved ?? 0, "transaction")} without a category`, href: "/review/unresolved" },
  ].filter((item) => item.n > 0);

  return (
    <Card>
      <CardHeader><CardTitle><h2>Needs attention</h2></CardTitle></CardHeader>
      <CardContent>
        {error ? <p role="alert" className="text-destructive">{error.message}</p> : !statements.data || !repeats.data || !counts ? <Loading /> : !items.length ? (
          <p className="text-muted-foreground">Nothing. Everything adds up.</p>
        ) : (
          <ul className="-mx-2 space-y-0.5">
            {items.map((item) => (
              <li key={item.text}>
                <Link href={item.href} className="flex items-center justify-between gap-3 rounded-md px-2 py-1 hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring">
                  {item.text}<ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
