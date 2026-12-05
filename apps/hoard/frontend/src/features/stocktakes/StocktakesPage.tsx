import { keepPreviousData } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ClipboardList, Plus } from "lucide-react";
import { type ReactNode, useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { StocktakeListed, StocktakeRead } from "@/api/generated/hoard.schemas";
import { useListStocktakes } from "@/api/generated/stocktakes/stocktakes";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { pagedTable, usePaging } from "@/features/items/ItemList";
import { StocktakeDialog } from "@/features/stocktakes/StocktakeDialog";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { numberFormat } from "@/ui/lib/intl";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/** How far a stocktake has got, and how accurate it was: "3 of 5 counted ·
 *  67% accurate", in the reader's words. */
export function useStocktakeProgress(): (stocktake: StocktakeListed | StocktakeRead) => string {
  const { t, i18n } = useTranslation("movements");
  const locale = i18n.resolvedLanguage;
  const percent = useMemo(
    () => numberFormat(locale, { style: "percent", maximumFractionDigits: 1 }),
    [locale]
  );
  return useCallback(
    (stocktake) => {
      const counted = t("stocktakes.counted", {
        confirmed: stocktake.confirmed_count,
        count: stocktake.row_count,
      });
      return stocktake.accuracy === null || stocktake.accuracy === undefined
        ? counted
        : t("stocktakes.progress", {
            counted,
            accuracy: percent.format(stocktake.accuracy as Intl.StringNumericLiteral),
          });
    },
    [t, percent]
  );
}

/** The stocktakes list, under Stock: the latest first, and starting one. */
export function StocktakesPage() {
  const { t } = useTranslation("movements");
  const navigate = useNavigate();
  const { read_only } = useSession();
  const { date, location, category } = useMovementLabels();
  const progress = useStocktakeProgress();
  const paging = usePaging();
  const [starting, setStarting] = useState(false);
  const stocktakes = useListStocktakes(
    { ...paging.params },
    { query: { placeholderData: keepPreviousData } }
  );
  const columns = useMemo<AppColumnDef<StocktakeListed>[]>(
    () => [
      {
        id: "date",
        header: () => t("hoard:common.date"),
        cell: ({ row }) => (
          <Link
            to="/stock/stocktakes/$stocktakeId"
            params={{ stocktakeId: String(row.original.id) }}
            className="font-medium underline-offset-4 hover:underline"
          >
            {date(row.original.dated_on)}
          </Link>
        ),
      },
      {
        id: "kind",
        header: () => t("stocktakes.kind"),
        cell: ({ row }) =>
          [
            t(`stocktakes.kinds.${row.original.kind}`),
            category(row.original.category_id),
            row.original.sample_size === null
              ? ""
              : t("stocktakes.sample", { count: row.original.sample_size }),
          ]
            .filter(Boolean)
            .join(" · "),
      },
      {
        id: "location",
        header: () => t("hoard:common.location"),
        cell: ({ row }) => location(row.original.location_id),
      },
      {
        id: "progress",
        header: () => t("stocktakes.progressLabel"),
        cell: ({ row }) => (
          <span className="inline-flex flex-wrap items-center gap-2">
            {progress(row.original)}
            {row.original.finished && <Badge variant="secondary">{t("stocktakes.finished")}</Badge>}
          </span>
        ),
      },
    ],
    [t, date, category, location, progress]
  );

  const start = (
    <Button onClick={() => setStarting(true)} disabled={read_only}>
      <Plus aria-hidden />
      {t("stocktakes.add")}
    </Button>
  );

  let body: ReactNode;
  if (stocktakes.isError) body = <StatusMessage onRetry={() => void stocktakes.refetch()} />;
  else if (!stocktakes.data)
    body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (stocktakes.data.total === 0)
    body = (
      <StatusMessage
        icon={<ClipboardList />}
        title={t("stocktakes.emptyTitle")}
        description={t("stocktakes.emptyBody")}
        action={start}
      />
    );
  else
    body = (
      <DataTable
        shownFrom={{ kind: "sm", location: "sm" }}
        columns={columns}
        data={stocktakes.data.items}
        getRowId={(stocktake) => String(stocktake.id)}
        {...pagedTable({ paging, total: stocktakes.data.total })}
      />
    );

  return (
    <section className="flex flex-col gap-4">
      {stocktakes.data?.total ? <div className="flex justify-end">{start}</div> : null}
      {body}
      <StocktakeDialog
        open={starting}
        onOpenChange={setStarting}
        onStarted={(started) =>
          void navigate({
            to: "/stock/stocktakes/$stocktakeId",
            params: { stocktakeId: String(started.id) },
          })
        }
      />
    </section>
  );
}
