import { CircleAlert, CircleCheck, CircleHelp } from "lucide-react";
import { balanceText, type BalanceCheck } from "@/lib/statements";

/** Whether the balances in a statement agree with its transactions. */
export function Balance({ balance }: { balance: BalanceCheck }) {
  const text = balanceText(balance);
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5">
      {balance.matches === null ? (
        <CircleHelp className="size-3.5 text-muted-foreground" aria-hidden="true" />
      ) : balance.matches ? (
        <CircleCheck className="size-3.5 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
      ) : (
        <CircleAlert className="size-3.5 text-amber-600 dark:text-amber-400" aria-hidden="true" />
      )}
      <span>Balance: {text}</span>
      {balance.matches === null && <span className="text-xs">{balance.reason}</span>}
    </span>
  );
}
