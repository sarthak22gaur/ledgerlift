import { useId } from "react";

/** One topic on a settings page. */
export function Panel({ title, description, children }: { title: string; description?: React.ReactNode; children: React.ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="space-y-3 rounded-lg border p-4 sm:p-5">
      <div className="space-y-1">
        <h2 id={id} className="font-semibold">{title}</h2>
        {description && <p className="text-sm text-muted-foreground">{description}</p>}
      </div>
      {children}
    </section>
  );
}

export function ErrorText({ children }: { children: React.ReactNode }) {
  return children ? <p role="alert" className="break-words rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{children}</p> : null;
}
