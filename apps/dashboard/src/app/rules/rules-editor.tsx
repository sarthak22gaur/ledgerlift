"use client";

import { useState } from "react";
import { Pencil, Trash2, Plus } from "lucide-react";
import { cn } from "@/lib/utils";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import {
  Table,
  TableHeader,
  TableBody,
  TableHead,
  TableRow,
  TableCell,
} from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { CreateRuleDialog } from "@/components/rules/create-rule-dialog";
import { ConfirmDeleteDialog } from "@/components/rules/confirm-delete-dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { accountName, formatInstitution } from "@/lib/display-names";
import { readable } from "@/lib/patterns";
import type {
  MerchantRuleEntry,
  CategoryRuleEntry,
  OverrideEntry,
  MerchantRuleWithSource,
  CategoryRuleWithSource,
} from "@/lib/schemas";
import type { NamedAccount } from "@/server/data/types";

export type RulesData = {
  merchantRules: MerchantRuleWithSource[];
  categoryRules: CategoryRuleWithSource[];
  merchantOverrides: OverrideEntry[];
  categoryOverrides: OverrideEntry[];
  counterparties: string[];
  accounts: NamedAccount[];
};

function SourceBadge({ source }: { source: "base" | "user" }) {
  return source === "base" ? (
    <Badge variant="secondary" className="text-xs font-normal">Built in</Badge>
  ) : (
    <Badge variant="default" className="text-xs font-normal">Yours</Badge>
  );
}

function whenSummary({ when }: CategoryRuleEntry, accounts: NamedAccount[]): string {
  const parts = [
    when.merchant_normalized?.length && `Merchant is ${when.merchant_normalized.join(" or ")}`,
    when.description_regex && `Description has ${readable(when.description_regex)}`,
    when.direction && (when.direction === "debit" ? "Money out" : "Money in"),
    when.transaction_type?.length && `Kind is ${when.transaction_type.join(" or ")}`,
    when.institution && `Bank is ${formatInstitution(when.institution)}`,
    when.account_id && `Account is ${accountName(accounts, when.account_id)}`,
  ].filter(Boolean);
  return parts.join(", ") || "Always";
}

const PLACES = { regex: "", contains: "", prefix: "At the start: ", exact: "Exactly: " };

function matchSummary({ type, pattern }: MerchantRuleEntry["match"]): string {
  return PLACES[type] + (type === "regex" ? readable(pattern) : pattern);
}

/** Saving changes your own rule in place. A built-in rule stays, and your version is added to it. */
function editable<T extends { rule_id?: number; source: "base" | "user" }>(rule: T): T {
  return rule.source === "base" ? { ...rule, rule_id: undefined } : rule;
}

function groupByLabel<T extends { id: string; priority: number }>(
  rules: T[]
): Array<{ rule: T; isContinuation: boolean; isLastInGroup: boolean }> {
  const sorted = [...rules].sort((a, b) => {
    if (a.id !== b.id) return a.id.localeCompare(b.id);
    return b.priority - a.priority; // equal ones stay in the order they apply
  });
  return sorted.map((rule, i) => ({
    rule,
    isContinuation: i > 0 && sorted[i - 1].id === rule.id,
    isLastInGroup: i === sorted.length - 1 || sorted[i + 1].id !== rule.id,
  }));
}

function MerchantsTab({ rules }: { rules: MerchantRuleWithSource[] }) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-sm text-muted-foreground">{rules.length} rules</p>
        <CreateRuleDialog
          mode={{ kind: "merchant-rule" }}
          trigger={
            <Button><Plus className="h-4 w-4 mr-1" />New rule</Button>
          }
        />
      </div>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader className="bg-muted/40">
            <TableRow>
              <TableHead className="font-semibold">Text in the description</TableHead>
              <TableHead className="font-semibold">Merchant</TableHead>
              <TableHead className="font-semibold">Category</TableHead>
              <TableHead className="w-[80px] font-semibold">Made by</TableHead>
              <TableHead className="w-[100px]"><span className="sr-only">Actions</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rules.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="h-24 text-center text-muted-foreground">
                  No merchant rules yet. Click &ldquo;New rule&rdquo; to add one.
                </TableCell>
              </TableRow>
            )}
            {groupByLabel(rules).map(({ rule, isContinuation, isLastInGroup }) => (
              <TableRow
                key={rule.rule_id}
                className={cn(
                  "hover:bg-muted/30",
                  isContinuation && "border-t-0 border-l-2 border-l-muted",
                  !isLastInGroup && "border-b-0",
                )}
              >
                <TableCell className="py-2.5 max-w-[240px] truncate text-sm" title={matchSummary(rule.match)}>
                  {matchSummary(rule.match)}
                </TableCell>
                <TableCell className="py-2.5 font-medium text-sm">{rule.canonical_merchant}</TableCell>
                <TableCell className="py-2.5 text-sm text-muted-foreground">
                  {rule.category ?? "—"}
                  {rule.subcategory ? ` / ${rule.subcategory}` : ""}
                </TableCell>
                <TableCell className="py-2.5">
                  <SourceBadge source={rule.source} />
                </TableCell>
                <TableCell className="py-2.5">
                  <div className="flex items-center gap-1">
                    <CreateRuleDialog
                      mode={{ kind: "merchant-rule", initial: editable(rule) }}
                      trigger={
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0">
                          <Pencil className="h-3.5 w-3.5" />
                          <span className="sr-only">Edit {rule.canonical_merchant}</span>
                        </Button>
                      }
                    />
                    {rule.source === "base" ? (
                      <TooltipProvider>
                        <Tooltip>
                          <TooltipTrigger
                            render={(props) => (
                              <span
                                {...props}
                                aria-disabled="true"
                                className="inline-flex h-7 w-7 cursor-not-allowed items-center justify-center text-muted-foreground/40 select-none"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </span>
                            )}
                          />
                          <TooltipContent>Built-in rules can&apos;t be deleted. Edit it to use your own version.</TooltipContent>
                        </Tooltip>
                      </TooltipProvider>
                    ) : (
                      <ConfirmDeleteDialog
                        endpoint="/api/rules/merchants"
                        impactEndpoint="/api/rules/merchants/impact"
                        params={{ rule_id: String(rule.rule_id) }}
                        impactParams={{ rule_label: rule.id }}
                        title={`Delete the rule for ${rule.canonical_merchant}?`}
                        trigger={
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-7 w-7 p-0 text-destructive hover:bg-destructive/10 hover:text-destructive"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            <span className="sr-only">Delete</span>
                          </Button>
                        }
                      />
                    )}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

function CategoriesTab({ rules, accounts }: { rules: CategoryRuleWithSource[]; accounts: NamedAccount[] }) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-sm text-muted-foreground">{rules.length} rules</p>
        <CreateRuleDialog
          mode={{ kind: "category-rule" }}
          trigger={
            <Button><Plus className="h-4 w-4 mr-1" />New rule</Button>
          }
        />
      </div>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader className="bg-muted/40">
            <TableRow>
              <TableHead className="font-semibold">If</TableHead>
              <TableHead className="font-semibold">Category</TableHead>
              <TableHead className="w-[80px] font-semibold">Made by</TableHead>
              <TableHead className="w-[100px]"><span className="sr-only">Actions</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rules.length === 0 && (
              <TableRow>
                <TableCell colSpan={4} className="h-24 text-center text-muted-foreground">
                  No category rules yet. Click &ldquo;New rule&rdquo; to add one.
                </TableCell>
              </TableRow>
            )}
            {groupByLabel(rules).map(({ rule, isContinuation, isLastInGroup }) => (
              <TableRow
                key={rule.rule_id}
                className={cn(
                  "hover:bg-muted/30",
                  isContinuation && "border-t-0 border-l-2 border-l-muted",
                  !isLastInGroup && "border-b-0",
                )}
              >
                <TableCell className="py-2.5 max-w-[320px] truncate text-sm" title={whenSummary(rule, accounts)}>
                  {whenSummary(rule, accounts)}
                </TableCell>
                <TableCell className="py-2.5 font-medium text-sm">
                  {rule.assign.category}
                  {rule.assign.subcategory ? ` / ${rule.assign.subcategory}` : ""}
                </TableCell>
                <TableCell className="py-2.5">
                  <SourceBadge source={rule.source} />
                </TableCell>
                <TableCell className="py-2.5">
                  <div className="flex items-center gap-1">
                    <CreateRuleDialog
                      mode={{ kind: "category-rule", initial: editable(rule) }}
                      trigger={
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0">
                          <Pencil className="h-3.5 w-3.5" />
                          <span className="sr-only">Edit rule for {rule.assign.category}</span>
                        </Button>
                      }
                    />
                    {rule.source === "base" ? (
                      <TooltipProvider>
                        <Tooltip>
                          <TooltipTrigger
                            render={(props) => (
                              <span
                                {...props}
                                aria-disabled="true"
                                className="inline-flex h-7 w-7 cursor-not-allowed items-center justify-center text-muted-foreground/40 select-none"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </span>
                            )}
                          />
                          <TooltipContent>Built-in rules can&apos;t be deleted. Edit it to use your own version.</TooltipContent>
                        </Tooltip>
                      </TooltipProvider>
                    ) : (
                      <ConfirmDeleteDialog
                        endpoint="/api/rules/categories"
                        impactEndpoint="/api/rules/categories/impact"
                        params={{ rule_id: String(rule.rule_id) }}
                        impactParams={{ rule_label: rule.id }}
                        title={`Delete this rule for ${rule.assign.category}?`}
                        trigger={
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-7 w-7 p-0 text-destructive hover:bg-destructive/10 hover:text-destructive"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            <span className="sr-only">Delete</span>
                          </Button>
                        }
                      />
                    )}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

type OverridesKind = "merchant" | "category";

function OverridesTab({
  merchantOverrides,
  categoryOverrides,
}: {
  merchantOverrides: OverrideEntry[];
  categoryOverrides: OverrideEntry[];
}) {
  const [subKind, setSubKind] = useState<OverridesKind>("merchant");

  const overrides = subKind === "merchant" ? merchantOverrides : categoryOverrides;
  const endpoint =
    subKind === "merchant" ? "/api/rules/merchant-overrides" : "/api/rules/category-overrides";
  const impactEndpoint =
    subKind === "merchant"
      ? "/api/rules/merchant-overrides/impact"
      : "/api/rules/category-overrides/impact";
  const dialogKind =
    subKind === "merchant" ? "merchant-override" as const : "category-override" as const;

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Select value={subKind} onValueChange={(v) => setSubKind(v as OverridesKind)} items={{ merchant: "Merchant corrections", category: "Category corrections" }}>
            <SelectTrigger aria-label="Kind of correction" className="w-48">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="merchant">Merchant corrections</SelectItem>
              <SelectItem value="category">Category corrections</SelectItem>
            </SelectContent>
          </Select>
          <p className="text-sm text-muted-foreground">{overrides.length}</p>
        </div>
        <CreateRuleDialog
          mode={{ kind: dialogKind }}
          trigger={
            <Button><Plus className="h-4 w-4 mr-1" />New correction</Button>
          }
        />
      </div>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader className="bg-muted/40">
            <TableRow>
              <TableHead className="font-semibold">For</TableHead>
              <TableHead className="font-semibold">Merchant</TableHead>
              <TableHead className="font-semibold">Category</TableHead>
              <TableHead className="font-semibold">Subcategory</TableHead>
              <TableHead className="w-[100px]"><span className="sr-only">Actions</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {overrides.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="h-24 text-center text-muted-foreground">
                  No corrections yet. Click &ldquo;New correction&rdquo; to add one.
                </TableCell>
              </TableRow>
            )}
            {overrides.map((ov) => (
              <TableRow key={ov.id} className="hover:bg-muted/30">
                <TableCell className="py-2.5 max-w-[280px] truncate text-sm" title={ov.pattern && readable(ov.pattern)}>
                  {ov.transaction_id ? "One transaction" : ov.pattern ? `Description has ${readable(ov.pattern)}` : "—"}
                </TableCell>
                <TableCell className="py-2.5 text-sm">{ov.merchant ?? "—"}</TableCell>
                <TableCell className="py-2.5 text-sm">{ov.category ?? "—"}</TableCell>
                <TableCell className="py-2.5 text-sm text-muted-foreground">{ov.subcategory ?? "—"}</TableCell>
                <TableCell className="py-2.5">
                  <div className="flex items-center gap-1">
                    <CreateRuleDialog
                      mode={{ kind: dialogKind, initial: ov }}
                      trigger={
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0">
                          <Pencil className="h-3.5 w-3.5" />
                          <span className="sr-only">Edit {ov.merchant ?? ov.category ?? "correction"}</span>
                        </Button>
                      }
                    />
                    <ConfirmDeleteDialog
                      endpoint={endpoint}
                      impactEndpoint={impactEndpoint}
                      params={{ id: ov.id }}
                      title="Delete this correction?"
                      trigger={
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-7 w-7 p-0 text-destructive hover:bg-destructive/10 hover:text-destructive"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          <span className="sr-only">Delete</span>
                        </Button>
                      }
                    />
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

function CounterpartiesTab({ counterparties }: { counterparties: string[] }) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-sm text-muted-foreground">{counterparties.length === 1 ? "1 account" : `${counterparties.length} accounts`}</p>
        <CreateRuleDialog
          mode={{ kind: "counterparty" }}
          trigger={
            <Button><Plus className="h-4 w-4 mr-1" />Add account</Button>
          }
        />
      </div>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader className="bg-muted/40">
            <TableRow>
              <TableHead className="font-semibold">Name</TableHead>
              <TableHead className="w-[120px]"><span className="sr-only">Actions</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {counterparties.length === 0 && (
              <TableRow>
                <TableCell colSpan={2} className="h-24 text-center text-muted-foreground">
                  None yet. Add accounts of yours whose statements you don&apos;t import, so that payments to them count as transfers.
                </TableCell>
              </TableRow>
            )}
            {counterparties.map((name) => (
              <TableRow key={name} className="hover:bg-muted/30">
                <TableCell className="py-2.5 text-sm">{name}</TableCell>
                <TableCell className="py-2.5">
                  <ConfirmDeleteDialog
                    endpoint="/api/rules/counterparties"
                    params={{ name }}
                    title={`Delete “${name}”?`}
                    trigger={
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-7 w-7 p-0 text-destructive hover:bg-destructive/10 hover:text-destructive"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        <span className="sr-only">Delete</span>
                      </Button>
                    }
                  />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

export default function RulesEditor({
  merchantRules,
  categoryRules,
  merchantOverrides,
  categoryOverrides,
  counterparties,
  accounts,
}: RulesData) {
  return (
    <div className="space-y-4">
      <Tabs defaultValue="merchants">
        <div className="overflow-x-auto">
          <TabsList className="min-w-max">
            <TabsTrigger value="merchants">Merchants</TabsTrigger>
            <TabsTrigger value="categories">Categories</TabsTrigger>
            <TabsTrigger value="overrides">Corrections</TabsTrigger>
            <TabsTrigger value="counterparties">Accounts elsewhere</TabsTrigger>
          </TabsList>
        </div>

        <TabsContent value="merchants" className="mt-4">
          <MerchantsTab rules={merchantRules} />
        </TabsContent>

        <TabsContent value="categories" className="mt-4">
          <CategoriesTab rules={categoryRules} accounts={accounts} />
        </TabsContent>

        <TabsContent value="overrides" className="mt-4">
          <OverridesTab
            merchantOverrides={merchantOverrides}
            categoryOverrides={categoryOverrides}
          />
        </TabsContent>

        <TabsContent value="counterparties" className="mt-4">
          <CounterpartiesTab counterparties={counterparties} />
        </TabsContent>
      </Tabs>
    </div>
  );
}
