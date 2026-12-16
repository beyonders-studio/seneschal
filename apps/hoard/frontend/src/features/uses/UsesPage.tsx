import { keepPreviousData } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ClipboardCheck, Plus } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { UseKitRead, UseSummary } from "@/api/generated/hoard.schemas";
import { useListKits } from "@/api/generated/kits/kits";
import { useListUses } from "@/api/generated/uses/uses";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { type PagedTable, pagedTable, usePaging } from "@/features/items/ItemList";
import { UseDialog } from "@/features/uses/UseDialog";
import { useMemberNames } from "@/lib/members";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/** What a use did, such as "2 × Brazilian wax, 1 × Brow wax". */
export function useDoneSummary(): (kits: UseKitRead[]) => string {
  const { t } = useTranslation("kits");
  return (kits) =>
    kits.length
      ? kits.map((one) => t("uses.doneItem", { count: one.count, name: one.name })).join(", ")
      : t("uses.nothingDone");
}

/** Uses, each opening its page: its day, where, what it used, who used it,
 *  and how many lines it drew. With `paged`, a list the server pages. */
export function UsesTable({ uses, paged }: { uses: UseSummary[]; paged?: PagedTable }) {
  const { t } = useTranslation("kits");
  const { date, location } = useMovementLabels();
  const done = useDoneSummary();
  const memberName = useMemberNames(uses.map((use) => use.member_ref));
  const columns = useMemo<AppColumnDef<UseSummary>[]>(
    () => [
      {
        id: "date",
        header: () => t("uses.date"),
        cell: ({ row }) => (
          <Link
            to="/stock/uses/$useId"
            params={{ useId: String(row.original.id) }}
            className="font-medium underline-offset-4 hover:underline"
          >
            {date(row.original.dated_on)}
          </Link>
        ),
      },
      {
        id: "location",
        header: () => t("uses.location"),
        cell: ({ row }) => location(row.original.location_id),
      },
      { id: "done", header: () => t("uses.done"), cell: ({ row }) => done(row.original.kits) },
      {
        id: "member",
        header: () => t("uses.member"),
        cell: ({ row }) => (row.original.member_ref ? memberName(row.original.member_ref) : ""),
      },
      {
        id: "drawn",
        header: () => <div className="text-right">{t("uses.drawn")}</div>,
        cell: ({ row }) => <div className="text-right tabular-nums">{row.original.drawn}</div>,
      },
    ],
    [t, date, location, done, memberName]
  );
  return (
    <DataTable
      shownFrom={{ location: "md", done: "sm", member: "md" }}
      columns={columns}
      data={uses}
      getRowId={(use) => String(use.id)}
      {...paged}
    />
  );
}

/** Stock › Kits done: every use, the latest first, and recording one. */
export function UsesPage() {
  const { t } = useTranslation("kits");
  const navigate = useNavigate();
  const { read_only } = useSession();
  const paging = usePaging();
  const [recording, setRecording] = useState(false);
  const uses = useListUses({ ...paging.params }, { query: { placeholderData: keepPreviousData } });
  const kits = useListKits();

  const record = (
    <Button onClick={() => setRecording(true)} disabled={read_only}>
      <Plus aria-hidden />
      {t("uses.record")}
    </Button>
  );

  let body: ReactNode;
  if (uses.isError) body = <StatusMessage onRetry={() => void uses.refetch()} />;
  else if (!uses.data) body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (uses.data.total === 0)
    body = (
      <StatusMessage
        icon={<ClipboardCheck />}
        title={t("uses.emptyTitle")}
        description={kits.data?.items.length === 0 ? t("uses.noKits") : t("uses.emptyBody")}
        action={kits.data?.items.length === 0 ? undefined : record}
      />
    );
  else
    body = (
      <UsesTable uses={uses.data.items} paged={pagedTable({ paging, total: uses.data.total })} />
    );

  return (
    <section className="flex flex-col gap-4">
      {uses.data?.total ? <div className="flex justify-end">{record}</div> : null}
      {body}
      <UseDialog
        open={recording}
        onOpenChange={setRecording}
        onSaved={(saved) =>
          void navigate({ to: "/stock/uses/$useId", params: { useId: String(saved.id) } })
        }
      />
    </section>
  );
}
