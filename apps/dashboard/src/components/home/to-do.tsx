"use client";

import { ArrowRight } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import ViewLink from "@/components/view-link";
import { useReviewCounts, useViewApi } from "@/lib/api";
import { monthRanges } from "@/lib/months";
import { groupByOwner, usePeople } from "@/lib/people";
import { useView } from "@/lib/view";
import { count, type Coverage, type Statement } from "@/lib/statements";

const SHOWN_RANGES = 3;
const SHOWN_ACCOUNTS = 5;
const link = "underline underline-offset-4 hover:text-foreground";

function Loading() {
  return <p role="status" className="text-sm text-muted-foreground">Loading…</p>;
}

/** Statements that the bank should have by now. */
export function WhatsMissing() {
  const { data, error } = useViewApi<Coverage[]>("/api/coverage");
  const people = usePeople();
  const everyone = useView().person === null;
  const several = people.length > 1 && everyone;
  const incomplete = (data ?? []).filter((coverage) => coverage.missing_months.length > 0);
  const owners = (coverages: Coverage[]) => groupByOwner(people, coverages, ({ account }) => account.ownerId);
  const missing = several ? owners(incomplete).flatMap((group) => group.items) : incomplete;
  const row = ({ account, missing_months }: Coverage) => {
    const ranges = monthRanges(missing_months);
    return (
      <li key={account.id}>
        <span className="font-medium">{account.name}:</span>{" "}
        {ranges.slice(0, SHOWN_RANGES).join(", ")}
        {ranges.length > SHOWN_RANGES && `, and ${ranges.length - SHOWN_RANGES} earlier`}
      </li>
    );
  };

  const list = (coverages: Coverage[]) => several ? (
    <div className="space-y-3">
      {owners(coverages).map((group) => (
        <div key={group.owner} className="space-y-1.5">
          <h3 className="text-xs font-medium text-muted-foreground">{group.name}</h3>
          <ul className="space-y-1.5">{group.items.map(row)}</ul>
        </div>
      ))}
    </div>
  ) : <ul className="space-y-1.5">{coverages.map(row)}</ul>;

  return (
    <Card>
      <CardHeader><CardTitle><h2>What&apos;s missing</h2></CardTitle></CardHeader>
      <CardContent className="space-y-3">
        {error ? <p role="alert" className="text-destructive">{error.message}</p> : !data ? <Loading /> : !missing.length ? (
          <p className="text-muted-foreground">Nothing. You have every statement that should be out by now.</p>
        ) : (
          <>
            {list(missing.slice(0, SHOWN_ACCOUNTS))}
            {missing.length > SHOWN_ACCOUNTS && (
              <details>
                <summary className="w-fit cursor-pointer text-muted-foreground hover:text-foreground">{missing.length - SHOWN_ACCOUNTS} more</summary>
                <div className="mt-1.5">{list(missing.slice(SHOWN_ACCOUNTS))}</div>
              </details>
            )}
            <p className="text-xs text-muted-foreground">
              Closed one of these? Set its closing date under <ViewLink href="/accounts" className={link}>Accounts</ViewLink>.
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** Everything that may make the numbers wrong, with where to settle it. */
export function NeedsAttention() {
  const statements = useViewApi<Statement[]>("/api/statements");
  const counts = useReviewCounts();
  const files = statements.data ?? [];
  const possible = counts?.possibleTransfers ?? 0;
  const number = (test: (statement: Statement) => boolean) => files.filter(test).length;
  const unreadable = number((statement) => !!statement.parse_error);
  const unbalanced = number((statement) => statement.balance_check?.matches === false);

  const items = [
    { n: unreadable, text: `${count(unreadable, "statement")} couldn't be read`, href: "/statements?show=problems" },
    { n: unbalanced, text: `${count(unbalanced, "statement")} where the balances don't add up`, href: "/statements?show=problems" },
    { n: counts?.unresolved ?? 0, text: `${count(counts?.unresolved ?? 0, "transaction")} without a category`, href: "/review/unresolved" },
    { n: possible, text: `${count(possible, "possible transfer")} between you to confirm`, href: "/review/transfers" },
  ].filter((item) => item.n > 0);

  return (
    <Card>
      <CardHeader><CardTitle><h2>Needs attention</h2></CardTitle></CardHeader>
      <CardContent>
        {statements.error ? <p role="alert" className="text-destructive">{statements.error.message}</p> : !statements.data || !counts ? <Loading /> : !items.length ? (
          <p className="text-muted-foreground">Nothing. Everything adds up.</p>
        ) : (
          <ul className="-mx-2 space-y-0.5">
            {items.map((item) => (
              <li key={item.text}>
                <ViewLink href={item.href} className="flex items-center justify-between gap-3 rounded-md px-2 py-1 hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring">
                  {item.text}<ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                </ViewLink>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
