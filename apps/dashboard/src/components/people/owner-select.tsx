"use client";

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ownerName, type Owner, type Person } from "@/lib/people";
import { cn } from "@/lib/utils";

type OwnerSelectProps = {
  people: Person[];
  value: Owner | undefined; // undefined: nobody was chosen yet
  onChange: (owner: Owner) => void;
  id?: string;
  label?: string; // for screen readers, if there is no label with the ID
  disabled?: boolean;
  className?: string;
};

/** A drop-down with everyone and "Shared". */
export function OwnerSelect({ people, value, onChange, id, label, disabled, className }: OwnerSelectProps) {
  return (
    <Select
      value={value === undefined ? "" : String(value ?? "shared")} disabled={disabled}
      onValueChange={(next) => { if (next) onChange(next === "shared" ? null : Number(next)); }}
    >
      <SelectTrigger id={id} aria-label={label} className={cn("max-w-full", className)}>
        <SelectValue>{() => (value === undefined ? "Choose one" : ownerName(people, value))}</SelectValue>
      </SelectTrigger>
      <SelectContent alignItemWithTrigger={false} className="w-auto">
        {people.map((person) => <SelectItem key={person.id} value={String(person.id)}>{person.name}</SelectItem>)}
        <SelectItem value="shared">Shared</SelectItem>
      </SelectContent>
    </Select>
  );
}
