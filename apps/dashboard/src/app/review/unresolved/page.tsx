"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import { CreateRuleDialog, type CreateRuleMode } from "@/components/rules/create-rule-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { DownloadButton } from "@/components/ui/download-button";
import Pagination from "@/components/ui/pagination";
import ViewLink from "@/components/view-link";
import { formatCurrency } from "@/lib/currency";
import { count } from "@/lib/statements";
import { cn } from "@/lib/utils";
import { useView, viewHref } from "@/lib/view";

type Group = {
  description: string;
  count: number;
  spend: number;
  merchant: string | null;
  match: string | null; // text for a rule that covers all of it
  exact: string; // a pattern that finds only these
};
type Groups = { data: Group[]; total: number; page: number; pageSize: number; transactions: number; spend: number };

/** A rule for the group, or a correction if no rule can reach all of it. */
function ruleFor(group: Group, merchants: boolean): CreateRuleMode {
  if (!group.match && !merchants) {
    return { kind: "category-override", initial: { pattern: group.exact }, about: `“${group.description}” (${count(group.count, "transaction")})` };
  }
  return {
    kind: "merchant-rule",
    initial: { canonical_merchant: group.merchant ?? "" },
    from: { description: group.description, match: group.match, needsCategory: !merchants },
  };
}

export default function UnresolvedPage() {
  const searchParams = useSearchParams();
  const view = useView();
  const merchants = searchParams.get("what") === "merchants";
  const query = (page: number, what = merchants) => (
    new URLSearchParams({ ...(what ? { what: "merchants" } : {}), ...(page > 1 ? { page: String(page) } : {}) }).toString()
  );
  const url = (page: number, what = merchants) => `/review/unresolved?${query(page, what)}`;

  return (
    <DataPage<Groups> title="Review" path={`/api/review/unresolved/groups?${query(Number(searchParams.get("page")) || 1)}`}>
      {(groups) => (
        <div className="mx-auto max-w-5xl space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div role="group" aria-label="Show" className="inline-flex rounded-lg bg-muted p-[3px]">
              {([[false, "Without a category"], [true, "Merchants without a rule"]] as const).map(([value, label]) => (
                <ViewLink
                  key={label} href={url(1, value)} aria-current={merchants === value ? "true" : undefined}
                  className={cn(
                    "rounded-md px-2.5 py-1 text-sm font-medium focus-visible:outline-2 focus-visible:outline-ring",
                    merchants === value ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {label}
                </ViewLink>
              ))}
            </div>
            {groups.total > 0 && (
              <DownloadButton path={viewHref(`/api/review/unresolved/export${merchants ? "?what=merchants" : ""}`, view)} variant="outline">Download as CSV</DownloadButton>
            )}
          </div>
          {groups.total === 0 ? (
            <div className="rounded-lg border border-dashed p-8 text-center">
              <h2 className="font-medium">{merchants ? "Every merchant has a rule" : "Everything has a category"}</h2>
              <p className="mt-2 text-sm text-muted-foreground">There is nothing to do here.</p>
              <ViewLink href="/monthly" className={buttonVariants({ variant: "outline", className: "mt-4" })}>See your spending</ViewLink>
            </div>
          ) : (
            <>
              <p className="text-sm text-muted-foreground">
                {count(groups.transactions, "transaction")}, {formatCurrency(groups.spend)} in total.{" "}
                {merchants
                  ? "LedgerLift guessed the names of these merchants. A rule sets the name for good."
                  : "Create a rule once, and it also covers future statements."}
              </p>
              <ul className="divide-y rounded-lg border">
                {groups.data.map((group) => (
                  <li key={group.description} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 text-sm">
                    <div className="min-w-0 flex-1 basis-52">
                      <p className="break-words font-medium">{group.description}</p>
                      <p className="text-muted-foreground">
                        {count(group.count, "transaction")} · <span className="tabular-nums">{formatCurrency(group.spend)}</span>
                      </p>
                    </div>
                    <div className="flex gap-2">
                      <ViewLink href={`/transactions?${new URLSearchParams({ search: group.description })}`} className={buttonVariants({ variant: "ghost" })}>
                        View<span className="sr-only"> {group.description}</span>
                      </ViewLink>
                      <CreateRuleDialog
                        mode={ruleFor(group, merchants)}
                        trigger={<Button variant="outline">Create rule<span className="sr-only"> for {group.description}</span></Button>}
                      />
                    </div>
                  </li>
                ))}
              </ul>
              <Pagination page={groups.page} pageSize={groups.pageSize} total={groups.total} href={(page) => url(page)} />
            </>
          )}
        </div>
      )}
    </DataPage>
  );
}
