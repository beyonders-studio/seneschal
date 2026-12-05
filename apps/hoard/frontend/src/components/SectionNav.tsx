import { Link, type LinkProps } from "@tanstack/react-router";
import type { LucideIcon } from "lucide-react";

import { Button } from "@/ui/button";
import { cn } from "@/ui/lib/utils";

/** One of a page's sections: where it is, its name, and its icon. */
export interface NavSection {
  id: string;
  to: LinkProps["to"];
  label: string;
  icon: LucideIcon;
}

/** Sections that belong together, under a heading when there are several groups. */
export interface NavGroup {
  label?: string;
  sections: NavSection[];
}

/**
 * The sections of one of Hoard's pages, in groups: a column beside the page
 * once there is room, each group under its heading, and otherwise a row to
 * scroll along above it. The section shown is `current`.
 */
export function SectionNav({
  label,
  groups,
  current,
}: {
  label: string;
  groups: NavGroup[];
  current: string;
}) {
  const shown = groups.filter((group) => group.sections.length > 0);
  return (
    <nav
      aria-label={label}
      className="flex scrollbar-thin gap-1 overflow-x-auto pb-1 canvas-md:flex-col canvas-md:gap-4 canvas-md:overflow-visible"
    >
      {shown.map((group, index) => (
        <div
          key={group.label ?? index}
          className={cn(
            "flex shrink-0 gap-1 canvas-md:flex-col canvas-md:gap-0.5",
            // On one row, a rule between groups stands for their headings.
            index > 0 && "border-l pl-1 canvas-md:border-l-0 canvas-md:pl-0"
          )}
        >
          {group.label && shown.length > 1 && (
            <p className="hidden px-3 pb-1 text-xs font-medium text-muted-foreground canvas-md:block">
              {group.label}
            </p>
          )}
          {group.sections.map((section) => {
            const here = section.id === current;
            // The router marks only its exact page; `current` marks the
            // section a record under it belongs to.
            return (
              <Button
                key={section.id}
                asChild
                variant={here ? "secondary" : "ghost"}
                size="sm"
                className="justify-start"
              >
                <Link
                  to={section.to}
                  activeOptions={{ exact: true }}
                  aria-current={here ? "page" : undefined}
                >
                  <section.icon aria-hidden="true" />
                  {section.label}
                </Link>
              </Button>
            );
          })}
        </div>
      ))}
    </nav>
  );
}
