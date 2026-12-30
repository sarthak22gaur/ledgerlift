"use client";

import { useState } from "react";
import { ChevronDown, EllipsisVertical } from "lucide-react";
import { Balance } from "@/components/statements/balance";
import { ChangeAccountDialog, RemoveDialog } from "@/components/statements/statement-dialogs";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { postJson, refetchAll, useAccountLabels, useRefreshStatus } from "@/lib/api";
import { formatDate, formatDateRange } from "@/lib/date";
import type { Account } from "@/lib/schemas";
import { count, type Statement } from "@/lib/statements";

const fileName = (statement: Statement) => statement.relative_path.split("/").pop()!;

function period({ statement_start_date: start, statement_end_date: end }: Statement): string | null {
  if (!end) return null;
  return start ? formatDateRange(start, end) : `Until ${formatDate(end)}`;
}

type Notice = { text: string; failed?: boolean };

/** Every statement in the ledger, by account and with the newest first. */
export function StatementList({ statements, accounts }: { statements: Statement[]; accounts: Account[] }) {
  const status = useRefreshStatus();
  const accountLabel = useAccountLabels();
  const [dialog, setDialog] = useState<{ kind: "account" | "remove"; statement: Statement } | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [working, setWorking] = useState(false);
  const job = status.data?.job;
  const busy = working || !!job;

  const groups = new Map<string, Statement[]>();
  for (const statement of statements) {
    const key = `${statement.institution}/${statement.account_name}`;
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
  const readAll = () => run("Reading all files again…", async () => {
    const { lost } = await postJson<{ lost: string[] }>("/api/reprocess", {});
    if (!lost.length) return null; // the job's progress takes over
    return {
      text: `The original ${lost.length === 1 ? "file is" : "files are"} gone or changed, so ${lost.length === 1 ? "it" : "they"} can't be read again: ${lost.join(", ")}. Your earlier data is unchanged.`,
      failed: true,
    };
  });
  const lookForFiles = () => run("Looking for files…", async () => {
    const found = await postJson<{ waiting: number; imported: number; failed: number; removed: number }>("/api/scan", {});
    const parts = [
      found.waiting && `${count(found.waiting, "new file")} to check above`,
      found.imported && `${count(found.imported, "file")} imported`,
      found.failed && `${count(found.failed, "file")} couldn't be read`,
    ].filter(Boolean);
    const removed = found.removed ? ` ${count(found.removed, "file")} you removed earlier ${found.removed === 1 ? "was" : "were"} left out.` : "";
    return { text: (parts.length ? `Found: ${parts.join(", ")}.` : "No new files were found.") + removed, failed: found.failed > 0 };
  });

  const reading = job?.kind === "reprocess" && job.name ? `Reading ${job.done + 1} of ${job.total}: ${job.name}…` : null;

  return (
    <section aria-labelledby="statements-heading" className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <h2 id="statements-heading" className="text-base font-semibold">Your statements</h2>
        <DropdownMenu>
          <DropdownMenuTrigger render={<Button variant="outline" disabled={busy} />}>
            More<ChevronDown className="size-3.5 text-muted-foreground" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-auto">
            {statements.length > 0 && <DropdownMenuItem onClick={() => void readAll()}>Read all files again</DropdownMenuItem>}
            <DropdownMenuItem onClick={() => void lookForFiles()}>Look for files copied in by hand</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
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
      {[...groups].map(([key, files]) => (
        <details key={key} open className="rounded-lg border">
          <summary className="cursor-pointer px-4 py-3 text-sm font-medium">
            {label(key)} <span className="font-normal text-muted-foreground">· {count(files.length, "file")}</span>
          </summary>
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
                  <DropdownMenu>
                    <DropdownMenuTrigger render={<Button variant="ghost" size="icon" disabled={busy} aria-label={`Actions for ${label(key)}, ${title}`} />}>
                      <EllipsisVertical />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-auto">
                      <DropdownMenuItem onClick={() => setDialog({ kind: "account", statement })}>Change account</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => void readAgain(statement)}>Read this file again</DropdownMenuItem>
                      <DropdownMenuItem variant="destructive" onClick={() => setDialog({ kind: "remove", statement })}>Remove</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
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
