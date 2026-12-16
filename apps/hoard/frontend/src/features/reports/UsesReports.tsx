import { type ReactNode, useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { ReportDrawnAgainstCounted } from "@/api/generated/hoard.schemas";
import { useReadDrawnAgainstCountedReport } from "@/api/generated/reports/reports";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { Figure, Report } from "@/features/reports/CostOfGoodsSection";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { numberFormat } from "@/ui/lib/intl";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

interface Period {
  start: string;
  end: string;
}

/** What a report's body shows while it loads, fails or holds nothing. */
function useStates() {
  const { t } = useTranslation("reports");
  return (
    query: {
      isError: boolean;
      error: unknown;
      refetch: () => unknown;
      data?: { items: unknown[] };
    },
    empty: string
  ): ReactNode | null => {
    if (query.isError)
      return (
        <StatusMessage
          description={errorMessage(query.error, t, "loadError")}
          onRetry={() => void query.refetch()}
        />
      );
    if (!query.data)
      return <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;
    if (query.data.items.length === 0)
      return <p className="text-sm text-muted-foreground">{empty}</p>;
    return null;
  };
}

/** Each item kits drew in the period, against what stocktakes found
 *  missing and what was thrown away: the gap is use nobody recorded. */
export function DrawnAgainstCountedReport({ start, end }: Period) {
  const { t, i18n } = useTranslation("reports");
  const { item, quantity } = useMovementLabels();
  const { unit } = useSettingsNames();
  const query = useReadDrawnAgainstCountedReport({ start, end });
  const columns = useMemo<AppColumnDef<ReportDrawnAgainstCounted>[]>(() => {
    const percent = numberFormat(i18n.resolvedLanguage, {
      style: "percent",
      maximumFractionDigits: 0,
    });
    const figure = (
      id: "drawn" | "missing" | "discarded"
    ): AppColumnDef<ReportDrawnAgainstCounted> => ({
      id,
      header: () => <Figure>{t(`drawnAgainstCounted.${id}`)}</Figure>,
      cell: ({ row }) => <Figure>{quantity(row.original[id])}</Figure>,
    });
    return [
      {
        id: "item",
        header: () => t("drawnAgainstCounted.item"),
        cell: ({ row }) => item(row.original.item),
      },
      {
        id: "unit",
        header: () => t("drawnAgainstCounted.unit"),
        cell: ({ row }) => unit(row.original.tracking_unit_id),
      },
      figure("drawn"),
      figure("missing"),
      figure("discarded"),
      {
        id: "gap",
        header: () => <Figure>{t("drawnAgainstCounted.gap")}</Figure>,
        cell: ({ row }) => {
          const drawn = Number(row.original.drawn);
          return (
            <Figure>
              {drawn > 0 ? percent.format(Number(row.original.missing) / drawn) : "–"}
            </Figure>
          );
        },
      },
    ];
  }, [t, i18n.resolvedLanguage, item, quantity, unit]);
  const state = useStates()(query, t("drawnAgainstCounted.empty"));
  return (
    <Report
      title={t("drawnAgainstCounted.title")}
      description={t("drawnAgainstCounted.description")}
    >
      {state ?? (
        <DataTable
          shownFrom={{ drawn: "sm" }}
          columns={columns}
          data={query.data?.items ?? []}
          getRowId={(row) => String(row.item.id)}
        />
      )}
    </Report>
  );
}
