import { UsersRound } from "lucide-react";
import { initials, ownerColor, ownerName, type Owner, type Person } from "@/lib/people";
import { cn } from "@/lib/utils";

/** Whose something is, in one or two letters. Screen readers get the name, unless it stands next to it. */
export function Initials({ people, owner, named, className }: { people: Person[]; owner: Owner; named?: boolean; className?: string }) {
  const name = ownerName(people, owner);
  return (
    <span title={named ? undefined : name} className={cn("inline-flex size-6 shrink-0 items-center justify-center rounded-full align-middle text-[0.65rem] font-medium", ownerColor(people, owner), className)}>
      <span aria-hidden="true">{owner === null ? <UsersRound className="size-3" /> : initials(people).get(owner) ?? "?"}</span>
      {!named && <span className="sr-only">{name}: </span>}
    </span>
  );
}
