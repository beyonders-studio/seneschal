import { Link, useNavigate } from "@tanstack/react-router";
import { ClipboardCheck, Plus } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { UseKitRead, UseSummary } from "@/api/generated/hoard.schemas";
import { useListKits } from "@/api/generated/kits/kits";
import { useListUses } from "@/api/generated/uses/uses";
import { useMovementLabels } from "@/features/adjustments/labels";
import { UseDialog } from "@/features/uses/UseDialog";
import { useMemberNames } from "@/lib/members";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { PaginationBar } from "@/ui/pagination-bar";
import { StatusMessage } from "@/ui/status-message";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/ui/table";

/** How many uses a page lists. */
const PAGE_SIZE = 50;

/** What a use did, such as "2 × Brazilian wax, 1 × Brow wax". */
export function useDoneSummary(): (kits: UseKitRead[]) => string {
  const { t } = useTranslation("kits");
  return (kits) =>
    kits.length
      ? kits.map((one) => t("uses.doneItem", { count: one.count, name: one.name })).join(", ")
      : t("uses.nothingDone");
}

/** Uses, each opening its page: its day, where, what it used, who used it,
 *  and how many lines it drew. */
export function UsesTable({ uses }: { uses: UseSummary[] }) {
  const { t } = useTranslation("kits");
  const { date, location } = useMovementLabels();
  const done = useDoneSummary();
  const memberName = useMemberNames(uses.map((use) => use.member_ref));
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{t("uses.date")}</TableHead>
          <TableHead>{t("uses.location")}</TableHead>
          <TableHead>{t("uses.done")}</TableHead>
          <TableHead>{t("uses.member")}</TableHead>
          <TableHead className="text-right">{t("uses.drawn")}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {uses.map((use) => (
          <TableRow key={use.id}>
            <TableCell>
              <Link
                to="/stock/uses/$useId"
                params={{ useId: String(use.id) }}
                className="font-medium underline-offset-4 hover:underline"
              >
                {date(use.dated_on)}
              </Link>
            </TableCell>
            <TableCell>{location(use.location_id)}</TableCell>
            <TableCell>{done(use.kits)}</TableCell>
            <TableCell>{use.member_ref ? memberName(use.member_ref) : ""}</TableCell>
            <TableCell className="text-right tabular-nums">{use.drawn}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** Stock › Kits done: every use, the latest first, and recording one. */
export function UsesPage() {
  const { t } = useTranslation("kits");
  const navigate = useNavigate();
  const { read_only } = useSession();
  const [page, setPage] = useState(1);
  const [recording, setRecording] = useState(false);
  const uses = useListUses({ offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE });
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
        description={kits.data?.length === 0 ? t("uses.noKits") : t("uses.emptyBody")}
        action={kits.data?.length === 0 ? undefined : record}
      />
    );
  else
    body = (
      <>
        <UsesTable uses={uses.data.items} />
        {uses.data.total > PAGE_SIZE && (
          <PaginationBar
            page={page}
            pageSize={PAGE_SIZE}
            totalCount={uses.data.total}
            hasNext={page * PAGE_SIZE < uses.data.total}
            onPageChange={setPage}
          />
        )}
      </>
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
