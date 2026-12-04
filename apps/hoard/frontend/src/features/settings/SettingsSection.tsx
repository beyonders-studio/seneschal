import type { ReactNode } from "react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";

/**
 * One section of Settings: its heading, a line saying what it is for, then
 * what it holds, on a card. A section of tables (`tables`) leaves the card
 * out, since each of its tables is framed on its own.
 */
export function SettingsSection({
  id,
  title,
  description,
  tables = false,
  children,
}: {
  id: string;
  title: string;
  description?: ReactNode;
  tables?: boolean;
  children?: ReactNode;
}) {
  const headingId = `settings-${id}`;
  if (tables) {
    return (
      <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-4">
        <div className="flex flex-col gap-1.5">
          <h2 id={headingId} className="text-lg font-semibold tracking-tight">
            {title}
          </h2>
          {description && <div className="text-sm text-muted-foreground">{description}</div>}
        </div>
        {children}
      </section>
    );
  }
  return (
    <section aria-labelledby={headingId} className="min-w-0">
      <Card className="h-full">
        <CardHeader>
          <CardTitle>
            <h2 id={headingId}>{title}</h2>
          </CardTitle>
          {description && <CardDescription>{description}</CardDescription>}
        </CardHeader>
        {children && <CardContent className="flex flex-col gap-4">{children}</CardContent>}
      </Card>
    </section>
  );
}
