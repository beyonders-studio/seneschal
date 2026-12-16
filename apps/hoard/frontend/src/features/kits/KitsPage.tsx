import { Link, useNavigate } from "@tanstack/react-router";
import { HandHeart, Plus } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { KitRead, RecipeCost } from "@/api/generated/hoard.schemas";
import { useListKits } from "@/api/generated/kits/kits";
import { KitDialog } from "@/features/kits/KitDialog";
import { IncludeArchived } from "@/features/search/records";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { DataTable } from "@/ui/data-table";
import type { AppColumnDef } from "@/ui/lib/table";
import { StatusMessage } from "@/ui/status-message";

/** What one of a kit costs in what it uses, marked incomplete while an
 *  item it uses never had a cost. */
export function KitCostShown({ cost }: { cost: RecipeCost }) {
  const { t } = useTranslation("kits");
  const money = useMoney();
  return (
    <span className="inline-flex items-center gap-2">
      {money(cost.total)}
      {cost.incomplete && (
        <Badge variant="warning" title={t("kits.incompleteHint")}>
          {t("kits.incomplete")}
        </Badge>
      )}
    </span>
  );
}

function KitsTable({ kits }: { kits: KitRead[] }) {
  const { t } = useTranslation("kits");
  const seesCosts = useSeesCosts();
  const columns = useMemo<AppColumnDef<KitRead>[]>(
    () => [
      {
        id: "name",
        header: () => t("kits.name"),
        cell: ({ row }) => (
          <span className="inline-flex flex-wrap items-center gap-2">
            <Link
              to="/stock/kits/$kitId"
              params={{ kitId: String(row.original.id) }}
              className="font-medium underline-offset-4 hover:underline"
            >
              {row.original.name}
            </Link>
            {row.original.status === "archived" && (
              <Badge variant="outline">{t("kits.archived")}</Badge>
            )}
          </span>
        ),
      },
      {
        id: "uses",
        header: () => t("kits.uses"),
        cell: ({ row }) =>
          row.original.lines.length
            ? t("kits.usesCount", { count: row.original.lines.length })
            : t("kits.usesNothing"),
      },
      ...(seesCosts
        ? [
            {
              id: "cost",
              header: () => <div className="text-right">{t("kits.cost")}</div>,
              cell: ({ row }) => (
                <div className="text-right tabular-nums">
                  {row.original.cost && row.original.lines.length > 0 && (
                    <KitCostShown cost={row.original.cost} />
                  )}
                </div>
              ),
            } satisfies AppColumnDef<KitRead>,
          ]
        : []),
    ],
    [t, seesCosts]
  );
  return <DataTable columns={columns} data={kits} getRowId={(kit) => String(kit.id)} />;
}

/** Stock › Kits: what is used up together doing each piece of work, what
 *  one uses and, to a member who sees costs, what that costs. */
export function KitsPage() {
  const { t } = useTranslation("kits");
  const navigate = useNavigate();
  const { read_only } = useSession();
  const [archived, setArchived] = useState(false);
  const [adding, setAdding] = useState(false);
  const kits = useListKits(archived ? { include_archived: true } : undefined);

  const add = (
    <Button onClick={() => setAdding(true)} disabled={read_only}>
      <Plus aria-hidden />
      {t("kits.add")}
    </Button>
  );

  let body: ReactNode;
  if (kits.isError) body = <StatusMessage onRetry={() => void kits.refetch()} />;
  else if (!kits.data) body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (kits.data.items.length === 0 && !archived)
    body = (
      <StatusMessage
        icon={<HandHeart />}
        title={t("kits.emptyTitle")}
        description={t("kits.emptyBody")}
        action={add}
      />
    );
  else body = <KitsTable kits={kits.data.items} />;

  return (
    <section className="flex flex-col gap-4">
      {kits.data?.items.length || archived ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <IncludeArchived checked={archived} onCheckedChange={setArchived} />
          {add}
        </div>
      ) : null}
      {body}
      <KitDialog
        open={adding}
        onOpenChange={setAdding}
        onSaved={(saved) =>
          void navigate({
            to: "/stock/kits/$kitId",
            params: { kitId: String(saved.id) },
          })
        }
      />
    </section>
  );
}
