import { useApi } from "./api";

export type Person = {
  id: number;
  name: string;
  statement_names: string[]; // how banks write the name
  accounts: number;
};

/** The ID of a person, or null for something the household shares. */
export type Owner = number | null;

/** Everyone, in the order in which they were added. With one person, pages don't mention people at all. */
export function usePeople(): Person[] {
  return useApi<Person[]>("/api/people").data ?? [];
}

export function ownerName(people: Person[], owner: Owner): string {
  return owner === null ? "Shared" : people.find((person) => person.id === owner)?.name ?? "Someone";
}

export type OwnerGroup<T> = { owner: Owner; name: string; items: T[] };

/** Put things under whose they are: each person, then what is shared. Leaves out empty groups. */
export function groupByOwner<T>(people: Person[], items: T[], ownerOf: (item: T) => Owner): OwnerGroup<T>[] {
  return [...people.map((person) => person.id), null]
    .map((owner) => ({ owner, name: ownerName(people, owner), items: items.filter((item) => ownerOf(item) === owner) }))
    .filter((group) => group.items.length > 0);
}

const COLORS = [
  "bg-sky-200 text-sky-950 dark:bg-sky-800 dark:text-sky-50",
  "bg-amber-200 text-amber-950 dark:bg-amber-800 dark:text-amber-50",
  "bg-emerald-200 text-emerald-950 dark:bg-emerald-800 dark:text-emerald-50",
  "bg-violet-200 text-violet-950 dark:bg-violet-800 dark:text-violet-50",
  "bg-rose-200 text-rose-950 dark:bg-rose-800 dark:text-rose-50",
];

/** A colour by the order in which people were added, and grey for what is shared. */
export function ownerColor(people: Person[], owner: Owner): string {
  const index = people.findIndex((person) => person.id === owner);
  return index < 0 ? "bg-zinc-300 text-zinc-950 dark:bg-zinc-600 dark:text-zinc-50" : COLORS[index % COLORS.length];
}

/** One letter for each person, or two if others have the same one. */
export function initials(people: Person[]): Map<number, string> {
  const first = (person: Person) => [...person.name][0].toUpperCase();
  return new Map(people.map((person) => {
    const alone = people.every((other) => other === person || first(other) !== first(person));
    return [person.id, alone ? first(person) : first(person) + [...person.name].slice(1, 2).join("")];
  }));
}
