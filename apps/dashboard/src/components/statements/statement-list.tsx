"use client";

import { useState } from "react";
import { EllipsisVertical } from "lucide-react";
import { Balance } from "@/components/statements/balance";
import { MonthGrid } from "@/components/statements/month-grid";
import { ChangeAccountDialog, RemoveDialog } from "@/components/statements/statement-dialogs";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { postJson, refetchAll, useAccountLabels, useIsSample, useRefreshStatus } from "@/lib/api";
import { formatDate, formatDateRange } from "@/lib/date";
import type { Account } from "@/lib/schemas";
import { count, type Coverage, type Statement } from "@/lib/statements";

const fileName = (statement: Statement) => statement.relative_path.split("/").pop()!;

function period({ statement_start_date: start, statement_end_date: end }: Statement): string | null {
  if (!end) return null;
  return start ? formatDateRange(start, end) : `Until ${formatDate(end)}`;
}

const accountKey = (item: { institution: string; account_name: string }) => `${item.institution}/${item.account_name}`;
const hasProblem = (statement: Statement) => !!statement.parse_error || statement.balance_check?.matches === false;

type Notice = { text: string; failed?: boolean };
type Choice = [value: string, label: string];

function filter(name: string, value: string, onChange: (value: string) => void, choices: Choice[]) {
  return (
    <Select key={name} value={value} onValueChange={(next) => onChange(next ?? "")}>
      <SelectTrigger aria-label={name}><SelectValue>{(current: string) => choices.find(([key]) => key === current)?.[1]}</SelectValue></SelectTrigger>
      <SelectContent align="end" alignItemWithTrigger={false} className="w-auto">
        {choices.map(([key, text]) => <SelectItem key={key} value={key}>{text}</SelectItem>)}
      </SelectContent>
    </Select>
  );
}

type StatementListProps = {
  statements: Statement[];
  accounts: Account[];
  coverage?: Coverage[];
  onlyProblems?: boolean; // at first
};

/** Every statement in the ledger, by account and with the newest first. */
export function StatementList({ statements, accounts, coverage = [], onlyProblems = false }: StatementListProps) {
  const status = useRefreshStatus();
  const accountLabel = useAccountLabels();
  const [dialog, setDialog] = useState<{ kind: "account" | "remove"; statement: Statement } | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [working, setWorking] = useState(false);
  const [account, setAccount] = useState("");
  const [year, setYear] = useState("");
  const [problems, setProblems] = useState(onlyProblems);
  const sample = useIsSample();
  const job = status.data?.job;
  const busy = working || !!job;

  const allAccounts = [...new Set(statements.map(accountKey))];
  const yearOf = (statement: Statement) => statement.statement_end_date?.slice(0, 4);
  const years = [...new Set(statements.map(yearOf))].filter((value) => value !== undefined).sort().reverse();
  const hasProblems = statements.some(hasProblem);
  const shown = statements.filter((statement) => (
    (!account || accountKey(statement) === account) && (!year || yearOf(statement) === year) && (!problems || hasProblem(statement))
  ));
  const groups = new Map<string, Statement[]>();
  for (const statement of shown) {
    const key = accountKey(statement);
    groups.set(key, [statement, ...(groups.get(key) ?? [])]); // they come oldest first
  }
  const label = (key: string) => accounts.find((account) => account.id === key)?.display_name ?? accountLabel(key);

  async function run(started: string, work: () => Promise<Notice | null>) {
    setWorking(true);
    setNotice({ text: started });
    void status.mutate();
    try {
      setNotice(await work());
    } catch (e) {
      setNotice({ text: e instanceof Error ? e.message : "That didn't work.", failed: true });
    } finally {
      setWorking(false);
      void refetchAll();
    }
  }

  const readAgain = (statement: Statement) => run(`Reading ${fileName(statement)} again…`, async () => {
    const { problem } = await postJson<{ problem: string | null }>(`/api/statements/${statement.file_hash}/reprocess`, {});
    return problem
      ? { text: `${fileName(statement)}: ${problem}`, failed: true }
      : { text: `${fileName(statement)} was read again.` };
  });
  const wrongDates = statements.filter((statement) => statement.wrong_dates);
  const correctDates = () => run("Reading these files again…", async () => {
    const problems: string[] = [];
    for (const statement of wrongDates) {
      try {
        const { problem } = await postJson<{ problem: string | null }>(`/api/statements/${statement.file_hash}/reprocess`, {});
        if (problem) problems.push(`${fileName(statement)}: ${problem}`);
      } catch (e) {
        problems.push(`${fileName(statement)}: ${e instanceof Error ? e.message : "It couldn't be read."}`);
      }
    }
    return problems.length ? { text: problems.join(" "), failed: true } : { text: "The dates are correct now." };
  });
  const reading = job?.kind === "reprocess" && job.name ? `Reading ${job.done + 1} of ${job.total}: ${job.name}…` : null;

  return (
    <section aria-labelledby="statements-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="statements-heading" className="text-base font-semibold">
          Your statements {statements.length > 0 && <span className="text-sm font-normal text-muted-foreground">· {count(statements.length, "file")}</span>}
        </h2>
        {(years.length > 1 || allAccounts.length > 1 || hasProblems) && (
          <div className="flex flex-wrap gap-2">
            {filter("Account", account, setAccount, [["", "All accounts"], ...allAccounts.map((key): Choice => [key, label(key)])])}
            {filter("Year", year, setYear, [["", "All years"], ...years.map((value): Choice => [value, value])])}
            {(hasProblems || problems) && filter("Show", problems ? "problems" : "", (value) => setProblems(!!value), [["", "All files"], ["problems", "With problems"]])}
          </div>
        )}
      </div>
      <p role="status" className={notice?.failed && !reading ? "break-words text-sm text-destructive" : "break-words text-sm text-muted-foreground"}>
        {reading ?? notice?.text}
      </p>
      {wrongDates.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-muted/50 p-4 text-sm">
          <p className="min-w-0 flex-1 basis-60 break-words">
            An earlier version can have saved some dates in {wrongDates.length === 1 ? "this file" : "these files"} with the wrong year. Read{" "}
            {wrongDates.length === 1 ? "it" : "them"} again to correct them: {wrongDates.map(fileName).join(", ")}
          </p>
          <Button variant="outline" disabled={busy} onClick={() => void correctDates()}>Read again</Button>
        </div>
      )}
      {statements.length === 0 && (
        <p className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          No statements yet. The ones you import are listed here.
        </p>
      )}
      {statements.length > 0 && shown.length === 0 && (
        <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          <p>{problems && !account && !year ? "No statement has a problem." : "No statement fits this choice."}</p>
          <Button variant="outline" className="mt-3" onClick={() => { setAccount(""); setYear(""); setProblems(false); }}>Show all</Button>
        </div>
      )}
      {[...groups].map(([key, files]) => (
        <details key={key} open className="rounded-lg border">
          <summary className="cursor-pointer px-4 py-3 text-sm font-medium">
            {label(key)} <span className="font-normal text-muted-foreground">· {count(files.length, "file")}</span>
          </summary>
          {coverage.filter((item) => accountKey(item) === key).map((item) => <div key={key} className="border-t"><MonthGrid coverage={item} /></div>)}
          <ul className="divide-y border-t">
            {files.map((statement) => {
              const title = period(statement) ?? fileName(statement);
              return (
                <li key={statement.file_hash} className="flex items-center gap-3 px-4 py-2.5 text-sm">
                  <div className="grid min-w-0 flex-1 gap-x-4 gap-y-0.5 sm:grid-cols-[2fr_1fr_2fr] sm:items-center">
                    <div className="min-w-0">
                      <p className="break-words">{title}</p>
                      {period(statement) && <p className="truncate text-xs text-muted-foreground" title={fileName(statement)}>{fileName(statement)}</p>}
                    </div>
                    <p className="tabular-nums text-muted-foreground">{count(statement.transaction_count, "transaction")}</p>
                    <div className="text-muted-foreground">
                      {statement.balance_check && <Balance balance={statement.balance_check} />}
                      {statement.parse_error && (
                        <p className="break-words text-xs text-destructive">
                          {statement.statement_id && "The new read failed. Your earlier data is unchanged. "}{statement.parse_error}
                        </p>
                      )}
                    </div>
                  </div>
                  {!sample && <DropdownMenu>
                    <DropdownMenuTrigger render={<Button variant="ghost" size="icon" disabled={busy} aria-label={`Actions for ${label(key)}, ${title}`} />}>
                      <EllipsisVertical />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-auto">
                      <DropdownMenuItem onClick={() => setDialog({ kind: "account", statement })}>Change account</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => void readAgain(statement)}>Read this file again</DropdownMenuItem>
                      <DropdownMenuItem variant="destructive" onClick={() => setDialog({ kind: "remove", statement })}>Remove</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>}
                </li>
              );
            })}
          </ul>
        </details>
      ))}
      {dialog?.kind === "account" && (
        <ChangeAccountDialog
          statement={dialog.statement} accounts={accounts}
          title={period(dialog.statement) ?? fileName(dialog.statement)} onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === "remove" && (
        <RemoveDialog
          statement={dialog.statement}
          title={`${label(`${dialog.statement.institution}/${dialog.statement.account_name}`)}, ${period(dialog.statement) ?? fileName(dialog.statement)}`}
          onClose={() => setDialog(null)}
        />
      )}
    </section>
  );
}
