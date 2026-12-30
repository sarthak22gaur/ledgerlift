"use client";

import { useState } from "react";
import DataPage from "@/components/layout/data-page";
import { ErrorText, Panel } from "@/components/settings/panel";
import { Button } from "@/components/ui/button";
import { DownloadButton } from "@/components/ui/download-button";
import ViewLink from "@/components/view-link";
import { postJson, refetchAll, useIsSample, useRefreshStatus } from "@/lib/api";
import type { AppInfo } from "@/lib/app";
import { usePeople } from "@/lib/people";
import { count } from "@/lib/statements";
import { useView, viewAccounts, viewHref } from "@/lib/view";

function Export() {
  const [net, setNet] = useState(true);
  const people = usePeople();
  const view = useView();
  const whose = view.person === null ? "" : ` in ${viewAccounts(people, view)}`;
  const href = (format: string) => viewHref(`/api/export?format=${format}${net ? "&net=1" : ""}`, view);
  return (
    <Panel title="Export transactions" description={`Save all transactions${whose} as a file for a spreadsheet or another program.`}>
      <label className="flex w-fit cursor-pointer items-center gap-2 text-sm">
        <input type="checkbox" className="size-4 accent-primary" checked={net} onChange={(event) => setNet(event.target.checked)} />
        {view.person === null ? "Leave out transfers between my accounts" : `Leave out transfers between ${viewAccounts(people, view)}`}
      </label>
      <div className="flex flex-wrap gap-2">
        <DownloadButton path={href("csv")}>Export for spreadsheets (CSV)</DownloadButton>
        <DownloadButton path={href("json")} variant="outline">Export for other programs (JSON)</DownloadButton>
      </div>
    </Panel>
  );
}

type Found = { waiting: number; imported: number; failed: number; removed: number };

function describe(found: Found): string {
  const parts = [
    found.waiting && `${count(found.waiting, "new file")} to check`,
    found.imported && `${count(found.imported, "file")} imported`,
    found.failed && `${count(found.failed, "file")} couldn't be read`,
  ].filter(Boolean);
  const removed = found.removed ? ` ${count(found.removed, "file")} you removed earlier ${found.removed === 1 ? "was" : "were"} left out.` : "";
  return (parts.length ? `Found: ${parts.join(", ")}.` : "No new files were found.") + removed;
}

/** Work on all files at once, which is rarely needed. */
function Files({ folder }: { folder: string }) {
  const status = useRefreshStatus();
  const [working, setWorking] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [found, setFound] = useState(false);
  const job = status.data?.job;
  const busy = working || !!job;
  const reading = job?.kind === "reprocess" && job.name ? `Reading ${job.done + 1} of ${job.total}: ${job.name}…` : null;

  async function run(started: string, work: () => Promise<string>) {
    setWorking(true);
    setFound(false);
    setError(null);
    setNotice(started);
    try {
      setNotice(await work());
    } catch (e) {
      setNotice(null);
      setError(e instanceof Error ? e.message : "That didn't work.");
    } finally {
      setWorking(false);
      void refetchAll();
    }
  }

  const check = () => run("Looking for files…", async () => {
    const result = await postJson<Found>("/api/scan", {});
    setFound(result.waiting + result.failed > 0);
    return describe(result);
  });
  const readAll = () => run("Reading all statements again…", async () => {
    const { lost } = await postJson<{ lost: string[] }>("/api/reprocess", {});
    if (lost.length) {
      setError(`The original ${lost.length === 1 ? "file is" : "files are"} gone or changed, so ${lost.length === 1 ? "it" : "they"} can't be read again: ${lost.join(", ")}. Your earlier data is unchanged.`);
    }
    return "All statements are read again. You can keep using LedgerLift meanwhile.";
  });

  return (
    <Panel title="Statement files" description="You only need these after copying files by hand or updating LedgerLift.">
      <div className="space-y-4 text-sm">
        <div className="space-y-2">
          <p className="break-words">Put statements in <code className="break-all rounded bg-muted px-1.5 py-0.5 font-mono text-xs">{folder}</code>, then:</p>
          <Button variant="outline" disabled={busy} onClick={() => void check()}>Check folder for new files</Button>
        </div>
        <div className="space-y-2">
          <p>This helps when a new version reads statements better. Your rules and corrections stay.</p>
          <Button variant="outline" disabled={busy} onClick={() => void readAll()}>Read all statements again</Button>
        </div>
      </div>
      <p role="status" className="break-words text-sm text-muted-foreground">
        {reading ?? notice}{found && <> <ViewLink href="/statements" className="underline underline-offset-4 hover:text-foreground">Go to Statements</ViewLink></>}
      </p>
      <ErrorText>{error}</ErrorText>
    </Panel>
  );
}

function Locations({ info }: { info: AppInfo }) {
  const rows = [["Ledger", info.locations.ledger], ["Statement files", info.locations.statements], ["Automatic safety copies", info.locations.backups]];
  return (
    <Panel
      title="Where your data is"
      description={info.set_by ? `Everything is on this computer. The place of the ledger was chosen with ${info.set_by}.` : "Everything is on this computer."}
    >
      <dl className="space-y-3 text-sm">
        {rows.map(([label, path]) => (
          <div key={label}><dt className="text-xs font-medium text-muted-foreground">{label}</dt><dd className="mt-0.5 break-all font-mono text-xs">{path}</dd></div>
        ))}
      </dl>
    </Panel>
  );
}

export default function DataSettingsPage() {
  const sample = useIsSample();
  return (
    <DataPage<AppInfo> title="Settings" path="/api/info" worksWithoutTransactions>
      {(info) => (
        <div className="mx-auto max-w-3xl space-y-6">
          <Export />
          {!sample && <Files folder={info.locations.drop_folder} />}
          {!sample && <Locations info={info} />}
        </div>
      )}
    </DataPage>
  );
}
