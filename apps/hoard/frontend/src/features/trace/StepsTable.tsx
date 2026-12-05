import { Link } from "@tanstack/react-router";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { TraceLotRef, TraceStepRead } from "@/api/generated/hoard.schemas";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { useQuantity } from "@/features/items/format";
import { Badge } from "@/ui/badge";
import type { AppColumnDef } from "@/ui/lib/table";

const LINK = "underline-offset-4 hover:underline";

/** The run, order, purchase or use a step is, opening its page;
 *  the transfer, by the location it moved to; or an opening. */
function StepRecord({ step }: { step: TraceStepRead }) {
  const { t } = useTranslation("trace");
  const { location } = useMovementLabels();
  const label = t(`steps.kinds.${step.kind}`, {
    code: step.code,
    location: location(step.location_id),
  });
  if (step.kind === "run")
    return (
      <Link
        to="/production/runs/$runId"
        params={{ runId: String(step.record_id) }}
        className={LINK}
      >
        {label}
      </Link>
    );
  if (step.kind === "purchase")
    return (
      <Link
        to="/stock/purchases/$purchaseId"
        params={{ purchaseId: String(step.record_id) }}
        className={LINK}
      >
        {label}
      </Link>
    );
  if (step.kind === "use")
    return (
      <Link to="/stock/uses/$useId" params={{ useId: String(step.record_id) }} className={LINK}>
        {label}
      </Link>
    );
  if (step.kind === "transfer" || step.kind === "opening" || step.order_id === null) return label;
  return (
    <Link to="/orders/$orderId" params={{ orderId: String(step.order_id) }} className={LINK}>
      {label}
    </Link>
  );
}

/** A lot a trace names, opening its page. */
export function LotLink({ lot }: { lot: TraceLotRef | null }) {
  if (!lot) return null;
  return (
    <Link to="/stock/lots/$lotId" params={{ lotId: String(lot.id) }} className={LINK}>
      {lot.number}
    </Link>
  );
}

/** Who else a step names: a shipment's customer, or a consumer, a
 *  purchase's supplier, or the contact of the location stock moved to. */
export function useStepParty(): (step: TraceStepRead) => string {
  const { t } = useTranslation("trace");
  return (step) => {
    if (step.party) return step.party.name ?? t("steps.unnamedContact");
    return step.kind === "shipment" ? t("steps.consumer") : "";
  };
}

/** Marks a step that only may have happened. */
export function MayHaveBadge() {
  const { t } = useTranslation("trace");
  return <Badge variant="outline">{t("steps.mayHave")}</Badge>;
}

/** A step's key among a trace's steps: what it is, the lots it moved from
 *  and to, its item and quantity, and how far along the trace it is. */
const stepKey = (step: TraceStepRead) =>
  `${step.kind}-${step.record_id}-${step.from_lot?.id}-${step.lot?.id}-${step.item.id}-${step.quantity}-${step.level}`;

/** Steps of a trace, one a row: when, which record, what moved and from
 *  which lot, how much, and with whom. */
export function StepsTable({ steps, empty }: { steps: TraceStepRead[]; empty?: string }) {
  const { t } = useTranslation("trace");
  const labels = useMovementLabels();
  const quantity = useQuantity();
  const party = useStepParty();
  const columns = useMemo(
    (): AppColumnDef<TraceStepRead>[] => [
      {
        id: "date",
        header: () => t("hoard:common.date"),
        cell: ({ row }) => labels.date(row.original.dated_on),
      },
      {
        id: "record",
        header: () => t("steps.record"),
        cell: ({ row }) => (
          <span className="inline-flex flex-wrap items-center gap-2">
            <StepRecord step={row.original} />
            {row.original.assumed && <MayHaveBadge />}
          </span>
        ),
      },
      {
        id: "item",
        header: () => t("steps.item"),
        cell: ({ row }) => labels.item(row.original.item),
      },
      {
        id: "lot",
        header: () => t("steps.lot"),
        cell: ({ row }) => <LotLink lot={row.original.lot ?? row.original.from_lot} />,
      },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("steps.quantity")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {quantity(row.original.quantity)}
          </div>
        ),
      },
      { id: "party", header: () => t("steps.party"), cell: ({ row }) => party(row.original) },
    ],
    [t, labels, quantity, party]
  );
  if (steps.length === 0) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return (
    <DataTable
      shownFrom={{ record: "sm", lot: "sm", party: "md" }}
      columns={columns}
      data={steps}
      getRowId={stepKey}
    />
  );
}
