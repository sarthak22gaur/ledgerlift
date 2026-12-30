"use client";

import { useRef, useState } from "react";
import { mutate } from "swr";
import { LoaderCircle } from "lucide-react";
import { AccountChoice } from "@/components/statements/account-choice";
import { Balance } from "@/components/statements/balance";
import { PurchaseList, Questions } from "@/components/statements/questions";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import ViewLink from "@/components/view-link";
import { postJson, request, useApi, useRefreshStatus, useViewApi } from "@/lib/api";
import { formatDate, formatDateRange } from "@/lib/date";
import { ownerName, usePeople } from "@/lib/people";
import { count, countsText, progressText, sameQuestion, transactionsUrl, type ImportItem, type ImportState } from "@/lib/statements";
import { cn } from "@/lib/utils";
import { EVERYONE, isInView, useView } from "@/lib/view";

type Listing = { items: ImportItem[] };

const BADGES: Record<ImportState, { label: string; variant?: "secondary" | "outline" | "destructive" }> = {
  checking: { label: "Checking", variant: "outline" },
  ready: { label: "Ready" },
  needs_answer: { label: "Needs an answer", variant: "outline" },
  needs_account: { label: "Needs an account", variant: "outline" },
  duplicate: { label: "Already imported", variant: "secondary" },
  overlap: { label: "Dates already covered", variant: "secondary" },
  unsupported: { label: "Not supported", variant: "destructive" },
  unreadable: { label: "Can't be read", variant: "destructive" },
  kept_previous: { label: "Kept previous version", variant: "secondary" },
  imported: { label: "Imported", variant: "secondary" },
};

/** Nothing is left to decide about these. */
const FINISHED: ImportState[] = ["duplicate", "imported"];

type RowProps = {
  item: ImportItem;
  same: ImportItem[]; // others with the same question
  busy: boolean; // the app is working on something, so changes would have to wait
  current: boolean; // it is working on this file
  onChange: (item: ImportItem, change: object) => void;
  onRemove: (items: ImportItem[]) => void;
  onImport: (item: ImportItem) => void;
};

function ImportRow({ item, same, busy, current, onChange, onRemove, onImport }: RowProps) {
  const view = useView();
  const [choosing, setChoosing] = useState(false);
  const people = usePeople();
  const { state, account, counts, period } = item;
  const badge = BADGES[state];
  const remove = (label: string, variant: "outline" | "ghost" = "ghost") => (
    <Button variant={variant} disabled={busy} onClick={() => onRemove([item])}>{label}<span className="sr-only"> {item.name}</span></Button>
  );
  const again = <Button variant="outline" disabled={busy} onClick={() => onChange(item, { again: true })}>Try again</Button>;
  const canChange = !choosing && ["ready", "needs_answer", "overlap"].includes(state) && !!item.new_accounts;
  const changeAccount = canChange && (
    <Button variant="ghost" disabled={busy} onClick={() => setChoosing(true)}>Change account</Button>
  );

  return (
    <li className="space-y-3 rounded-lg border p-4" aria-busy={current}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-60">
          <p className="break-words font-medium">
            {account?.name ?? item.name}
            {account?.is_new && state !== "imported" && <span className="ml-2 text-xs font-normal text-muted-foreground">New account</span>}
          </p>
          {account && (
            <p className="truncate text-xs text-muted-foreground">
              {people.length > 1 && `${ownerName(people, account.ownerId)} · `}{item.name}
            </p>
          )}
        </div>
        <Badge variant={badge.variant}>
          {current && <LoaderCircle className="animate-spin" aria-hidden="true" />}
          {current && state === "ready" ? "Importing" : badge.label}
        </Badge>
      </div>

      {period && state !== "duplicate" && (
        <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
          <span>{period.start ? formatDateRange(period.start, period.end) : `Until ${formatDate(period.end)}`}</span>
          <span>{countsText(item)}</span>
          {state === "needs_account" && !!item.numbers?.length && <span>Account number ends in {item.numbers.join(" and ")}</span>}
          {["ready", "needs_answer"].includes(state) && !!item.new_numbers?.length && (
            <span className="font-medium text-foreground">Account number ends in {item.new_numbers.join(" and ")}, new for this account</span>
          )}
          {item.balance && <Balance balance={item.balance} />}
        </p>
      )}

      {item.by_number && account && people.length > 1 && (
        <p className="text-sm">
          Account number ••{item.by_number} {account.ownerId === null ? "is shared" : `belongs to ${ownerName(people, account.ownerId)}`}, so this file {state === "imported" ? "was added" : "goes"} there.
        </p>
      )}
      {item.changed && (
        <p className="text-sm">
          {item.alone
            ? "Imported without your other new files, this one adds something else. Please look at it again."
            : "Your ledger changed after this file was checked, so please look at it again."}
        </p>
      )}
      {state === "duplicate" && <p className="text-sm text-muted-foreground">You added this on {formatDate(item.added_on!)}.</p>}
      {state === "overlap" && <p className="text-sm">You already have a statement covering these dates.</p>}
      {state === "kept_previous" && <p className="text-sm">The new read failed. Your earlier data is unchanged.</p>}
      {item.message && <p className="text-sm">{item.message}</p>}
      {state === "ready" && !!counts?.missing && (
        <p className="text-sm text-muted-foreground">
          {count(counts.missing, "transaction")} in your ledger for these dates {counts.missing === 1 ? "isn't" : "aren't"} in this file. Nothing is removed.
        </p>
      )}
      {(state === "ready" || state === "imported") && !!item.matched?.length && (
        <details className="text-sm">
          <summary className="w-fit cursor-pointer text-muted-foreground hover:text-foreground">
            Show what is already in your ledger
          </summary>
          <div className="mt-2"><PurchaseList purchases={item.matched} /></div>
          {counts!.already > item.matched.length && <p className="mt-1 text-xs text-muted-foreground">These are the first {item.matched.length}.</p>}
        </details>
      )}

      {state === "needs_answer" && !choosing && (
        <>
          <p className="text-sm">
            {count(item.questions!.reduce((sum, question) => sum + question.pairs.length, 0), "transaction")} might already be in your ledger.
          </p>
          <Questions
            questions={item.questions!}
            sides={{ ledger: "In your ledger", file: "In this file" }}
            submitLabel="Continue"
            busy={busy}
            onAnswer={(answers) => onChange(item, { answers })}
          />
        </>
      )}

      {(state === "needs_account" || choosing) && item.new_accounts && (
        <AccountChoice
          accounts={item.accounts ?? []}
          newAccounts={item.new_accounts}
          current={account?.is_new ? undefined : account}
          submitLabel="Use this account"
          busy={busy}
          same={!choosing && same.length > 0 ? `the ${count(same.length, "other file")} like this` : undefined}
          onChoose={(chosen, sameForOthers) => {
            setChoosing(false);
            onChange(item, { account: chosen, ...(sameForOthers ? { same_for: same.map((other) => other.id) } : {}) });
          }}
          onCancel={choosing ? () => setChoosing(false) : undefined}
        />
      )}

      {!choosing && state !== "checking" && (
        <div className="flex flex-wrap gap-2">
          {state === "ready" && (
            <Button disabled={busy} onClick={() => onImport(item)}>
              {counts?.already ? "Add only new transactions" : "Import"}<span className="sr-only"> from {item.name}</span>
            </Button>
          )}
          {state === "overlap" && remove("Skip", "outline")}
          {state === "overlap" && (
            <Button variant="ghost" disabled={busy} onClick={() => onChange(item, { import_anyway: true })}>Import anyway</Button>
          )}
          {(state === "unreadable" || state === "kept_previous") && again}
          {state === "imported" && (
            <ViewLink href={transactionsUrl(account!, period)} view={isInView(account!.ownerId, view) ? view : EVERYONE} className={cn(buttonVariants({ variant: "outline" }))}>
              View<span className="sr-only"> transactions from {item.name}</span>
            </ViewLink>
          )}
          {changeAccount}
          {state !== "overlap" && remove([...FINISHED, "kept_previous"].includes(state) ? "Dismiss" : "Remove")}
        </div>
      )}
    </li>
  );
}

/** What an import did, and what to do next. */
function Results({ items }: { items: ImportItem[] }) {
  const uncategorized = useViewApi<{ count: number }>("/api/imports/uncategorized").data?.count ?? 0;
  const added = items.reduce((sum, item) => sum + (item.counts?.new ?? item.transactions ?? 0), 0);
  const balances = (matches: boolean | null) => items.filter((item) => item.balance?.matches === matches).length;
  const [matching, wrong, unknown] = [balances(true), balances(false), balances(null)];
  return (
    <div className="space-y-3 rounded-lg border bg-muted/50 p-4 text-sm">
      <h3 className="font-semibold">{count(items.length, "file")} imported, {count(added, "transaction")} added</h3>
      <ul className="space-y-1">
        {matching > 0 && <li>{wrong + unknown === 0 ? "All balances match." : `${count(matching, "statement")}: the balances match.`}</li>}
        {wrong > 0 && <li className="font-medium">{count(wrong, "statement")}: the balances don&apos;t add up, so something may be missing. See below.</li>}
        {unknown > 0 && <li>{count(unknown, "statement")}: the balances can&apos;t be checked.</li>}
        <li>
          {uncategorized > 0
            ? <>{count(uncategorized, "new transaction")} {uncategorized === 1 ? "has" : "have"} no category yet. <ViewLink href="/review/unresolved" className="underline underline-offset-4">Review {uncategorized === 1 ? "it" : "them"}</ViewLink></>
            : "Every new transaction has a category."}
        </li>
      </ul>
      <div className="flex flex-wrap gap-2">
        <ViewLink href="/monthly" className={buttonVariants()}>See your spending</ViewLink>
        <ViewLink href="/review/categorization" className={buttonVariants({ variant: "outline" })}>Check the categories</ViewLink>
      </div>
    </div>
  );
}

/** The files that are being added, with what each still needs. */
export function ImportList() {
  const status = useRefreshStatus().data;
  const job = status?.job;
  const { data } = useApi<Listing>("/api/imports", { refreshInterval: job ? 1000 : 0 });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const items = data?.items ?? [];
  if (!items.length) return null;

  const busy = saving || !!job;
  const ready = items.filter((item) => item.state === "ready");
  const imported = items.filter((item) => item.state === "imported");
  const finished = items.filter((item) => FINISHED.includes(item.state));

  async function run(work: () => Promise<Listing | void>) {
    setSaving(true);
    setError(null);
    try {
      const listing = await work();
      if (listing) await mutate("/api/imports", listing, { revalidate: false });
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work.");
      void mutate("/api/imports");
    } finally {
      setSaving(false);
      void mutate("/api/status");
    }
  }

  const path = (item: ImportItem) => `/api/imports/${item.id}`;
  const start = (query = "") => run(() => postJson<Listing>(`/api/imports/start${query}`, {}));
  const remove = (removed: ImportItem[]) => run(async () => {
    let listing: Listing | undefined;
    for (const item of removed) listing = await request<Listing>(path(item), { method: "DELETE" });
    heading.current?.focus(); // the button that had it is gone
    return listing;
  });

  return (
    <section aria-labelledby="files-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 id="files-heading" ref={heading} tabIndex={-1} className="text-base font-semibold outline-none">New files</h2>
          <p role="status" className="break-words text-sm text-muted-foreground">
            {progressText(items, job?.kind === "import", job?.name ? `${job.done + 1} of ${job.total}: ${job.name}` : null)}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {finished.length > 1 && <Button variant="outline" disabled={busy} onClick={() => remove(finished)}>Clear finished</Button>}
          {ready.length > 1 && <Button disabled={busy} onClick={() => start()}>Import {ready.length} files</Button>}
        </div>
      </div>
      {error && <p role="alert" className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      {imported.length > 0 && !busy && !ready.length && <Results items={imported} />}
      <ul className="space-y-3">
        {items.map((item) => (
          <ImportRow
            key={item.id}
            item={item}
            same={item.state === "needs_account" ? sameQuestion(item, items) : []}
            busy={busy}
            current={(item.state === "checking" || item.state === "ready") && job?.name === item.name}
            onChange={(changed, change) => void run(() => postJson<Listing>(path(changed), change, "PATCH"))}
            onRemove={(removed) => void remove(removed)}
            onImport={(chosen) => void start(`?id=${chosen.id}`)}
          />
        ))}
      </ul>
    </section>
  );
}
