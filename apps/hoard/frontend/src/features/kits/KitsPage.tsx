import { Link, useNavigate } from "@tanstack/react-router";
import { HandHeart, Plus } from "lucide-react";
import { type ReactNode, useState } from "react";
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
import { StatusMessage } from "@/ui/status-message";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/ui/table";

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
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{t("kits.name")}</TableHead>
          <TableHead>{t("kits.uses")}</TableHead>
          {seesCosts && <TableHead className="text-right">{t("kits.cost")}</TableHead>}
        </TableRow>
      </TableHeader>
      <TableBody>
        {kits.map((kit) => (
          <TableRow key={kit.id}>
            <TableCell>
              <span className="inline-flex flex-wrap items-center gap-2">
                <Link
                  to="/stock/kits/$kitId"
                  params={{ kitId: String(kit.id) }}
                  className="font-medium underline-offset-4 hover:underline"
                >
                  {kit.name}
                </Link>
                {kit.status === "archived" && <Badge variant="outline">{t("kits.archived")}</Badge>}
              </span>
            </TableCell>
            <TableCell>
              {kit.lines.length
                ? t("kits.usesCount", { count: kit.lines.length })
                : t("kits.usesNothing")}
            </TableCell>
            {seesCosts && (
              <TableCell className="text-right tabular-nums">
                {kit.cost && kit.lines.length > 0 && <KitCostShown cost={kit.cost} />}
              </TableCell>
            )}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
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
  else if (kits.data.length === 0 && !archived)
    body = (
      <StatusMessage
        icon={<HandHeart />}
        title={t("kits.emptyTitle")}
        description={t("kits.emptyBody")}
        action={add}
      />
    );
  else body = <KitsTable kits={kits.data} />;

  return (
    <section className="flex flex-col gap-4">
      {kits.data?.length || archived ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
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
