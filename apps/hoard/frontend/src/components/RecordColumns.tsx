import type { ReactNode } from "react";

import { cn } from "@/ui/lib/utils";

/**
 * A record's page beneath its header, laid out as a record's layout lays
 * out its own: a main column for what needs the width, such as its tables,
 * and beside it, once there is room, a narrower one for what is short. On
 * one column the side follows the main.
 */
export function RecordColumns({ main, side }: { main: ReactNode; side?: ReactNode }) {
  return (
    <div className={cn("grid gap-6", side && "canvas-md:grid-cols-[minmax(0,1fr)_20rem]")}>
      <div className="flex min-w-0 flex-col gap-6">{main}</div>
      {side && <div className="flex min-w-0 flex-col gap-4">{side}</div>}
    </div>
  );
}
