import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ArrowLeft } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { UseLineRead, UseRead } from "@/api/generated/hoard.schemas";
import { deleteUse, getListUsesQueryKey, useReadUse } from "@/api/generated/uses/uses";
import { DataTable } from "@/components/DataTable";
import { RecordColumns } from "@/components/RecordColumns";
import { toast } from "@/components/Toaster";
import { useMovementLabels } from "@/features/adjustments/labels";
import { ItemFacts } from "@/features/items/ItemHeader";
import { ExpiryBadge } from "@/features/items/lots";
import { useSettingsNames } from "@/features/settings/names";
import { UseDialog } from "@/features/uses/UseDialog";
import { useDoneSummary } from "@/features/uses/UsesPage";
import { errorMessage } from "@/lib/errors";
import { useMemberNames } from "@/lib/members";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ReadField } from "@/ui/layouts/editing";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/** A use's line as its table shows it: the line, and its words. */
type LineRow = { line: UseLineRead; index: number; item: string; for: string; quantity: string };

/** What a use drew: each item, what for, how much, and from which lot. */
function LinesTable({ use }: { use: UseRead }) {
  const { t } = useTranslation("kits");
  const { item, quantity } = useMovementLabels();
  const { unit } = useSettingsNames();
  const kitName = (kitId: number) => use.kits.find((one) => one.kit_id === kitId)?.name ?? "";
  const rows = use.lines.map(
    (line, index): LineRow => ({
      line,
      index,
      item: item(line.item),
      for: line.kit_id === null ? t("uses.lines.extra") : kitName(line.kit_id),
      quantity: [quantity(line.quantity), unit(line.tracking_unit_id)].filter(Boolean).join(" "),
    })
  );
  const columns = useMemo<AppColumnDef<LineRow>[]>(
    () => [
      { id: "item", header: () => t("uses.lines.item"), cell: ({ row }) => row.original.item },
      { id: "for", header: () => t("uses.lines.for"), cell: ({ row }) => row.original.for },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("uses.lines.quantity")}</div>,
        cell: ({ row }) => <div className="text-right tabular-nums">{row.original.quantity}</div>,
      },
      {
        id: "lot",
        header: () => t("uses.lines.lot"),
        cell: ({ row }) => {
          const { lot, assumed } = row.original.line;
          if (!lot) return <span className="text-muted-foreground">{t("uses.lines.noLot")}</span>;
          return (
            <span className="inline-flex flex-wrap items-center gap-2">
              <Link
                to="/stock/lots/$lotId"
                params={{ lotId: String(lot.id) }}
                className="underline-offset-4 hover:underline"
              >
                {lot.number}
              </Link>
              {assumed && (
                <Badge variant="outline" title={t("uses.lines.assumedHint")}>
                  {t("uses.lines.assumed")}
                </Badge>
              )}
              {lot.expiry && <ExpiryBadge expiry={lot.expiry} />}
            </span>
          );
        },
      },
    ],
    [t]
  );
  return (
    <DataTable
      shownFrom={{ for: "sm" }}
      columns={columns}
      data={rows}
      // A use's lines are read in order, and never move.
      getRowId={(row) => String(row.index)}
    />
  );
}

/** A use on its own page: its day, where, who, what it did and drew, and, to
 *  a member who sees costs, what that cost. */
export function UsePage({ useId }: { useId: number }) {
  const { t } = useTranslation("kits");
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, location } = useMovementLabels();
  const done = useDoneSummary();
  const { data: use, error, refetch } = useReadUse(useId);
  const memberName = useMemberNames([use?.member_ref]);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const remove = useMutation({ mutationFn: () => deleteUse(useId) });

  if (error)
    return (
      <StatusMessage
        title={errorMessage(error, t, "uses.notFound")}
        onRetry={() => void refetch()}
      />
    );
  if (!use) return <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <Link
          to="/stock/uses"
          className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
        >
          <ArrowLeft aria-hidden className="size-4" />
          {t("uses.back")}
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xl font-semibold tracking-tight">
            {t("uses.heading", { date: date(use.dated_on) })}
          </h2>
          {!read_only && (
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" onClick={() => setEditing(true)}>
                {t("uses.edit")}
              </Button>
              <Button variant="outline" onClick={() => setDeleting(true)}>
                {t("uses.delete")}
              </Button>
            </div>
          )}
        </div>
      </div>
      <ItemFacts
        facts={[
          [t("uses.location"), location(use.location_id)],
          [t("uses.done"), done(use.kits)],
          [t("uses.member"), use.member_ref && memberName(use.member_ref)],
          [t("uses.cost"), seesCosts && use.cost !== null && money(use.cost)],
        ]}
      />
      {(use.lines.length > 0 || use.notes) && (
        <RecordColumns
          main={use.lines.length > 0 && <LinesTable use={use} />}
          side={
            use.notes ? (
              <ReadField label={t("uses.notes")}>
                <p className="text-sm whitespace-pre-wrap">{use.notes}</p>
              </ReadField>
            ) : undefined
          }
        />
      )}
      <UseDialog
        use={use}
        open={editing}
        onOpenChange={setEditing}
        onSaved={() => void refetch()}
      />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("uses.deleteTitle")}
        description={t("uses.deleteBody")}
        confirmLabel={t("uses.delete")}
        isLoading={remove.isPending}
        onConfirm={async () => {
          try {
            await remove.mutateAsync();
            await queryClient.invalidateQueries({ queryKey: getListUsesQueryKey() });
            toast.success(t("uses.deleted"));
            void navigate({ to: "/stock/uses" });
          } catch (failed) {
            setDeleting(false);
            toast.error(errorMessage(failed, t, "uses.deleteFailed"));
          }
        }}
      />
    </div>
  );
}
