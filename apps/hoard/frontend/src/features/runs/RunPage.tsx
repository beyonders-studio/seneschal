import { FileImage } from "@seneschal/app/files";
import { ScanButton, useScanTarget } from "@seneschal/app/scan";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import {
  CircleCheck,
  Pause,
  Pencil,
  Play,
  RotateCcw,
  Timer,
  TimerReset,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { getListAdjustmentsQueryKey } from "@/api/generated/adjustments/adjustments";
import type {
  RunLineRead,
  RunLot,
  RunRead,
  RunShipped,
  TimerAction,
} from "@/api/generated/hoard.schemas";
import {
  getListRunsQueryKey,
  getReadRunQueryKey,
  useCompleteProductionRun,
  useDeleteProductionRun,
  useReadRun,
  useReopenRun,
  useStartRun,
  useTimeRun,
  useUpdateRunLine,
} from "@/api/generated/runs/runs";
import { scanCode } from "@/api/generated/scans/scans";
import { DataTable } from "@/components/DataTable";
import { RecordColumns } from "@/components/RecordColumns";
import { toast } from "@/components/Toaster";
import { today, useMovementLabels } from "@/features/adjustments/labels";
import { DocumentsSection } from "@/features/documents/DocumentsSection";
import { fromField, inField } from "@/features/items/format";
import { ItemFacts } from "@/features/items/ItemHeader";
import { StatusBadge } from "@/features/items/ItemList";
import { pictureUrl } from "@/features/items/ItemPicture";
import { RunDialog } from "@/features/runs/RunDialog";
import { RunBadges } from "@/features/runs/RunsPage";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useMemberNames } from "@/lib/members";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Alert, AlertDescription, AlertTitle } from "@/ui/alert";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { ReadField } from "@/ui/layouts/editing";
import type { AppColumnDef } from "@/ui/lib/table";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";

/** The lot choice that leaves a line to have one assumed. */
const ASSUMED = "assumed";

/** One production run, under Production: its figures, what it makes and
 *  consumes, from which lots, its notes and its recipe's method, its files,
 *  the order it was made for and the orders that shipped what it made;
 *  starting, completing and reopening it; and what it cost, its labour and
 *  what orders paid for a member who sees costs. */
export function RunPage({ runId }: { runId: number }) {
  const { t } = useTranslation("production");
  const run = useReadRun(runId);
  if (run.isError)
    return (
      <StatusMessage
        description={errorMessage(run.error, t, "runs.loadFailed")}
        backTo="/production/runs"
        backLabel={t("runs.back")}
      />
    );
  if (!run.data) return <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  return <Run run={run.data} />;
}

/** Keeps the run read as `next`, and refreshes what it changes elsewhere. */
function useSaved() {
  const queries = useQueryClient();
  return (next: RunRead) => {
    queries.setQueryData(getReadRunQueryKey(next.id), next);
    void queries.invalidateQueries({ queryKey: getListRunsQueryKey() });
    void queries.invalidateQueries({ queryKey: getListAdjustmentsQueryKey() });
  };
}

/** Sends a change to the run and keeps what it answers; whether it did. */
function useChange() {
  const { t } = useTranslation("production");
  const saved = useSaved();
  return async (making: Promise<RunRead>) => {
    try {
      saved(await making);
      return true;
    } catch (error) {
      toast.error(errorMessage(error, t, "runs.saveFailed"));
      return false;
    }
  };
}

function Run({ run }: { run: RunRead }) {
  const { t } = useTranslation("production");
  const queries = useQueryClient();
  const navigate = useNavigate();
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, location, item, quantity } = useMovementLabels();
  const memberName = useMemberNames([run.assignee_ref, run.created_by]);
  const [editing, setEditing] = useState(false);
  const [completing, setCompleting] = useState(false);
  const [reopening, setReopening] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const start = useStartRun();
  const reopen = useReopenRun();
  const remove = useDeleteProductionRun();
  const updateLine = useUpdateRunLine();
  const saved = useSaved();
  const change = useChange();
  const completed = run.status === "completed";

  /** Set the lot a scanned label names on the input line of its item. */
  const scanInput = async (text: string) => {
    let read: Awaited<ReturnType<typeof scanCode>>;
    try {
      read = await scanCode({ text, location_id: run.location_id });
    } catch (error) {
      toast.error(errorMessage(error, t, "runs.scanFailed"));
      return;
    }
    if (read.problems.includes("ambiguous")) {
      toast.error(t("runs.scanAmbiguous"));
      return;
    }
    for (const lot of read.lots) {
      const lines = run.lines.filter((line) => line.item.id === lot.item_id);
      const line = lines.find((each) => each.lot?.id !== lot.id) ?? lines[0];
      if (!line) continue;
      if (lot.on_hold) {
        toast.error(t("runs.scanOnHold", { lot: lot.number }));
        return;
      }
      const done = await change(
        updateLine.mutateAsync({ runId: run.id, lineId: line.id, data: { lot_id: lot.id } })
      );
      if (done) toast.success(t("runs.scanned", { lot: lot.number, item: item(line.item) }));
      return;
    }
    toast.error(t(read.lots.length ? "runs.scanNotInRun" : "runs.scanNoLot"));
  };

  useScanTarget(!completed && !read_only ? (text) => void scanInput(text) : null);

  const unknown = (text: string) => <span className="text-muted-foreground">{text}</span>;
  const costs: [string, ReactNode][] = [
    [
      t("runs.labourCost"),
      run.labour_cost ? money(run.labour_cost) : unknown(t("runs.figures.noLabour")),
    ],
    [t("runs.cost"), completed ? money(run.cost ?? "0") : unknown(t("runs.figures.notMade"))],
    [t("runs.unitCost"), completed && run.unit_cost && money(run.unit_cost, { exact: true })],
  ];

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <h2 className="text-xl font-semibold tracking-tight">
            {t("runs.title", { code: run.code })}
          </h2>
          <p className="text-sm text-muted-foreground">{item(run.item)}</p>
          {run.made_for && (
            <p className="text-sm">
              {t("runs.madeFor")}{" "}
              <Link
                to="/orders/$orderId"
                params={{ orderId: String(run.made_for.id) }}
                className="font-medium underline-offset-4 hover:underline"
              >
                {run.made_for.code}
              </Link>
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            {t("hoard:common.createdBy", { name: memberName(run.created_by) })}
          </p>
          {run.status === "in_progress" && <RunTimer run={run} />}
        </div>
        <div className="flex flex-wrap gap-2">
          {run.status === "not_started" && (
            <Button
              disabled={read_only || start.isPending}
              onClick={() => void change(start.mutateAsync({ runId: run.id, data: {} }))}
            >
              <Play aria-hidden />
              {t("runs.start")}
            </Button>
          )}
          {completed ? (
            <Button variant="outline" disabled={read_only} onClick={() => setReopening(true)}>
              <RotateCcw aria-hidden />
              {t("runs.reopen")}
            </Button>
          ) : (
            <Button disabled={read_only} onClick={() => setCompleting(true)}>
              <CircleCheck aria-hidden />
              {t("runs.complete")}
            </Button>
          )}
          <Button variant="outline" onClick={() => setEditing(true)} disabled={read_only}>
            <Pencil aria-hidden />
            {t("hoard:common.edit")}
          </Button>
          {!completed && (
            <Button variant="outline" onClick={() => setDeleting(true)} disabled={read_only}>
              <Trash2 aria-hidden />
              {t("hoard:common.delete")}
            </Button>
          )}
        </div>
      </div>

      {run.recipe_changed && !completed && (
        <Alert>
          <TriangleAlert aria-hidden />
          <AlertTitle>{t("runs.recipeChangedTitle")}</AlertTitle>
          <AlertDescription>{t("runs.recipeChangedBody")}</AlertDescription>
        </Alert>
      )}

      {run.uncosted && (
        <Alert>
          <TriangleAlert aria-hidden />
          <AlertTitle>{t("runs.uncostedTitle")}</AlertTitle>
          <AlertDescription>{t("runs.uncostedBody")}</AlertDescription>
        </Alert>
      )}

      <ItemFacts
        facts={[
          [t("runs.statusLabel"), <RunBadges key="status" run={run} />],
          [
            t("runs.actual"),
            run.actual_quantity
              ? quantity(run.actual_quantity)
              : unknown(t("runs.figures.notMade")),
          ],
          [
            t("runs.planned"),
            run.planned_quantity
              ? quantity(run.planned_quantity)
              : unknown(t("runs.figures.unknown")),
          ],
          [t("runs.batches"), quantity(run.planned_batches)],
          [t("hoard:common.location"), location(run.location_id)],
          [t("runs.assignee"), run.assignee_ref && memberName(run.assignee_ref)],
          [t("runs.started"), run.started_on && date(run.started_on)],
          [t("runs.deadline"), run.deadline_on && date(run.deadline_on)],
          [t("runs.completed"), run.completed_on && date(run.completed_on)],
          [t("runs.expires"), run.expires_on && date(run.expires_on)],
          [t("runs.outputLot"), run.output_lot?.number],
          [t("runs.labour"), run.labour_minutes?.toString()],
        ]}
      />

      <RecordColumns
        main={
          <>
            <div className="flex flex-col gap-2">
              {!completed && !read_only && run.lines.length > 0 && (
                <div className="flex justify-end">
                  <ScanButton
                    size="sm"
                    label={t("runs.scanLot")}
                    onScan={(text) => void scanInput(text)}
                  />
                </div>
              )}
              {run.lines.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t("runs.lines.empty")}</p>
              ) : (
                <LinesTable run={run} />
              )}
            </div>
            {completed && (
              <section className="flex flex-col gap-2">
                <h3 className="text-lg font-semibold tracking-tight">{t("runs.shipped.title")}</h3>
                <ShippedTable shipped={run.shipped} />
              </section>
            )}
          </>
        }
        side={
          <>
            {seesCosts && <ItemFacts facts={costs} />}
            {run.notes && <Notes title={t("hoard:common.notes")}>{run.notes}</Notes>}
            {run.recipe_notes && <Notes title={t("runs.method")}>{run.recipe_notes}</Notes>}
            <ReadField label={t("documents:section.title")}>
              <DocumentsSection of="run" id={run.id} />
            </ReadField>
          </>
        }
      />

      <RunDialog open={editing} onOpenChange={setEditing} run={run} />
      <CompleteDialog
        run={run}
        open={completing}
        onOpenChange={setCompleting}
        onSaved={(next) => {
          saved(next);
          setCompleting(false);
        }}
      />
      <ConfirmDialog
        open={reopening}
        onOpenChange={setReopening}
        title={t("runs.reopenTitle", { code: run.code })}
        description={t("runs.reopenBody", { code: run.code })}
        confirmLabel={t("runs.reopen")}
        isLoading={reopen.isPending}
        onConfirm={async () => {
          await change(reopen.mutateAsync({ runId: run.id }));
          setReopening(false);
        }}
      />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("runs.deleteTitle", { code: run.code })}
        description={t("runs.deleteBody")}
        confirmLabel={t("hoard:common.delete")}
        destructive
        isLoading={remove.isPending}
        onConfirm={async () => {
          try {
            await remove.mutateAsync({ runId: run.id });
            void queries.invalidateQueries({ queryKey: getListRunsQueryKey() });
            void navigate({ to: "/production/runs" });
          } catch (error) {
            setDeleting(false);
            toast.error(errorMessage(error, t, "runs.deleteFailed"));
          }
        }}
      />
    </section>
  );
}

/** Notes under their label, as they were written. */
function Notes({ title, children }: { title: string; children: string }) {
  return (
    <ReadField label={title}>
      <p className="text-sm whitespace-pre-wrap">{children}</p>
    </ReadField>
  );
}

/** A line of a run as its table shows it: the line, and its words. */
type LineRow = {
  line: RunLineRead;
  item: string;
  quantity: string;
  short: string | null;
  unitCost: string | null;
  cost: string | null;
};

/** What a run consumes: each line's item, SKU and quantity, and the lot it
 *  draws, which can be chosen until the run completes; and, once it is
 *  complete, to a member who sees costs, what each line cost. */
function LinesTable({ run }: { run: RunRead }) {
  const { t } = useTranslation("production");
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { item, quantity } = useMovementLabels();
  const { unit } = useSettingsNames();
  const completed = run.status === "completed";
  const costed = seesCosts && completed;
  const choosing = !completed && !read_only;
  const runId = run.id;
  const rows = run.lines.map(
    (line): LineRow => ({
      line,
      item: item(line.item),
      quantity: [quantity(line.quantity), unit(line.unit_id)].filter(Boolean).join(" "),
      short: line.short ? t("runs.lines.short", { quantity: quantity(line.short) }) : null,
      unitCost: !line.unit_cost
        ? null
        : line.unit_id === null
          ? money(line.unit_cost, { exact: true })
          : t("runs.lines.perUnit", {
              cost: money(line.unit_cost, { exact: true }),
              unit: unit(line.unit_id),
            }),
      cost: line.cost ? money(line.cost) : null,
    })
  );
  const columns = useMemo<AppColumnDef<LineRow>[]>(
    () => [
      {
        id: "item",
        header: () => t("runs.lines.item"),
        cell: ({ row }) => {
          const { line } = row.original;
          return (
            <span className="inline-flex items-center gap-2">
              {line.picture_id !== null && (
                <FileImage
                  path={pictureUrl(line.item.id, line.picture_id)}
                  alt=""
                  className="size-10 rounded object-cover"
                />
              )}
              {row.original.item}
              <StatusBadge status={line.item.archived ? "archived" : "active"} />
            </span>
          );
        },
      },
      {
        id: "sku",
        header: () => t("hoard:common.sku"),
        cell: ({ row }) => row.original.line.sku,
      },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("hoard:common.quantity")}</div>,
        cell: ({ row }) => (
          <div className="flex items-center justify-end gap-2 tabular-nums">
            {row.original.short && <Badge variant="warning">{row.original.short}</Badge>}
            {row.original.quantity}
          </div>
        ),
      },
      {
        id: "lot",
        header: () => t("runs.lines.lot"),
        cell: ({ row }) =>
          choosing ? (
            <LotChoice runId={runId} line={row.original.line} />
          ) : (
            <LotShown line={row.original.line} />
          ),
      },
      ...(costed
        ? [
            {
              id: "unitCost",
              header: () => <div className="text-right">{t("hoard:common.unitCost")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">{row.original.unitCost}</div>
              ),
            } satisfies AppColumnDef<LineRow>,
            {
              id: "cost",
              header: () => <div className="text-right">{t("hoard:common.cost")}</div>,
              cell: ({ row }) => <div className="text-right tabular-nums">{row.original.cost}</div>,
            } satisfies AppColumnDef<LineRow>,
          ]
        : []),
    ],
    [t, costed, choosing, runId]
  );
  return (
    <DataTable
      shownFrom={{ sku: "md", unitCost: "sm" }}
      columns={columns}
      data={rows}
      getRowId={(row) => String(row.line.id)}
    />
  );
}

/** How a lot is named where one is chosen: its number, when it expires and
 *  what is left of it. */
function useLotName() {
  const { t } = useTranslation("production");
  const { date, quantity } = useMovementLabels();
  return (lot: RunLot) =>
    lot.expires_on
      ? t("runs.lines.lotExpires", {
          number: lot.number,
          date: date(lot.expires_on),
          balance: quantity(lot.balance),
        })
      : t("runs.lines.lotOption", { number: lot.number, balance: quantity(lot.balance) });
}

/** The lot a line will consume, chosen among those that hold its item, or
 *  left for Hoard to assume when the run completes. */
function LotChoice({ runId, line }: { runId: number; line: RunLineRead }) {
  const { t } = useTranslation("production");
  const name = useLotName();
  const change = useChange();
  const updateLine = useUpdateRunLine();
  return (
    <Select
      value={line.lot ? String(line.lot.id) : ASSUMED}
      onValueChange={(next) =>
        void change(
          updateLine.mutateAsync({
            runId,
            lineId: line.id,
            data: { lot_id: next === ASSUMED ? null : Number(next) },
          })
        )
      }
    >
      <SelectTrigger
        aria-label={t("runs.lines.lot")}
        className="min-w-36 text-left whitespace-normal"
      >
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ASSUMED}>{t("runs.lines.assumeLot")}</SelectItem>
        {[
          ...line.lots,
          ...(line.lot && !line.lots.some((lot) => lot.id === line.lot?.id) ? [line.lot] : []),
        ].map((lot) => (
          <SelectItem key={lot.id} value={String(lot.id)}>
            {name(lot)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/** A shipment of what a run made as its table shows it: the row, and its
 *  words. */
type ShippedRow = {
  shipped: RunShipped;
  orderedOn: string;
  shippedOn: string;
  item: string;
  quantity: string;
  total: string | null;
};

/** What orders shipped of what a run made, each opening its order: when it
 *  was ordered and shipped, the store's number for its customer, what it
 *  sold, how much, whether the lot was assumed, and, for a member who sees
 *  costs, what the line charged for it. */
function ShippedTable({ shipped }: { shipped: RunShipped[] }) {
  const { t } = useTranslation(["production", "orders"]);
  const seesCosts = useSeesCosts();
  const money = useMoney();
  const { date, item, quantity } = useMovementLabels();
  const rows = shipped.map(
    (row): ShippedRow => ({
      shipped: row,
      orderedOn: date(row.ordered_on),
      shippedOn: date(row.shipped_on),
      item: item(row.item),
      quantity: quantity(row.quantity),
      total: row.total ? money(row.total) : null,
    })
  );
  const columns = useMemo<AppColumnDef<ShippedRow>[]>(
    () => [
      {
        id: "order",
        header: () => t("runs.shipped.order"),
        cell: ({ row }) => {
          const { order, store_customer } = row.original.shipped;
          return (
            <span className="inline-flex flex-wrap items-center gap-2">
              <Link
                to="/orders/$orderId"
                params={{ orderId: String(order.id) }}
                className="font-medium underline-offset-4 hover:underline"
              >
                {order.code}
              </Link>
              {store_customer && (
                <span className="text-muted-foreground">
                  {t("orders:order.storeCustomer", { number: store_customer })}
                </span>
              )}
            </span>
          );
        },
      },
      {
        id: "orderedOn",
        header: () => t("runs.shipped.orderedOn"),
        cell: ({ row }) => row.original.orderedOn,
      },
      {
        id: "shippedOn",
        header: () => t("runs.shipped.shippedOn"),
        cell: ({ row }) => row.original.shippedOn,
      },
      {
        id: "item",
        header: () => t("runs.shipped.item"),
        cell: ({ row }) => row.original.item,
      },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("hoard:common.quantity")}</div>,
        cell: ({ row }) => (
          <div className="flex items-center justify-end gap-2 tabular-nums">
            {row.original.shipped.assumed && (
              <Badge variant="secondary">{t("runs.lines.assumed")}</Badge>
            )}
            {row.original.quantity}
          </div>
        ),
      },
      ...(seesCosts
        ? [
            {
              id: "total",
              header: () => <div className="text-right">{t("hoard:common.total")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">{row.original.total}</div>
              ),
            } satisfies AppColumnDef<ShippedRow>,
          ]
        : []),
    ],
    [t, seesCosts]
  );
  if (shipped.length === 0)
    return <p className="text-sm text-muted-foreground">{t("runs.shipped.empty")}</p>;
  return (
    <DataTable
      shownFrom={{ orderedOn: "md", shippedOn: "sm", total: "sm" }}
      columns={columns}
      data={rows}
      getRowId={(row) => String(row.shipped.id)}
    />
  );
}

/** The lot a line consumes, and whether Hoard assumed it. */
function LotShown({ line }: { line: RunLineRead }) {
  const { t } = useTranslation("production");
  const name = useLotName();
  if (!line.lot) return <span className="text-muted-foreground">{t("runs.lines.assumeLot")}</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      {name(line.lot)}
      {line.assumed && <Badge variant="secondary">{t("runs.lines.assumed")}</Badge>}
    </span>
  );
}

/** What a run's labour timer has counted at `now`, in milliseconds. */
const counted = (run: RunRead, now: number) =>
  run.timer_seconds * 1000 +
  (run.timer_since === null ? 0 : Math.max(0, now - Date.parse(run.timer_since)));

/** What a run's labour timer has counted, kept current each second while it
 *  runs. */
function useElapsed(run: RunRead) {
  const [now, setNow] = useState(() => Date.now());
  const running = run.timer_since !== null;
  useEffect(() => {
    if (!running) return;
    setNow(Date.now());
    const ticking = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(ticking);
  }, [running]);
  return counted(run, now);
}

/** `ms` as hours, minutes and seconds: 1:05:09. */
function clock(ms: number) {
  const seconds = Math.floor(ms / 1000);
  const two = (n: number) => String(n).padStart(2, "0");
  return `${Math.floor(seconds / 3600)}:${two(Math.floor(seconds / 60) % 60)}:${two(seconds % 60)}`;
}

/** Whole minutes in `ms`, as labour is kept. */
const minutes = (ms: number) => Math.round(ms / 60000);

/** A run in progress's labour timer, which completing it takes as its
 *  labour: paused, resumed and reset here. */
function RunTimer({ run }: { run: RunRead }) {
  const { t } = useTranslation("production");
  const { read_only } = useSession();
  const elapsed = useElapsed(run);
  const time = useTimeRun();
  const change = useChange();
  const running = run.timer_since !== null;
  const act = (action: TimerAction) =>
    void change(time.mutateAsync({ runId: run.id, data: { action } }));
  const busy = read_only || time.isPending;
  return (
    <div className="inline-flex flex-wrap items-center gap-2 rounded-md border px-3 py-1.5 text-sm">
      <Timer aria-hidden className="size-4 text-muted-foreground" />
      <span className="text-muted-foreground">
        {t(running ? "runs.timerRunning" : "runs.timerPaused")}
      </span>
      <time className="font-medium tabular-nums" role="timer">
        {clock(elapsed)}
      </time>
      {running ? (
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => act("pause")}>
          <Pause aria-hidden />
          {t("runs.timerPause")}
        </Button>
      ) : (
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => act("resume")}>
          <Play aria-hidden />
          {t(elapsed > 0 ? "runs.timerResume" : "runs.timerStart")}
        </Button>
      )}
      <Button
        size="sm"
        variant="ghost"
        disabled={busy || elapsed === 0}
        onClick={() => act("reset")}
      >
        <TimerReset aria-hidden />
        {t("runs.timerReset")}
      </Button>
    </div>
  );
}

/** Asks what a run made, when, and the labour it took, and completes it. */
function CompleteDialog({
  run,
  open,
  onOpenChange,
  onSaved,
}: {
  run: RunRead;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved: (saved: RunRead) => void;
}) {
  const { t } = useTranslation("production");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("runs.completeTitle", { code: run.code })}</DialogTitle>
        </DialogHeader>
        <CompleteForm run={run} onSaved={onSaved} />
      </DialogContent>
    </Dialog>
  );
}

function CompleteForm({ run, onSaved }: { run: RunRead; onSaved: (saved: RunRead) => void }) {
  const { t } = useTranslation("production");
  const [made, setMade] = useState(inField(run.planned_quantity));
  const [completedOn, setCompletedOn] = useState(today());
  // The labour already recorded, else what its timer counted.
  const [timer] = useState(() => counted(run, Date.now()));
  const timed = run.labour_minutes === null && timer > 0;
  const [labour, setLabour] = useState(() =>
    run.labour_minutes !== null ? String(run.labour_minutes) : timed ? String(minutes(timer)) : ""
  );
  const complete = useCompleteProductionRun();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      onSaved(
        await complete.mutateAsync({
          runId: run.id,
          data: {
            actual_quantity: fromField(made, run.planned_quantity),
            completed_on: completedOn,
            labour_minutes: labour ? Number(labour) : null,
          },
        })
      );
    } catch (error) {
      toast.error(errorMessage(error, t, "runs.saveFailed"));
    }
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogBody className="space-y-4">
        <p className="text-sm text-muted-foreground">
          {t("runs.completeBody", { code: run.code })}
        </p>
        <div className="grid grid-cols-pair gap-4">
          <Field label={t("runs.actual")}>
            <Input
              inputMode="decimal"
              required
              value={made}
              onChange={(event) => setMade(event.target.value)}
            />
          </Field>
          <Field label={t("runs.completedOn")}>
            <Input
              type="date"
              required
              value={completedOn}
              onChange={(event) => setCompletedOn(event.target.value)}
            />
          </Field>
        </div>
        <Field label={t("runs.labour")} hint={t(timed ? "runs.labourTimed" : "runs.labourHint")}>
          <Input
            type="number"
            min={0}
            step={1}
            value={labour}
            onChange={(event) => setLabour(event.target.value)}
          />
        </Field>
      </DialogBody>
      <DialogFooter>
        <Button type="submit" disabled={complete.isPending}>
          {complete.isPending ? t("hoard:common.saving") : t("runs.complete")}
        </Button>
      </DialogFooter>
    </form>
  );
}
