import { expect, it } from "vitest";
import { groupByOwner, initials, type Person } from "@/lib/people";

const person = (id: number, name: string): Person => ({ id, name, statement_names: [], accounts: 0 });

it("lists things by person, then what is shared, without empty groups", () => {
  const people = [person(1, "Pat"), person(2, "Sam"), person(3, "Kim")];
  const groups = groupByOwner(people, [null, 3, 1, 3], (owner) => owner);
  expect(groups.map(({ name, items }) => [name, items.length])).toEqual([["Pat", 1], ["Kim", 2], ["Shared", 1]]);
});

it("uses a second letter only for people who share the first", () => {
  expect([...initials([person(1, "Sam"), person(2, "sue"), person(3, "Pat")]).values()]).toEqual(["Sa", "Su", "P"]);
});
