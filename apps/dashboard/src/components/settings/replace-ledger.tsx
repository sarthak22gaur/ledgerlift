"use client";

import { useRef, useState } from "react";
import { ErrorText } from "@/components/settings/panel";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { forgetLedger, postJson, request } from "@/lib/api";
import { describeCounts, type Prepared } from "@/lib/app";

type ReplaceLedgerProps = {
  submitLabel: string;
  busyLabel: string;
  confirmLabel: string;
  ready: boolean; // whether there is something to look at
  prepare: () => Promise<Prepared>;
  children: React.ReactNode; // the field that says which ledger
};

const message = (e: unknown) => (e instanceof Error ? e.message : "That didn't work. Your ledger is unchanged.");

/** Look at another ledger, compare it with the present one, and only then put it in place. */
export function ReplaceLedger({ submitLabel, busyLabel, confirmLabel, ready, prepare, children }: ReplaceLedgerProps) {
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [done, setDone] = useState<{ previous: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  const look = () => run(async () => setPrepared(await prepare()));
  const replace = () => run(async () => {
    const result = await postJson<{ previous: string | null }>("/api/replace", { id: prepared!.id });
    forgetLedger();
    setDone(result);
  });
  function close() {
    if (busy) return;
    if (done) return window.location.assign("/");
    setPrepared(null);
    setError(null);
    void request("/api/replace", { method: "DELETE" }).catch(() => {}); // it would be cleaned up later anyway
  }

  const before = describeCounts(prepared?.current ?? null);
  const hasData = before.some(({ label, count }) => label !== "Accounts" && count > 0);

  return (
    <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); void look(); }}>
      {children}
      <Button ref={opener} type="submit" disabled={busy || !ready}>{busy && !prepared ? busyLabel : submitLabel}</Button>
      {!prepared && <ErrorText>{error}</ErrorText>}
      <Dialog open={!!prepared} onOpenChange={(open) => { if (!open) close(); }}>
        <DialogContent className="sm:max-w-md" showCloseButton={false} finalFocus={opener}>
          {done ? (
            <>
              <DialogHeader>
                <DialogTitle>Your ledger is ready</DialogTitle>
                <DialogDescription>
                  {done.previous ? <>The ledger you had before is kept in <span className="break-all">{done.previous}</span></> : "Everything was copied."}
                </DialogDescription>
              </DialogHeader>
              <DialogFooter><Button type="button" onClick={close}>Open it</Button></DialogFooter>
            </>
          ) : (
            <>
              <DialogHeader>
                <DialogTitle>{hasData ? "Replace your ledger?" : "Is this the right ledger?"}</DialogTitle>
                <DialogDescription>
                  {hasData
                    ? "What you have now is replaced, not combined. LedgerLift keeps a copy of it."
                    : "Nothing has changed yet."}
                </DialogDescription>
              </DialogHeader>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b text-left text-xs text-muted-foreground">
                    <th scope="col" className="py-1.5 font-medium">Contents</th>
                    {hasData && <th scope="col" className="py-1.5 text-right font-medium">Now</th>}
                    <th scope="col" className="py-1.5 text-right font-medium">{hasData ? "After" : "Found"}</th>
                  </tr>
                </thead>
                <tbody>
                  {describeCounts(prepared?.new ?? null).map(({ label, count }, index) => (
                    <tr key={label} className="border-b last:border-0">
                      <th scope="row" className="py-1.5 text-left font-normal">{label}</th>
                      {hasData && <td className="py-1.5 text-right tabular-nums text-muted-foreground">{before[index].count.toLocaleString("en-US")}</td>}
                      <td className="py-1.5 text-right font-medium tabular-nums">{count.toLocaleString("en-US")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <ErrorText>{error}</ErrorText>
              <DialogFooter>
                <Button type="button" variant="outline" disabled={busy} onClick={close}>Cancel</Button>
                <Button type="button" disabled={busy} onClick={() => void replace()}>{busy ? "Working…" : confirmLabel}</Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </form>
  );
}
