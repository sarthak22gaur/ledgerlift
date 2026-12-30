import { useSearchParams } from "next/navigation";
import { ownerName, type Owner, type Person } from "./people";

/**
 * Whose numbers a page shows, as the address says it: everyone's (null), a person's or "shared".
 * It isn't checked here. The app answers for somebody unknown with an error, never with everyone's numbers.
 */
export type View = { person: string | null; shared: boolean };

export const EVERYONE: View = { person: null, shared: false };

export function parseView(params: URLSearchParams): View {
  const person = params.get("person");
  return { person, shared: person !== null && person !== "shared" && params.get("shared") === "1" };
}

export function useView(): View {
  return parseView(useSearchParams());
}

/** Add the view to a path of the app or its API, unless the path already says whose it is. */
export function viewHref(href: string, view: View): string {
  if (view.person === null) return href;
  const [, path, query = "", hash = ""] = /^([^?#]*)(?:\?([^#]*))?(#.*)?$/.exec(href)!;
  const params = new URLSearchParams(query);
  if (!params.has("person")) {
    params.set("person", view.person);
    if (view.shared) params.set("shared", "1");
  }
  return `${path}?${params}${hash}`;
}

/** The same page for someone else. Accounts and page numbers mean nothing there. */
export function switchHref(pathname: string, current: URLSearchParams, view: View): string {
  const params = new URLSearchParams(current);
  for (const key of ["person", "shared", "accounts", "page"]) params.delete(key);
  if (view.person === null) params.delete("householdTransfersOnly"); // everyone's have no other side
  const query = params.toString();
  return viewHref(query ? `${pathname}?${query}` : pathname, view);
}

export function viewOf(owner: Owner): View {
  return { person: owner === null ? "shared" : String(owner), shared: false };
}

/** Whether an account of that owner belongs to the view. */
export function isInView(owner: Owner, view: View): boolean {
  if (view.person === null) return true;
  return owner === null ? view.person === "shared" || view.shared : view.person === String(owner);
}

export function viewName(people: Person[], view: View): string {
  if (view.person === null) return "Everyone";
  if (view.person === "shared") return "Shared";
  return ownerName(people, Number(view.person)) + (view.shared ? " + shared" : "");
}

/** The accounts of a view, within a sentence: "Pat's and shared accounts". */
export function viewAccounts(people: Person[], view: View): string {
  if (view.person === null) return "your accounts";
  if (view.person === "shared") return "shared accounts";
  return `${ownerName(people, Number(view.person))}'s ${view.shared ? "and shared " : ""}accounts`;
}
