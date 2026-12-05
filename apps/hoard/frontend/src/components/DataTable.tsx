import { type ComponentProps, useEffect, useMemo, useState } from "react";

import { DataTable as KitTable } from "@/ui/data-table";
import { atLeast, classForWidth, type WidthClass } from "@/ui/lib/useWidthClass";

/** The narrowest width at which a column shows, by the column's id: below
 *  it the column is left out. A column not named always shows. */
export type ShownFrom = Readonly<Record<string, Exclude<WidthClass, "base">>>;

/** The width class of `region`, or null until it is measured (or where it
 *  can't be, as in tests), when every column shows. */
function useMeasuredWidthClass(region: HTMLElement | null): WidthClass | null {
  const [current, setCurrent] = useState<WidthClass | null>(null);
  useEffect(() => {
    if (!region || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setCurrent(classForWidth(entry.contentRect.width));
    });
    observer.observe(region);
    return () => observer.disconnect();
  }, [region]);
  return current;
}

/** Which columns show: those the caller shows (`columnVisibility`) that
 *  `shownFrom` allows at `width`. */
export const visibleColumns = (
  shownFrom: ShownFrom,
  width: WidthClass | null,
  columnVisibility: Record<string, boolean> = {}
): Record<string, boolean> => {
  const visible = { ...columnVisibility };
  if (width === null) return visible;
  for (const [id, least] of Object.entries(shownFrom)) {
    if (!atLeast(width, least)) visible[id] = false;
  }
  return visible;
};

/**
 * The kit's table, with the columns `shownFrom` names left out while the
 * table's own width is narrower than each one's: a phone shows what matters
 * most of a row, and a wider screen the rest. The width is the room the
 * table has, not the screen's, so a table in a side panel narrows too.
 */
export function DataTable<TData extends object>({
  shownFrom,
  columnVisibility,
  ...props
}: ComponentProps<typeof KitTable<TData>> & { shownFrom?: ShownFrom }) {
  const [region, setRegion] = useState<HTMLDivElement | null>(null);
  const width = useMeasuredWidthClass(shownFrom ? region : null);
  const visible = useMemo(
    () => (shownFrom ? visibleColumns(shownFrom, width, columnVisibility) : columnVisibility),
    [shownFrom, width, columnVisibility]
  );
  return (
    <div ref={setRegion} className="min-w-0">
      <KitTable<TData> {...props} columnVisibility={visible} />
    </div>
  );
}
