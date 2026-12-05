import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { StorePushRead } from "@/api/generated/hoard.schemas";
import { useListStorePushes } from "@/api/generated/stores/stores";
import { DataTable } from "@/components/DataTable";
import { pagedTable, usePaging } from "@/features/items/ItemList";
import { useStoreReason } from "@/features/stores/words";
import { Badge } from "@/ui/badge";
import type { AppColumnDef } from "@/ui/lib/table";
import { RelativeTime } from "@/ui/relative-time";
import { StatusMessage } from "@/ui/status-message";

/** What Hoard told a store it may sell, newest first: each push, how it
 *  stands, and why one was not taken, a page at a time. */
export function PushLog({ storeId }: { storeId: number }) {
  const { t } = useTranslation("stores");
  const reason = useStoreReason();
  const paging = usePaging();
  const pushes = useListStorePushes(storeId, paging.params);
  const columns = useMemo<AppColumnDef<StorePushRead>[]>(
    () => [
      {
        id: "listing",
        header: () => t("push.listing"),
        cell: ({ row }) => [row.original.title, row.original.sku].filter(Boolean).join(" · "),
      },
      {
        id: "location",
        header: () => t("push.location"),
        cell: ({ row }) => row.original.location,
      },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("push.quantity")}</div>,
        cell: ({ row }) => <div className="text-right tabular-nums">{row.original.quantity}</div>,
      },
      {
        id: "status",
        header: () => t("push.status"),
        cell: ({ row }) => (
          <div className="flex flex-col items-start gap-1">
            <Badge variant={row.original.status === "failed" ? "destructive" : "secondary"}>
              {t(`push.statuses.${row.original.status}`)}
            </Badge>
            {row.original.error && (
              <span className="text-xs text-muted-foreground">{reason(row.original.error)}</span>
            )}
          </div>
        ),
      },
      {
        id: "when",
        header: () => t("push.when"),
        cell: ({ row }) => (
          <RelativeTime date={row.original.pushed_at ?? row.original.created_at} />
        ),
      },
    ],
    [t, reason]
  );

  if (pushes.isError) return <StatusMessage onRetry={() => void pushes.refetch()} />;
  if (!pushes.data)
    return <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;
  const { items, total } = pushes.data;
  if (total === 0) return <p className="text-sm text-muted-foreground">{t("push.empty")}</p>;
  return (
    <DataTable
      shownFrom={{ location: "md", when: "sm" }}
      columns={columns}
      data={items}
      getRowId={(pushed) => String(pushed.id)}
      {...pagedTable({ paging, total })}
    />
  );
}
