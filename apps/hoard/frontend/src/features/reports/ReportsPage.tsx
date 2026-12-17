import { FileLink } from "@seneschal/app/files";
import { Link } from "@tanstack/react-router";
import { Download } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { useExportRecords } from "@/api/generated/export/export";
import {
  ExportFormat,
  ExportKind,
  JobState,
  type ReportReorderRow,
  type ReportValuationRow,
} from "@/api/generated/hoard.schemas";
import { useReadReorderReport, useReadValuationReport } from "@/api/generated/reports/reports";
import { DataTable } from "@/components/DataTable";
import { JobProgress } from "@/components/JobProgress";
import { toast } from "@/components/Toaster";
import { useQuantity } from "@/features/items/format";
import { CostOfGoodsSection, Figure, Report } from "@/features/reports/CostOfGoodsSection";
import { errorMessage } from "@/lib/errors";
import { jobFinished, jobResultUrl, useJob } from "@/lib/jobs";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/** Reports on stock, inside an initiative: what to reorder beside what the
 *  stock is worth (for those who see costs), reports over a period, and
 *  every record to download. */
export function ReportsPage() {
  const seesCosts = useSeesCosts();
  return (
    <div className="flex flex-col gap-10">
      <div className="grid items-start gap-8 canvas-lg:grid-cols-2">
        <ReorderReport />
        {seesCosts && <ValuationReport />}
      </div>
      <CostOfGoodsSection />
      <ExportLinks />
    </div>
  );
}

/** A record's name, opening its page. */
function RecordLink({ row }: { row: ReportReorderRow }) {
  const className = "hover:underline";
  if (row.kind === "material")
    return (
      <Link
        to="/stock/materials/$materialId"
        params={{ materialId: String(row.id) }}
        className={className}
      >
        {row.name}
      </Link>
    );
  if (row.kind === "base")
    return (
      <Link to="/stock/bases/$baseId" params={{ baseId: String(row.id) }} className={className}>
        {row.name}
      </Link>
    );
  return (
    <Link
      to="/stock/products/$productId"
      params={{ productId: String(row.id) }}
      className={className}
    >
      {row.name}
    </Link>
  );
}

/** What a report shows while it loads or fails, or when it holds nothing. */
function useReportState() {
  const { t } = useTranslation("reports");
  return (
    query: { isError: boolean; error: unknown; refetch: () => unknown; data?: unknown },
    empty: boolean,
    emptyText: string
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
    if (empty) return <p className="text-sm text-muted-foreground">{emptyText}</p>;
    return null;
  };
}

function ReorderReport() {
  const { t } = useTranslation("reports");
  const quantity = useQuantity();
  const query = useReadReorderReport();
  const columns = useMemo<AppColumnDef<ReportReorderRow>[]>(() => {
    const amount = (value: string, unit: string | null) =>
      `${quantity(value)}${unit ? ` ${unit}` : ""}`;
    return [
      {
        id: "name",
        header: () => t("hoard:common.name"),
        cell: ({ row }) => <RecordLink row={row.original} />,
      },
      {
        id: "kind",
        header: () => t("reorder.kind"),
        cell: ({ row }) => t(`reorder.kinds.${row.original.kind}`),
      },
      {
        id: "onHand",
        header: () => <Figure>{t("hoard:common.onHand")}</Figure>,
        cell: ({ row }) => <Figure>{amount(row.original.on_hand, row.original.unit)}</Figure>,
      },
      {
        id: "limit",
        header: () => <Figure>{t("hoard:common.lowStockLimit")}</Figure>,
        cell: ({ row }) => (
          <Figure>{amount(row.original.low_stock_limit, row.original.unit)}</Figure>
        ),
      },
    ];
  }, [t, quantity]);
  const state = useReportState()(query, query.data?.items.length === 0, t("reorder.empty"));
  return (
    <Report title={t("reorder.title")} description={t("reorder.description")} level={2}>
      {state ?? (
        <DataTable
          shownFrom={{ kind: "sm" }}
          columns={columns}
          data={query.data?.items ?? []}
          getRowId={(row) => `${row.kind}-${row.id}`}
        />
      )}
    </Report>
  );
}

function ValuationReport() {
  const { t } = useTranslation("reports");
  const quantity = useQuantity();
  const money = useMoney();
  const query = useReadValuationReport();
  const columns = useMemo<AppColumnDef<ReportValuationRow>[]>(
    () => [
      {
        id: "name",
        header: () => t("hoard:common.name"),
        cell: ({ row }) => {
          const attributes = Object.values(row.original.attributes).join(", ");
          return (
            <>
              {row.original.name}
              {attributes && (
                <span className="ms-2 text-sm text-muted-foreground">{attributes}</span>
              )}
            </>
          );
        },
      },
      {
        id: "onHand",
        header: () => <Figure>{t("hoard:common.onHand")}</Figure>,
        cell: ({ row }) => <Figure>{quantity(row.original.on_hand)}</Figure>,
      },
      {
        id: "averageCost",
        header: () => <Figure>{t("valuation.averageCost")}</Figure>,
        cell: ({ row }) => <Figure>{money(row.original.average_cost, { exact: true })}</Figure>,
      },
      {
        id: "value",
        header: () => <Figure>{t("valuation.value")}</Figure>,
        cell: ({ row }) => <Figure>{money(row.original.value)}</Figure>,
      },
    ],
    [t, quantity, money]
  );
  const { data } = query;
  const state = useReportState()(query, false, "");
  return (
    <Report
      title={t("valuation.title")}
      description={t("valuation.description")}
      level={2}
      actions={
        data && (
          <p className="flex items-baseline gap-2">
            <span className="text-sm text-muted-foreground">{t("valuation.total")}</span>
            <span className="text-2xl font-semibold tabular-nums">{money(data.total)}</span>
          </p>
        )
      }
    >
      {state ??
        (data?.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("valuation.empty")}</p>
        ) : (
          <DataTable
            shownFrom={{ onHand: "sm", averageCost: "sm" }}
            columns={columns}
            data={data?.items ?? []}
            getRowId={(item) => String(item.item_id)}
          />
        ))}
    </Report>
  );
}

/** The catalogue's kinds, which export as spreadsheets that import back:
 *  CSV only. */
const CATALOGUE: ExportKind[] = [
  ExportKind.materials,
  ExportKind.bases,
  ExportKind.products,
  ExportKind.recipes,
];

/** Every kind of record to export, side by side as many as fit. */
function ExportLinks() {
  const { t } = useTranslation("reports");
  return (
    <section aria-labelledby="reports-export">
      <Card>
        <CardHeader>
          <CardTitle>
            <h2 id="reports-export">{t("export.title")}</h2>
          </CardTitle>
          <CardDescription>{t("export.description")}</CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="grid grid-cols-fill-80 gap-x-8">
            {Object.values(ExportKind).map((kind) => (
              <ExportRow key={kind} kind={kind} />
            ))}
          </ul>
        </CardContent>
      </Card>
    </section>
  );
}

/** One kind's exports: a button per format starts one, which shows its
 *  progress and then offers its file. */
function ExportRow({ kind }: { kind: ExportKind }) {
  const { t } = useTranslation("reports");
  const [started, setStarted] = useState<{ id: number; format: ExportFormat } | null>(null);
  const start = useExportRecords({
    mutation: {
      onSuccess: (job, { params }) =>
        setStarted({ id: job.id, format: params?.format ?? ExportFormat.csv }),
      onError: (error) => toast.error(errorMessage(error, t, "export.startFailed")),
    },
  });
  const { data: job, error, isError } = useJob(started?.id ?? null);
  const name = t(`export.kinds.${kind}`);
  const working = start.isPending || (started !== null && !isError && !jobFinished(job));
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 border-b py-2">
      <span>{name}</span>
      <span className="flex flex-wrap items-center gap-2">
        {isError && (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(error, t, "export.startFailed")}
          </p>
        )}
        {job && job.state !== JobState.done && <JobProgress job={job} />}
        {job?.state === JobState.done && started && (
          <Button asChild size="sm">
            <FileLink
              path={jobResultUrl(job.id)}
              fileName={job.file_name ?? undefined}
              onFailed={(error) => toast.error(errorMessage(error, t, "export.downloadFailed"))}
              aria-label={t("export.download", {
                kind: name,
                format: t(`export.formats.${started.format}`),
              })}
            >
              <Download aria-hidden />
              {t("export.downloadReady")}
            </FileLink>
          </Button>
        )}
        {(CATALOGUE.includes(kind) ? [ExportFormat.csv] : Object.values(ExportFormat)).map(
          (format) => (
            <Button
              key={format}
              variant="outline"
              size="sm"
              disabled={working}
              onClick={() => start.mutate({ kind, params: { format } })}
              aria-label={t("export.start", { kind: name, format: t(`export.formats.${format}`) })}
            >
              {t(`export.formats.${format}`)}
            </Button>
          )
        )}
      </span>
    </li>
  );
}
