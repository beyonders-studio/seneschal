import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { useReadDrawnAgainstCountedReport } from "@/api/generated/reports/reports";
import { useMovementLabels } from "@/features/adjustments/labels";
import { Report } from "@/features/reports/CostOfGoodsSection";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { numberFormat } from "@/ui/lib/intl";
import { StatusMessage } from "@/ui/status-message";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/ui/table";

interface Period {
  start: string;
  end: string;
}

/** What a report's body shows while it loads, fails or holds nothing. */
function useStates() {
  const { t } = useTranslation("reports");
  return (
    query: { isError: boolean; error: unknown; refetch: () => unknown; data?: unknown[] },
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
    if (query.data.length === 0) return <p className="text-sm text-muted-foreground">{empty}</p>;
    return null;
  };
}

/** Each item kits drew in the period, against what stocktakes found
 *  missing and what was thrown away: the gap is use nobody recorded. */
export function DrawnAgainstCountedReport({ start, end }: Period) {
  const { t, i18n } = useTranslation("reports");
  const { item, quantity } = useMovementLabels();
  const { unit } = useSettingsNames();
  const percent = numberFormat(i18n.resolvedLanguage, {
    style: "percent",
    maximumFractionDigits: 0,
  });
  const query = useReadDrawnAgainstCountedReport({ start, end });
  const state = useStates()(query, t("drawnAgainstCounted.empty"));
  return (
    <Report
      title={t("drawnAgainstCounted.title")}
      description={t("drawnAgainstCounted.description")}
    >
      {state ?? (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t("drawnAgainstCounted.item")}</TableHead>
              <TableHead>{t("drawnAgainstCounted.unit")}</TableHead>
              <TableHead className="text-end">{t("drawnAgainstCounted.drawn")}</TableHead>
              <TableHead className="text-end">{t("drawnAgainstCounted.missing")}</TableHead>
              <TableHead className="text-end">{t("drawnAgainstCounted.discarded")}</TableHead>
              <TableHead className="text-end">{t("drawnAgainstCounted.gap")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {(query.data ?? []).map((row) => {
              const drawn = Number(row.drawn);
              return (
                <TableRow key={row.item.id}>
                  <TableCell>{item(row.item)}</TableCell>
                  <TableCell>{unit(row.tracking_unit_id)}</TableCell>
                  <TableCell className="text-end tabular-nums">{quantity(row.drawn)}</TableCell>
                  <TableCell className="text-end tabular-nums">{quantity(row.missing)}</TableCell>
                  <TableCell className="text-end tabular-nums">{quantity(row.discarded)}</TableCell>
                  <TableCell className="text-end tabular-nums">
                    {drawn > 0 ? percent.format(Number(row.missing) / drawn) : "–"}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </Report>
  );
}
