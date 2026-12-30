"use client";

import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { formatCurrency } from "@/lib/currency";
import { formatDate } from "@/lib/date";
import type { Answers, Purchase, Question } from "@/lib/statements";

export function PurchaseList({ purchases }: { purchases: Purchase[] }) {
  return (
    <ul className="max-h-64 divide-y overflow-y-auto rounded-lg border text-xs">
      {purchases.map((purchase, index) => (
        <li key={index} className="flex items-baseline gap-3 px-3 py-1.5">
          <span className="shrink-0 text-muted-foreground">{formatDate(purchase.date)}</span>
          <span className="min-w-0 flex-1 truncate">{purchase.description}</span>
          <span className="shrink-0 font-mono tabular-nums">{formatCurrency(purchase.amount)}</span>
        </li>
      ))}
    </ul>
  );
}

function Side({ title, purchase }: { title: string; purchase: Purchase }) {
  return (
    <div className="min-w-0 rounded-lg border bg-background p-3">
      <p className="text-xs text-muted-foreground">{title}</p>
      <p className="mt-1 break-words font-medium">{purchase.description}</p>
      <p className="mt-0.5 text-muted-foreground">
        {formatDate(purchase.date)} · <span className="font-mono tabular-nums">{formatCurrency(purchase.amount)}</span>
      </p>
      {purchase.override && <p className="mt-0.5 text-xs">Your change: {purchase.override}</p>}
      {purchase.reference && <p className="mt-0.5 break-all text-xs text-muted-foreground">Reference {purchase.reference}</p>}
    </div>
  );
}

function choicesFor(question: Question) {
  if (question.kind === "override") {
    const [pair] = question.pairs;
    return [
      { value: "first", label: `Keep “${pair.ledger.override}”` },
      { value: "second", label: `Keep “${pair.file.override}”` },
    ];
  }
  const several = question.pairs.length > 1;
  return [
    { value: "same", label: several ? "Same purchases" : "Same purchase" },
    { value: "different", label: "Different purchases" },
  ];
}

type QuestionsProps = {
  questions: Question[];
  /** What to call where the two purchases of a pair come from. */
  sides: { ledger: string; file: string };
  submitLabel: string;
  busy: boolean;
  onAnswer: (answers: Answers) => void;
};

/** Show purchases side by side and ask whether they are the same. */
export function Questions({ questions, sides, submitLabel, busy, onAnswer }: QuestionsProps) {
  const id = useId();
  const [answers, setAnswers] = useState<Answers>({});
  const given = Object.fromEntries(questions.filter((q) => answers[q.id]).map((q) => [q.id, answers[q.id]]));

  return (
    <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); onAnswer(given); }}>
      {questions.map((question) => (
        <fieldset key={question.id} className="space-y-2 rounded-lg bg-muted/50 p-3" disabled={busy}>
          <legend className="float-left mb-2 w-full text-sm font-medium">
            {question.kind === "override"
              ? "You changed both of these. Which change should stay?"
              : question.pairs.length > 1 ? "Are these the same purchases?" : "Are these the same purchase?"}
          </legend>
          {question.pairs.map((pair, index) => (
            <div key={index} className="clear-both grid gap-2 text-sm sm:grid-cols-2">
              <Side title={sides.ledger} purchase={pair.ledger} />
              <Side title={sides.file} purchase={pair.file} />
            </div>
          ))}
          <div className="flex flex-wrap gap-x-6 gap-y-2 pt-1">
            {choicesFor(question).map(({ value, label }) => (
              <label key={value} className="flex cursor-pointer items-center gap-2 text-sm">
                <input
                  type="radio"
                  className="size-4 accent-primary"
                  name={`${id}-${question.id}`}
                  checked={answers[question.id] === value}
                  onChange={() => setAnswers((current) => ({ ...current, [question.id]: value }))}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
      ))}
      <Button type="submit" disabled={busy || Object.keys(given).length < questions.length}>{submitLabel}</Button>
    </form>
  );
}
