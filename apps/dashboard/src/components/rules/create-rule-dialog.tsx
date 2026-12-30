"use client";

import { useEffect, useId, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type {
  MerchantRuleEntry,
  CategoryRuleEntry,
  OverrideEntry,
} from "@/lib/schemas";
import { postJson, refetchAll, useApi, type FilterOptions } from "@/lib/api";
import { categoryChoiceId } from "@/lib/schemas";
import { escapeText, fromWholeWords, plainText, wholeWords } from "@/lib/patterns";
import { usePeople } from "@/lib/people";
import { count } from "@/lib/statements";
import { useView } from "@/lib/view";

/** The transactions someone starts a rule from. */
export type RuleSource = {
  description: string;
  match?: string | null; // text that finds them. Left out, the app is asked for it.
  needsCategory?: boolean;
};

export type CreateRuleMode =
  | { kind: "merchant-rule"; initial?: Partial<MerchantRuleEntry>; from?: RuleSource }
  | { kind: "category-rule"; initial?: Partial<CategoryRuleEntry> }
  | { kind: "merchant-override"; initial?: Partial<OverrideEntry>; about?: string }
  | { kind: "category-override"; initial?: Partial<OverrideEntry>; about?: string }
  | { kind: "counterparty" };

type Props = {
  mode: CreateRuleMode;
  trigger: React.ReactElement;
};

type FormProps<T> = {
  onSubmit: (data: T) => void;
  error: string | null;
  loading: boolean;
  onClose: () => void;
};

function slugify(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
}

function Field({ label, hint, children }: { label: string; hint?: string; children: (id: string, hintId?: string) => React.ReactNode }) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-muted-foreground">{label}</label>
      {children(id, hintId)}
      {hint && <p id={hintId} className="mt-1 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

type TextFieldProps = Omit<React.ComponentProps<typeof Input>, "value" | "onChange" | "id"> & {
  label: string;
  hint?: string;
  value: string;
  onChange: (value: string) => void;
};

function TextField({ label, hint, value, onChange, ...props }: TextFieldProps) {
  return (
    <Field label={label} hint={hint}>
      {(id, hintId) => <Input id={id} aria-describedby={hintId} value={value} onChange={(e) => onChange(e.target.value)} {...props} />}
    </Field>
  );
}

/** Offers the categories that are in use, but takes any. */
function CategoryField({ label = "Category", ...props }: Omit<TextFieldProps, "label"> & { label?: string }) {
  const listId = useId();
  const categories = useApi<FilterOptions>("/api/filter-options").data?.categories ?? [];
  return (
    <>
      <TextField label={label} list={listId} placeholder="For example Groceries" autoComplete="off" {...props} />
      <datalist id={listId}>{categories.map((category) => <option key={category} value={category} />)}</datalist>
    </>
  );
}

function Choice<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: Record<T, string>; onChange: (value: T) => void }) {
  return (
    <Field label={label}>
      {(id) => (
        <Select value={value} onValueChange={(v) => onChange(v as T)} items={options}>
          <SelectTrigger id={id} className="w-full"><SelectValue /></SelectTrigger>
          <SelectContent>
            {(Object.entries(options) as [T, string][]).map(([key, text]) => <SelectItem key={key} value={key}>{text}</SelectItem>)}
          </SelectContent>
        </Select>
      )}
    </Field>
  );
}

function MoreOptions({ children }: { children: React.ReactNode }) {
  return (
    <details>
      <summary className="w-fit cursor-pointer rounded-sm text-sm text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring">More options</summary>
      <div className="mt-3 space-y-3">{children}</div>
    </details>
  );
}

function PriorityField({ value, onChange, placeholder }: { value: string; onChange: (value: string) => void; placeholder: string }) {
  return (
    <TextField label="Importance" hint="If several rules fit, the one with the highest number is used." type="number" value={value} onChange={onChange} placeholder={placeholder} />
  );
}

function PatternCheckbox({ checked, onChange }: { checked: boolean; onChange: (checked: boolean) => void }) {
  return (
    <label className="flex w-fit cursor-pointer items-center gap-2 text-sm">
      <input type="checkbox" className="size-4 accent-primary" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      The text is a search pattern (regular expression)
    </label>
  );
}

function FormEnd({ error, loading, onClose, disabled }: { error: string | null; loading: boolean; onClose: () => void; disabled?: boolean }) {
  return (
    <>
      {error && <p role="alert" className="break-words rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={loading}>Cancel</Button>
        <Button type="submit" disabled={loading || disabled}>{loading ? "Saving…" : "Save"}</Button>
      </DialogFooter>
    </>
  );
}

type Preview = {
  priority: number;
  count: number;
  similar: number;
  changed: number;
  renamed: number;
  examples: { description: string; category: string | null; merchant: string | null; count: number }[];
  more: number;
};

/** What a rule would do, asked again after each change of it. */
function usePreview(draft: object | null) {
  const key = draft && JSON.stringify(draft);
  const [answer, setAnswer] = useState<{ key: string; preview?: Preview; error?: string } | null>(null);
  useEffect(() => {
    if (!key) return;
    let current = true;
    const timer = setTimeout(async () => {
      let next: { key: string; preview?: Preview; error?: string };
      try {
        next = { key, preview: await postJson<Preview>("/api/rules/merchants/preview", JSON.parse(key)) };
      } catch (e) {
        next = { key, error: e instanceof Error ? e.message : "This rule couldn't be checked." };
      }
      if (current) setAnswer(next);
    }, 300);
    return () => { current = false; clearTimeout(timer); };
  }, [key]);
  return key && answer?.key === key ? answer : null;
}

function PreviewBox({ preview }: { preview: Preview }) {
  if (!preview.count) return <p>No transaction fits yet. The rule will wait for future ones, or you can try fewer words.</p>;
  const effects = [
    preview.renamed > 0 && `the merchant name of ${preview.renamed.toLocaleString("en-US")}`,
    preview.changed > 0 && `the category of ${preview.changed.toLocaleString("en-US")}`,
  ].filter(Boolean);
  return (
    <>
      <p className="font-medium">
        This rule covers {count(preview.count, "transaction")}{effects.length > 0 && `. It changes ${effects.join(" and ")}`}.
      </p>
      <ul className="mt-1.5 space-y-1 text-xs text-muted-foreground">
        {preview.examples.map((example) => (
          <li key={`${example.description}/${example.category}/${example.merchant}`} className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 break-words">{example.description}{(example.merchant || example.category) && ` (now ${[example.merchant, example.category].filter(Boolean).join(", ")})`}</span>
            <span className="shrink-0 tabular-nums">{example.count > 1 && `${example.count.toLocaleString("en-US")}×`}</span>
          </li>
        ))}
      </ul>
      {preview.more > 0 && <p className="mt-1 text-xs text-muted-foreground">and {preview.more.toLocaleString("en-US")} more</p>}
      {preview.similar > 0 && <p className="mt-1.5 text-xs text-muted-foreground">{preview.similar.toLocaleString("en-US")} of them only look similar to your text.</p>}
    </>
  );
}

const FITS = {
  words: "Whole words",
  contains: "Anywhere, also inside other words",
  prefix: "At the start of the description",
  exact: "The description is exactly this text",
  regex: "Search pattern (regular expression)",
};

function MerchantRuleForm({ initial, from, onSubmit, ...end }: FormProps<MerchantRuleEntry> & { initial?: Partial<MerchantRuleEntry>; from?: RuleSource }) {
  const saved = initial?.match;
  const savedWords = saved?.type === "regex" ? fromWholeWords(saved.pattern) : null;
  const [merchant, setMerchant] = useState(initial?.canonical_merchant ?? "");
  const [fit, setFit] = useState<keyof typeof FITS>(savedWords !== null ? "words" : saved?.type ?? "words");
  const [text, setText] = useState(savedWords ?? saved?.pattern ?? from?.match ?? "");
  const [category, setCategory] = useState(initial?.category ?? "");
  const [subcategory, setSubcategory] = useState(initial?.subcategory ?? "");
  const [priority, setPriority] = useState(initial?.priority === undefined ? "" : String(initial.priority));

  const match: MerchantRuleEntry["match"] = fit === "words" ? { type: "regex", pattern: wholeWords(text.trim()) } : { type: fit, pattern: text };
  const checked = usePreview(text.trim() ? {
    match,
    ...(merchant.trim() ? { merchant: merchant.trim() } : {}),
    ...(category.trim() ? { category: category.trim() } : {}),
    ...(priority ? { priority: Number(priority) } : {}),
    ...(initial?.rule_id !== undefined ? { rule_id: initial.rule_id } : {}),
    ...(from ? { group: from.description } : {}),
  } : null);

  function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!checked?.preview) return;
    onSubmit({
      ...(initial?.rule_id !== undefined ? { rule_id: initial.rule_id } : {}),
      id: initial?.id ?? (slugify(merchant) || `rule-${Date.now()}`),
      priority: checked.preview.priority,
      match,
      canonical_merchant: merchant.trim(),
      ...(category.trim() ? { category: category.trim() } : {}),
      ...(subcategory.trim() ? { subcategory: subcategory.trim() } : {}),
    });
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-3">
      <TextField
        label={fit === "regex" ? "If the description fits this pattern" : "If the description has this text"}
        value={text} onChange={setText} placeholder="For example whole foods" required spellCheck={false}
      />
      <TextField label="Merchant name" value={merchant} onChange={setMerchant} placeholder="For example Whole Foods" required />
      <CategoryField label={from?.needsCategory ? "Category" : "Category (optional)"} value={category} onChange={setCategory} required={from?.needsCategory} />
      <MoreOptions>
        <Choice label="Where the text has to be" value={fit} options={FITS} onChange={setFit} />
        <TextField label="Subcategory" value={subcategory} onChange={setSubcategory} />
        <PriorityField value={priority} onChange={setPriority} placeholder={checked?.preview ? String(checked.preview.priority) : ""} />
      </MoreOptions>
      {text.trim() && (
        <div role="status" className="min-h-14 rounded-lg bg-muted/50 px-3 py-2 text-sm">
          {checked?.preview ? <PreviewBox preview={checked.preview} /> : checked?.error ? <p className="text-destructive">{checked.error}</p> : <p className="text-muted-foreground">Looking for transactions…</p>}
        </div>
      )}
      <FormEnd {...end} disabled={!checked?.preview && !!text.trim()} />
    </form>
  );
}

const WAYS = { "": "In or out", debit: "Money out", credit: "Money in" };

function CategoryRuleForm({ initial, onSubmit, ...end }: FormProps<CategoryRuleEntry> & { initial?: Partial<CategoryRuleEntry> }) {
  const savedPattern = initial?.when?.description_regex ?? "";
  const [isPattern, setIsPattern] = useState(plainText(savedPattern) === null);
  const [text, setText] = useState(plainText(savedPattern) ?? savedPattern);
  const [priority, setPriority] = useState(String(initial?.priority ?? 50));
  const [merchants, setMerchants] = useState((initial?.when?.merchant_normalized ?? []).join(", "));
  const [direction, setDirection] = useState<keyof typeof WAYS>(initial?.when?.direction ?? "");
  const [category, setCategory] = useState(initial?.assign?.category ?? "");
  const [subcategory, setSubcategory] = useState(initial?.assign?.subcategory ?? "");
  const [confidence, setConfidence] = useState(String(initial?.assign?.confidence ?? ""));

  function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const merchantList = merchants.split(",").map((m) => m.trim()).filter(Boolean);
    // Conditions this form has no fields for.
    const { transaction_type, institution, account_id } = initial?.when ?? {};
    onSubmit({
      ...(initial?.rule_id !== undefined ? { rule_id: initial.rule_id } : {}),
      id: initial?.id ?? (slugify(category) || `rule-${Date.now()}`),
      priority: priority ? Number(priority) : 50,
      when: {
        ...(transaction_type ? { transaction_type } : {}),
        ...(institution ? { institution } : {}),
        ...(account_id ? { account_id } : {}),
        ...(merchantList.length > 0 ? { merchant_normalized: merchantList } : {}),
        ...(text ? { description_regex: isPattern ? text : escapeText(text) } : {}),
        ...(direction ? { direction } : {}),
      },
      assign: {
        category: category.trim(),
        ...(subcategory.trim() ? { subcategory: subcategory.trim() } : {}),
        ...(confidence ? { confidence: Number(confidence) } : {}),
      },
    });
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-3">
      <TextField label="If the merchant is one of" hint="Separate several with commas." value={merchants} onChange={setMerchants} placeholder="For example Whole Foods, Target" />
      <TextField label={isPattern ? "And the description fits this pattern" : "And the description has this text"} value={text} onChange={setText} placeholder="For example payroll" spellCheck={false} />
      <Choice label="And the money goes" value={direction} options={WAYS} onChange={setDirection} />
      <CategoryField value={category} onChange={setCategory} required />
      <MoreOptions>
        <PatternCheckbox checked={isPattern} onChange={setIsPattern} />
        <TextField label="Subcategory" value={subcategory} onChange={setSubcategory} />
        <PriorityField value={priority} onChange={setPriority} placeholder="50" />
        <TextField label="How sure this rule is, from 0 to 1" hint="Below 0.8, its transactions are listed under Check categories." type="number" min="0" max="1" step="any" value={confidence} onChange={setConfidence} placeholder="0.9" />
      </MoreOptions>
      <FormEnd {...end} />
    </form>
  );
}

function OverrideForm({ kind, initial, about, onSubmit, ...end }: FormProps<OverrideEntry> & { kind: "merchant" | "category"; initial?: Partial<OverrideEntry>; about?: string }) {
  const savedPattern = initial?.pattern ?? "";
  const [isPattern, setIsPattern] = useState(plainText(savedPattern) === null);
  const [text, setText] = useState(plainText(savedPattern) ?? savedPattern);
  const [transactionId, setTransactionId] = useState(initial?.transaction_id ?? "");
  const [merchant, setMerchant] = useState(initial?.merchant ?? "");
  const [category, setCategory] = useState(initial?.category ?? "");
  const [subcategory, setSubcategory] = useState(initial?.subcategory ?? "");

  function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    onSubmit({
      // An entry with the same ID would be replaced, which is right only for the same transaction.
      id: initial?.id ?? (kind === "category" && transactionId.trim() ? categoryChoiceId(transactionId.trim()) : `${slugify(merchant || category) || "correction"}-${Date.now()}`),
      ...(text ? { pattern: isPattern ? text : escapeText(text) } : {}),
      ...(transactionId.trim() ? { transaction_id: transactionId.trim() } : {}),
      ...(merchant.trim() ? { merchant: merchant.trim() } : {}),
      ...(category.trim() ? { category: category.trim() } : {}),
      ...(subcategory.trim() ? { subcategory: subcategory.trim() } : {}),
    });
  }

  const which = (
    <TextField
      label={isPattern ? "If the description fits this pattern" : "If the description has this text"} value={text} onChange={setText}
      placeholder="For example whole foods" required={!transactionId} spellCheck={false}
    />
  );
  const reference = <TextField label="Only for the transaction with this ID" value={transactionId} onChange={setTransactionId} spellCheck={false} />;
  const merchantField = (
    <TextField
      label={kind === "merchant" ? "Merchant name" : "Merchant name (optional)"} value={merchant} onChange={setMerchant} placeholder="For example Whole Foods"
      required={kind === "merchant" && (!initial?.id || !!initial.merchant)}
    />
  );
  const categoryField = (
    <CategoryField
      label={kind === "category" ? "Category" : "Category (optional)"} value={category} onChange={setCategory}
      required={kind === "category" && (!initial?.id || !!initial.category)}
    />
  );

  return (
    <form onSubmit={handleSubmit} className="space-y-3">
      {!about && !initial?.transaction_id && which}
      {!about && initial?.transaction_id && reference}
      {kind === "merchant" ? merchantField : categoryField}
      <MoreOptions>
        {(about || initial?.transaction_id) && which}
        {!initial?.transaction_id && reference}
        <PatternCheckbox checked={isPattern} onChange={setIsPattern} />
        {kind === "merchant" ? categoryField : merchantField}
        <TextField label="Subcategory" value={subcategory} onChange={setSubcategory} />
      </MoreOptions>
      <FormEnd {...end} />
    </form>
  );
}

function CounterpartyForm({ onSubmit, ...end }: FormProps<{ name: string }>) {
  const [name, setName] = useState("");
  return (
    <form onSubmit={(e) => { e.preventDefault(); onSubmit({ name: name.trim() }); }} className="space-y-3">
      <TextField label="Merchant name of these payments" value={name} onChange={setName} placeholder="As shown under Transactions" required />
      <FormEnd {...end} />
    </form>
  );
}

/** Asks the app which text finds a transaction, if nobody has yet. */
function MerchantRuleLoader({ from, ...props }: React.ComponentProps<typeof MerchantRuleForm>) {
  const ask = !!from && from.match === undefined;
  const { data, error } = useApi<{ text: string | null }>(ask ? `/api/rules/merchants/suggestion?${new URLSearchParams({ description: from.description })}` : null);
  if (ask && !data && !error) return <p role="status" className="text-sm text-muted-foreground">Loading…</p>;
  return <MerchantRuleForm {...props} from={from && { ...from, match: from.match ?? data?.text }} />;
}

const ENDPOINTS: Record<CreateRuleMode["kind"], string> = {
  "merchant-rule": "/api/rules/merchants",
  "category-rule": "/api/rules/categories",
  "merchant-override": "/api/rules/merchant-overrides",
  "category-override": "/api/rules/category-overrides",
  counterparty: "/api/rules/counterparties",
};

function heading(mode: CreateRuleMode): { title: string; text: string } {
  const start = "initial" in mode && mode.initial?.id ? "Edit" : "New";
  switch (mode.kind) {
    case "merchant-rule":
      return { title: `${start} merchant rule`, text: "Names a merchant, and gives it a category. It also covers future statements." };
    case "category-rule":
      return { title: `${start} category rule`, text: "Gives a category to every transaction that fits all of this." };
    case "merchant-override":
    case "category-override":
      if (mode.about) return { title: mode.kind === "merchant-override" ? "Change the merchant" : "Set the category", text: `Only for ${mode.about}.` };
      return { title: `${start} correction`, text: "A correction always wins over the rules." };
    case "counterparty":
      return { title: "Add an account of yours", text: "For an account whose statements you don't add here. LedgerLift then treats payments to and from it as transfers and looks for the other side." };
  }
}

export function CreateRuleDialog({ mode, trigger }: Props) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function handleOpenChange(next: boolean) {
    if (loading) return;
    setOpen(next);
    setError(null);
  }

  async function submit(body: unknown) {
    setLoading(true);
    setError(null);
    try {
      await postJson(ENDPOINTS[mode.kind], body);
      setOpen(false);
      void refetchAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : "This couldn't be saved. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  const form = { onSubmit: submit, error, loading, onClose: () => handleOpenChange(false) };
  const { title, text } = heading(mode);
  const several = usePeople().length > 1;
  const forOne = useView().person !== null;
  const isRule = mode.kind === "merchant-rule" || mode.kind === "category-rule";

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogTrigger render={trigger} />
      <DialogContent className="sm:max-w-lg" showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="break-words">{text}{several && forOne && isRule && " This applies to everyone."}</DialogDescription>
        </DialogHeader>
        {mode.kind === "merchant-rule" && <MerchantRuleLoader initial={mode.initial} from={mode.from} {...form} />}
        {mode.kind === "category-rule" && <CategoryRuleForm initial={mode.initial} {...form} />}
        {mode.kind === "merchant-override" && <OverrideForm kind="merchant" initial={mode.initial} about={mode.about} {...form} />}
        {mode.kind === "category-override" && <OverrideForm kind="category" initial={mode.initial} about={mode.about} {...form} />}
        {mode.kind === "counterparty" && <CounterpartyForm {...form} />}
      </DialogContent>
    </Dialog>
  );
}
