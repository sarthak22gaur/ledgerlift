export type AppInfo = {
  version: string;
  locations: { ledger: string; statements: string; drop_folder: string; backups: string };
  set_by: string | null; // the variable that says where the ledger is
  replace_blocked: string | null; // why this ledger can't be replaced
};

/** How much a ledger holds, by kind. */
export type Counts = Record<string, number>;

/** A ledger that can take the place of the present one. */
export type Prepared = { id: string; current: Counts | null; new: Counts };

const ROWS: [label: string, keys: string[]][] = [
  ["Statements", ["statements"]],
  ["Transactions", ["transactions"]],
  ["Accounts", ["accounts"]],
  ["People", ["people"]],
  ["Your rules", ["merchant rules", "category rules"]],
  ["Your corrections", ["merchant overrides", "category overrides"]],
  ["Statement files", ["raw files"]],
];

export function describeCounts(counts: Counts | null): { label: string; count: number }[] {
  return ROWS.map(([label, keys]) => ({ label, count: keys.reduce((sum, key) => sum + (counts?.[key] ?? 0), 0) }));
}

export function formatSize(bytes: number): string {
  return bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1e3))} KB` : `${(bytes / 1e6).toFixed(1)} MB`;
}
