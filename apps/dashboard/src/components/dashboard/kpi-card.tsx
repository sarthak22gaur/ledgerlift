import type { LucideIcon } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";

type KpiCardProps = {
  title: string;
  value: string;
  subtitle?: string;
  icon?: LucideIcon;
};

export default function KpiCard({
  title,
  value,
  subtitle,
  icon: IconProp,
}: KpiCardProps) {
  return (
    <Card>
      <CardContent className="flex items-start justify-between">
        <div className="space-y-1">
          <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
            {title}
          </p>
          <p className="text-2xl font-semibold tracking-tight">{value}</p>
          {subtitle && <p className="text-xs text-muted-foreground">{subtitle}</p>}
        </div>
        {IconProp && (
          <div className="rounded-lg bg-muted p-2">
            <IconProp className="size-5 text-muted-foreground" />
          </div>
        )}
      </CardContent>
    </Card>
  );
}
