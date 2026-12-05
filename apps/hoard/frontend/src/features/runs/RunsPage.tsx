import { keepPreviousData } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Factory, Plus } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { RunStatus, type RunSummary } from "@/api/generated/hoard.schemas";
import { useListRuns } from "@/api/generated/runs/runs";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { type PagedTable, pagedTable, usePaging } from "@/features/items/ItemList";
import { RunDialog } from "@/features/runs/RunDialog";
import { useMemberNames } from "@/lib/members";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import type { AppColumnDef } from "@/ui/lib/table";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";

/** The filter that shows every run. */
const ALL = "all";

const isStatus = (value: string): value is RunStatus => value in RunStatus;

/** A run's status, and whether it is uncosted. */
export function RunBadges({ run }: { run: Pick<RunSummary, "status" | "uncosted"> }) {
  const { t } = useTranslation("production");
  return (
    <span className="inline-flex flex-wrap gap-2">
      <Badge variant={run.status === "completed" ? "outline" : "secondary"}>
        {t(`runs.status.${run.status}`)}
      </Badge>
      {run.uncosted && <Badge variant="warning">{t("runs.uncosted")}</Badge>}
    </span>
  );
}

/** Runs, each opening its page: what it makes, its status, what it planned
 *  and made, its deadline and who it is assigned to, and to a member who sees
 *  costs, its cost. With `paged`, a list the server pages. */
export function RunsTable({ runs, paged }: { runs: RunSummary[]; paged?: PagedTable }) {
  const { t } = useTranslation("production");
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, item, quantity } = useMovementLabels();
  const memberName = useMemberNames(runs.map((run) => run.assignee_ref));
  const columns = useMemo<AppColumnDef<RunSummary>[]>(
    () => [
      {
        id: "code",
        header: () => t("runs.code"),
        cell: ({ row }) => (
          <Link
            to="/production/runs/$runId"
            params={{ runId: String(row.original.id) }}
            className="font-medium whitespace-nowrap underline-offset-4 hover:underline"
          >
            {row.original.code}
          </Link>
        ),
      },
      { id: "making", header: () => t("runs.making"), cell: ({ row }) => item(row.original.item) },
      {
        id: "status",
        header: () => t("runs.statusLabel"),
        cell: ({ row }) => <RunBadges run={row.original} />,
      },
      {
        id: "planned",
        header: () => <div className="text-right">{t("runs.planned")}</div>,
        cell: ({ row }) => (
          <div className="text-right tabular-nums">
            {quantity(row.original.planned_quantity ?? row.original.planned_batches)}
          </div>
        ),
      },
      {
        id: "actual",
        header: () => <div className="text-right">{t("runs.actual")}</div>,
        cell: ({ row }) => (
          <div className="text-right tabular-nums">
            {row.original.actual_quantity === null ? "" : quantity(row.original.actual_quantity)}
          </div>
        ),
      },
      {
        id: "deadline",
        header: () => t("runs.deadline"),
        cell: ({ row }) => (row.original.deadline_on ? date(row.original.deadline_on) : ""),
      },
      {
        id: "assignee",
        header: () => t("runs.assignee"),
        cell: ({ row }) => (row.original.assignee_ref ? memberName(row.original.assignee_ref) : ""),
      },
      ...(seesCosts
        ? [
            {
              id: "cost",
              header: () => <div className="text-right">{t("hoard:common.cost")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">
                  {row.original.cost ? money(row.original.cost) : ""}
                </div>
              ),
            } satisfies AppColumnDef<RunSummary>,
          ]
        : []),
    ],
    [t, seesCosts, money, date, item, quantity, memberName]
  );
  return (
    <DataTable
      shownFrom={{ planned: "md", actual: "sm", deadline: "sm", assignee: "md", cost: "md" }}
      columns={columns}
      data={runs}
      getRowId={(run) => String(run.id)}
      {...paged}
    />
  );
}

/** The production runs list, under Production: those not completed first,
 *  filtered by status, and opening one. */
export function RunsPage() {
  const { t } = useTranslation("production");
  const navigate = useNavigate();
  const { read_only } = useSession();
  const [status, setStatus] = useState<RunStatus | null>(null);
  const paging = usePaging();
  const [adding, setAdding] = useState(false);
  const runs = useListRuns(
    { ...paging.params, ...(status ? { status } : {}) },
    { query: { placeholderData: keepPreviousData } }
  );

  const add = (
    <Button onClick={() => setAdding(true)} disabled={read_only}>
      <Plus aria-hidden />
      {t("runs.add")}
    </Button>
  );

  let body: ReactNode;
  if (runs.isError) body = <StatusMessage onRetry={() => void runs.refetch()} />;
  else if (!runs.data) body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (runs.data.total === 0 && !status && !runs.isPlaceholderData)
    body = (
      <StatusMessage
        icon={<Factory />}
        title={t("runs.emptyTitle")}
        description={t("runs.emptyBody")}
        action={add}
      />
    );
  else
    body = (
      <RunsTable runs={runs.data.items} paged={pagedTable({ paging, total: runs.data.total })} />
    );

  return (
    <section className="flex flex-col gap-4">
      {runs.data?.total || status ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Select
            value={status ?? ALL}
            onValueChange={(next) => {
              setStatus(isStatus(next) ? next : null);
              paging.setPage(1);
            }}
          >
            <SelectTrigger className="w-48" aria-label={t("runs.filter")}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t("runs.all")}</SelectItem>
              {Object.values(RunStatus).map((one) => (
                <SelectItem key={one} value={one}>
                  {t(`runs.status.${one}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {add}
        </div>
      ) : null}
      {body}
      <RunDialog
        open={adding}
        onOpenChange={setAdding}
        onSaved={(saved) =>
          void navigate({ to: "/production/runs/$runId", params: { runId: String(saved.id) } })
        }
      />
    </section>
  );
}
