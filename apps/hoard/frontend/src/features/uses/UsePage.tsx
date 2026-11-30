import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ArrowLeft } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { UseRead } from "@/api/generated/hoard.schemas";
import { deleteUse, getListUsesQueryKey, useReadUse } from "@/api/generated/uses/uses";
import { toast } from "@/components/Toaster";
import { useMovementLabels } from "@/features/adjustments/labels";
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
import { StatusMessage } from "@/ui/status-message";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/ui/table";

/** What a use drew: each item, what for, how much, and from which lot. */
function LinesTable({ use }: { use: UseRead }) {
  const { t } = useTranslation("kits");
  const { item, quantity } = useMovementLabels();
  const { unit } = useSettingsNames();
  const kitName = (kitId: number) => use.kits.find((one) => one.kit_id === kitId)?.name ?? "";
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{t("uses.lines.item")}</TableHead>
          <TableHead>{t("uses.lines.for")}</TableHead>
          <TableHead className="text-right">{t("uses.lines.quantity")}</TableHead>
          <TableHead>{t("uses.lines.lot")}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {use.lines.map((line, index) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: a use's lines are read in order, and never move.
          <TableRow key={index}>
            <TableCell>{item(line.item)}</TableCell>
            <TableCell>
              {line.kit_id === null ? t("uses.lines.extra") : kitName(line.kit_id)}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {[quantity(line.quantity), unit(line.tracking_unit_id)].filter(Boolean).join(" ")}
            </TableCell>
            <TableCell>
              {line.lot ? (
                <span className="inline-flex flex-wrap items-center gap-2">
                  <Link
                    to="/stock/lots/$lotId"
                    params={{ lotId: String(line.lot.id) }}
                    className="underline-offset-4 hover:underline"
                  >
                    {line.lot.number}
                  </Link>
                  {line.assumed && (
                    <Badge variant="outline" title={t("uses.lines.assumedHint")}>
                      {t("uses.lines.assumed")}
                    </Badge>
                  )}
                  {line.lot.expiry && <ExpiryBadge expiry={line.lot.expiry} />}
                </span>
              ) : (
                <span className="text-muted-foreground">{t("uses.lines.noLot")}</span>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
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

  const facts: [string, string][] = [
    [t("uses.location"), location(use.location_id)],
    [t("uses.done"), done(use.kits)],
    ...(use.member_ref ? [[t("uses.member"), memberName(use.member_ref)] as [string, string]] : []),
    ...(seesCosts && use.cost !== null
      ? [[t("uses.cost"), money(use.cost)] as [string, string]]
      : []),
  ];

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
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        {facts.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {use.lines.length > 0 && <LinesTable use={use} />}
      {use.notes && (
        <section className="flex flex-col gap-2">
          <h3 className="text-base font-semibold">{t("uses.notes")}</h3>
          <p className="text-sm whitespace-pre-wrap">{use.notes}</p>
        </section>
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
