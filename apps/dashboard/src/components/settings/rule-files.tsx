"use client";

import { useRef, useState } from "react";
import { ErrorText } from "@/components/settings/panel";
import { Button } from "@/components/ui/button";
import { DownloadButton } from "@/components/ui/download-button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { refetchAll, request, useIsSample } from "@/lib/api";

type Change = { label: string; current: number; new: number };
type Kind = { id: string; label: string };

/** Save the user's rules as a file, or replace them with those of one. */
export function RuleFiles() {
  const sample = useIsSample();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const [changes, setChanges] = useState<Change[] | null>(null);
  const [kinds, setKinds] = useState<Kind[]>([]); // what the file could be, if it doesn't say
  const [kind, setKind] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function send(chosen: File, preview: boolean, as: string | null) {
    setBusy(true);
    setError(null);
    setDone(false);
    try {
      const query = new URLSearchParams({ name: chosen.name, ...(preview ? { preview: "1" } : {}), ...(as ? { kind: as } : {}) });
      const result = await request<{ changes: Change[]; kinds: Kind[] }>(`/api/rules/import?${query}`, { method: "POST", body: chosen });
      setKind(as);
      setKinds(result.kinds);
      setChanges(preview && !result.kinds.length ? result.changes : null);
      setDone(!preview);
      if (!preview) void refetchAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : "This file couldn't be read. Nothing was changed.");
    } finally {
      setBusy(false);
    }
  }

  function pick(event: React.ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0];
    event.target.value = ""; // so that the same file can be picked again
    if (!chosen) return;
    setFile(chosen);
    void send(chosen, true, null);
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <DownloadButton path="/api/rules/export" variant="outline">Export rules</DownloadButton>
        {!sample && <Button ref={opener} variant="outline" disabled={busy} onClick={() => input.current?.click()}>Import rules</Button>}
        <input ref={input} type="file" accept=".zip,.yaml,.yml" className="hidden" aria-label="Rules file" onChange={pick} />
        <p role="status" className="text-sm text-muted-foreground">{done && "Your rules were replaced."}</p>
      </div>
      {!changes && <ErrorText>{error}</ErrorText>}
      <Dialog open={kinds.length > 0} onOpenChange={(open) => { if (!open && !busy) setKinds([]); }}>
        <DialogContent className="sm:max-w-md" showCloseButton={false} finalFocus={opener}>
          <DialogHeader>
            <DialogTitle>What is in this file?</DialogTitle>
            <DialogDescription className="break-words">LedgerLift can&apos;t tell from {file?.name}. Nothing changes yet.</DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-2">
            {kinds.map(({ id, label }) => <Button key={id} variant="outline" disabled={busy} onClick={() => void send(file!, true, id)}>{label}</Button>)}
          </div>
          <DialogFooter><Button variant="ghost" disabled={busy} onClick={() => setKinds([])}>Cancel</Button></DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={!!changes} onOpenChange={(open) => { if (!open && !busy) { setChanges(null); setError(null); } }}>
        <DialogContent className="sm:max-w-md" showCloseButton={false} finalFocus={opener}>
          <DialogHeader>
            <DialogTitle>Replace your rules?</DialogTitle>
            <DialogDescription className="break-words">
              Everything of the kinds below is replaced with what is in {file?.name}. Other kinds and the built-in rules stay.
            </DialogDescription>
          </DialogHeader>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th scope="col" className="py-1.5 font-medium">Kind</th>
                <th scope="col" className="py-1.5 text-right font-medium">Now</th>
                <th scope="col" className="py-1.5 text-right font-medium">After</th>
              </tr>
            </thead>
            <tbody>
              {changes?.map((change) => (
                <tr key={change.label} className="border-b last:border-0">
                  <th scope="row" className="py-1.5 text-left font-normal">{change.label}</th>
                  <td className="py-1.5 text-right tabular-nums text-muted-foreground">{change.current}</td>
                  <td className="py-1.5 text-right font-medium tabular-nums">{change.new}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <ErrorText>{error}</ErrorText>
          <DialogFooter>
            <Button variant="outline" disabled={busy} onClick={() => setChanges(null)}>Cancel</Button>
            <Button disabled={busy} onClick={() => void send(file!, false, kind)}>{busy ? "Replacing…" : "Replace rules"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
