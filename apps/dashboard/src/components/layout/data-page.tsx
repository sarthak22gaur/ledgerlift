"use client";

import { Fragment } from "react";
import { usePathname } from "next/navigation";
import { Database, Unplug } from "lucide-react";
import AppShell from "@/components/layout/app-shell";
import { Button, buttonVariants } from "@/components/ui/button";
import ViewLink from "@/components/view-link";
import { ApiError, refetchAll, useApiFor, useRefreshStatus, type FilterOptions } from "@/lib/api";
import { usePeople } from "@/lib/people";
import { EVERYONE, useView, viewHref, viewName } from "@/lib/view";

function LoadError({ error }: { error: ApiError }) {
  const pathname = usePathname();
  if (error.code === "unknown_person") {
    return (
      <div role="alert" className="flex flex-col items-center rounded-lg border border-dashed p-12 text-center">
        <h2 className="text-lg font-semibold">That person is no longer in this ledger</h2>
        <ViewLink href={pathname} view={EVERYONE} className={buttonVariants({ className: "mt-4" })}>Show everyone</ViewLink>
      </div>
    );
  }
  return (
    <div role="alert" className="flex flex-col items-center rounded-lg border border-destructive/30 bg-destructive/5 p-12 text-center">
      <Unplug className="mb-3 size-6 text-muted-foreground" />
      {error.notRunning ? (
        <>
          <h2 className="text-lg font-semibold">LedgerLift isn&apos;t running</h2>
          <p className="mt-2 text-sm text-muted-foreground">
            Open Terminal and run <code className="rounded bg-muted px-1.5 py-0.5 font-mono">ledgerlift</code>.
          </p>
        </>
      ) : (
        <>
          <h2 className="text-lg font-semibold">This page couldn&apos;t be loaded</h2>
          <p className="mt-2 text-sm text-muted-foreground">Your data was not changed. {error.message}</p>
        </>
      )}
      <Button variant="outline" className="mt-4" onClick={() => void refetchAll()}>Try again</Button>
    </div>
  );
}

function NoData() {
  return (
    <div className="flex flex-col items-center rounded-lg border border-dashed p-12 text-center">
      <Database className="mb-3 size-6 text-muted-foreground" />
      <h2 className="text-lg font-semibold">No data yet</h2>
      <p className="mt-2 max-w-md text-sm text-muted-foreground">
        Your transactions appear here once you have added your bank statements.
      </p>
      <ViewLink href="/statements" className={buttonVariants({ className: "mt-4" })}>Add statements</ViewLink>
    </div>
  );
}

/** For someone in a ledger with data who has no transactions so far. */
export function NothingYet() {
  const people = usePeople();
  const { person } = useView();
  return (
    <div className="flex flex-col items-center rounded-lg border border-dashed p-12 text-center">
      <Database className="mb-3 size-6 text-muted-foreground" />
      <h2 className="text-lg font-semibold">
        {person === "shared" ? "Nothing shared yet" : `Nothing for ${viewName(people, { person, shared: false })} yet`}
      </h2>
      <p className="mt-2 max-w-md text-sm text-muted-foreground">Transactions appear here once their statements are added.</p>
      <ViewLink href="/statements" className={buttonVariants({ className: "mt-4" })}>Add statements</ViewLink>
    </div>
  );
}

type DataPageProps<T> = {
  title: string;
  /** Path of the API request that returns everything the page shows. */
  path: string;
  /** Set for pages that are useful before anything was imported. */
  worksWithoutTransactions?: boolean;
  /** Set for pages that are the same whoever's numbers were chosen. */
  household?: boolean;
  children: (data: T, options: FilterOptions) => React.ReactNode;
};

/** A page that loads its data, or says that there is none or why it couldn't be loaded. */
export default function DataPage<T>({ title, path, worksWithoutTransactions, household, children }: DataPageProps<T>) {
  const chosen = useView();
  const view = household ? EVERYONE : chosen;
  const page = useApiFor<T>(path, view);
  const options = useApiFor<FilterOptions>("/api/filter-options", view);
  const status = useRefreshStatus();
  const error = page.error ?? options.error ?? status.error;

  let content: React.ReactNode;
  if (error) content = <LoadError error={error} />;
  else if (page.data === undefined || options.data === undefined) {
    content = <p role="status" className="text-sm text-muted-foreground">Loading…</p>;
  } else if (options.data.isEmpty && !worksWithoutTransactions) content = <NoData />;
  else if (options.data.institutions.length === 0 && !worksWithoutTransactions) content = <NothingYet />;
  // What was typed or chosen on the page doesn't carry over to someone else.
  else content = <Fragment key={viewHref("", view)}>{children(page.data, options.data)}</Fragment>;

  return <AppShell pageTitle={title}>{content}</AppShell>;
}
