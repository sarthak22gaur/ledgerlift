"use client";

import Link from "next/link";
import { Database, Unplug } from "lucide-react";
import AppShell from "@/components/layout/app-shell";
import { Button, buttonVariants } from "@/components/ui/button";
import { ApiError, refetchAll, useApi, useRefreshStatus, type FilterOptions } from "@/lib/api";

function LoadError({ error }: { error: ApiError }) {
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
      <Link href="/statements" className={buttonVariants({ className: "mt-4" })}>Add statements</Link>
    </div>
  );
}

type DataPageProps<T> = {
  title: string;
  /** Path of the API request that returns everything the page shows. */
  path: string;
  /** Set for pages that are useful before anything was imported. */
  worksWithoutTransactions?: boolean;
  children: (data: T, options: FilterOptions) => React.ReactNode;
};

/** A page that loads its data, or says that there is none or why it couldn't be loaded. */
export default function DataPage<T>({ title, path, worksWithoutTransactions, children }: DataPageProps<T>) {
  const page = useApi<T>(path);
  const options = useApi<FilterOptions>("/api/filter-options");
  const status = useRefreshStatus();
  const error = page.error ?? options.error ?? status.error;

  let content: React.ReactNode;
  if (error) content = <LoadError error={error} />;
  else if (page.data === undefined || options.data === undefined) {
    content = <p role="status" className="text-sm text-muted-foreground">Loading…</p>;
  } else if (options.data.institutions.length === 0 && !worksWithoutTransactions) content = <NoData />;
  else content = children(page.data, options.data);

  return <AppShell pageTitle={title}>{content}</AppShell>;
}
