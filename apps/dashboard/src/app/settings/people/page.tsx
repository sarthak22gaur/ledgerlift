"use client";

import { useState } from "react";
import DataPage from "@/components/layout/data-page";
import { AddPersonDialog, RemovePersonDialog, RenameDialog, StatementNamesDialog } from "@/components/people/people-dialogs";
import { Panel } from "@/components/settings/panel";
import { Button } from "@/components/ui/button";
import { initials, type Person } from "@/lib/people";
import { count } from "@/lib/statements";

const DIALOGS = { rename: RenameDialog, names: StatementNamesDialog, remove: RemovePersonDialog };

function People({ people }: { people: Person[] }) {
  const [adding, setAdding] = useState(false);
  const [dialog, setDialog] = useState<{ kind: keyof typeof DIALOGS; person: Person } | null>(null);
  const letters = initials(people);
  const Chosen = dialog && DIALOGS[dialog.kind];
  const action = (kind: keyof typeof DIALOGS, person: Person, label: string) => (
    <Button variant="ghost" onClick={() => setDialog({ kind, person })}>{label}<span className="sr-only"> of {person.name}</span></Button>
  );

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <Panel title="People" description="Whose accounts are in this ledger. Add someone if you track money together.">
        <ul className="divide-y rounded-lg border text-sm">
          {people.map((person) => (
            <li key={person.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5">
              <span aria-hidden="true" className="flex size-8 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-medium">{letters.get(person.id)}</span>
              <div className="min-w-0 flex-1 basis-40">
                <p className="break-words font-medium">{person.name}</p>
                <p className="break-words text-xs text-muted-foreground">
                  {[count(person.accounts, "account"), ...person.statement_names].join(" · ")}
                </p>
              </div>
              <div className="flex flex-wrap gap-1">
                <Button variant="ghost" onClick={() => setDialog({ kind: "rename", person })}>Rename<span className="sr-only"> {person.name}</span></Button>
                {action("names", person, "Names on statements")}
                {people.length > 1 && (
                  <Button variant="ghost" onClick={() => setDialog({ kind: "remove", person })}>Remove<span className="sr-only"> {person.name}</span></Button>
                )}
              </div>
            </li>
          ))}
        </ul>
        <Button variant="outline" onClick={() => setAdding(true)}>Add someone</Button>
      </Panel>
      {adding && <AddPersonDialog people={people} onClose={() => setAdding(false)} />}
      {dialog && Chosen && <Chosen person={dialog.person} people={people} onClose={() => setDialog(null)} />}
    </div>
  );
}

export default function PeoplePage() {
  return (
    <DataPage<Person[]> title="Settings" path="/api/people" worksWithoutTransactions>
      {(people) => <People people={people} />}
    </DataPage>
  );
}
