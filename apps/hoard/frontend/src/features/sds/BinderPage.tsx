import { Link } from "@tanstack/react-router";
import { Printer } from "lucide-react";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { SdsEntryRead } from "@/api/generated/hoard.schemas";
import { useReadSdsBinder } from "@/api/generated/sds/sds";
import { DataTable } from "@/components/DataTable";
import { ConsentNotice } from "@/features/documents/DocumentsSection";
import { useQuantity } from "@/features/items/format";
import { SdsMissingBadge } from "@/features/sds/SdsSection";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { formatDate } from "@/ui/lib/formatDate";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/**
 * The safety data sheet binder: every material that needs a sheet or has one,
 * active ones first and those no longer used apart, each with its sheets and
 * when they were revised, what is on hand and where, and whether it is
 * missing a sheet or its newest is due for review. It prints as the binder's
 * index.
 */
export function BinderPage() {
  const { t } = useTranslation("sds");
  const { data: binder, error, refetch } = useReadSdsBinder();
  const retry = () => void refetch();
  if (error)
    return <StatusMessage title={errorMessage(error, t, "binder.failed")} onRetry={retry} />;
  if (!binder) return <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;
  const active = binder.entries.filter((entry) => entry.status === "active");
  const archived = binder.entries.filter((entry) => entry.status !== "active");
  const missing = active.filter((entry) => entry.missing).length;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-col gap-1">
          <h2 className="text-xl font-semibold tracking-tight">{t("binder.title")}</h2>
          <p className="text-sm text-muted-foreground">{t("binder.description")}</p>
          {missing > 0 && (
            <p className="text-sm font-medium">{t("binder.missingCount", { count: missing })}</p>
          )}
        </div>
        <Button variant="secondary" className="print:hidden" onClick={() => window.print()}>
          <Printer aria-hidden />
          {t("binder.print")}
        </Button>
      </div>
      {!binder.named && (
        <div className="print:hidden">
          <ConsentNotice onGranted={retry} />
        </div>
      )}
      {active.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("binder.empty")}</p>
      ) : (
        <BinderTable entries={active} />
      )}
      {archived.length > 0 && (
        <div className="flex flex-col gap-2">
          <h3 className="text-sm font-medium">{t("binder.archived")}</h3>
          <BinderTable entries={archived} />
        </div>
      )}
    </div>
  );
}

function BinderTable({ entries }: { entries: SdsEntryRead[] }) {
  const { t } = useTranslation("sds");
  const names = useSettingsNames();
  const quantity = useQuantity();
  const columns = useMemo<AppColumnDef<SdsEntryRead>[]>(
    () => [
      {
        id: "material",
        header: () => t("binder.material"),
        cell: ({ row }) => (
          <span className="inline-flex flex-wrap items-center gap-2">
            <Link
              to="/stock/materials/$materialId"
              params={{ materialId: String(row.original.material_id) }}
              className="font-medium underline-offset-4 hover:underline"
            >
              {row.original.name}
            </Link>
            {row.original.missing && <SdsMissingBadge />}
            {row.original.old && <Badge variant="outline">{t("old")}</Badge>}
          </span>
        ),
      },
      {
        id: "category",
        header: () => t("binder.category"),
        cell: ({ row }) => names.category(row.original.category_id),
      },
      {
        id: "sheets",
        header: () => t("binder.sheets"),
        cell: ({ row }) =>
          row.original.sheets.length === 0 ? (
            <span className="text-muted-foreground">{t("binder.none")}</span>
          ) : (
            <ul className="flex flex-col gap-0.5">
              {row.original.sheets.map((sheet) => (
                <li key={sheet.id}>
                  {sheet.name ?? t("binder.unnamed")}
                  <span className="text-muted-foreground">
                    {" · "}
                    {sheet.revised_on
                      ? t("revised", { date: formatDate(sheet.revised_on) })
                      : t("undated")}
                  </span>
                </li>
              ))}
            </ul>
          ),
      },
      {
        id: "on_hand",
        header: () => <div className="text-right">{t("binder.onHand")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {[quantity(row.original.on_hand), names.unit(row.original.tracking_unit_id)]
              .filter(Boolean)
              .join(" ")}
          </div>
        ),
      },
      {
        id: "stocked_at",
        header: () => t("binder.stockedAt"),
        cell: ({ row }) =>
          row.original.stocked_at.map((id) => names.location(id)).join(", ") || "—",
      },
    ],
    [t, names, quantity]
  );
  return (
    <DataTable
      shownFrom={{ category: "md", on_hand: "sm", stocked_at: "md" }}
      columns={columns}
      data={entries}
      getRowId={(entry) => String(entry.material_id)}
    />
  );
}
