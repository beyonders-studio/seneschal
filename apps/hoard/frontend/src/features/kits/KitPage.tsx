import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ArrowLeft } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { KitRead } from "@/api/generated/hoard.schemas";
import { deleteKit, getListKitsQueryKey, updateKit, useReadKit } from "@/api/generated/kits/kits";
import { useListUses } from "@/api/generated/uses/uses";
import { RecordColumns } from "@/components/RecordColumns";
import { toast } from "@/components/Toaster";
import { ItemFacts } from "@/features/items/ItemHeader";
import { KitDialog } from "@/features/kits/KitDialog";
import { KitCostShown } from "@/features/kits/KitsPage";
import { RecipeLinesTable } from "@/features/recipes/RecipeLines";
import { UsesTable } from "@/features/uses/UsesPage";
import { errorMessage } from "@/lib/errors";
import { useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ReadField } from "@/ui/layouts/editing";
import { StatusMessage } from "@/ui/status-message";

/** How many recent uses of a kit its page lists. */
const RECENT = 10;

/** A kit on its own page: what one uses and costs, and the uses that
 *  recently recorded it. */
export function KitPage({ kitId }: { kitId: number }) {
  const { t } = useTranslation("kits");
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { read_only } = useSession();
  const seesCosts = useSeesCosts();
  const { data: kit, error, refetch } = useReadKit(kitId);
  const recent = useListUses({ kit_id: kitId, limit: RECENT });
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const refreshList = () => queryClient.invalidateQueries({ queryKey: getListKitsQueryKey() });
  const archive = useMutation({
    mutationFn: (current: KitRead) =>
      updateKit(current.id, {
        name: current.name,
        notes: current.notes,
        status: current.status === "archived" ? "active" : "archived",
        lines: current.lines.map((line) => ({
          item_id: line.item.id,
          written: line.written,
          unit_id: line.unit_id,
        })),
      }),
    onSuccess: async (saved) => {
      await Promise.all([refetch(), refreshList()]);
      toast.success(
        t(saved.status === "archived" ? "kits.archivedToast" : "kits.restoredToast", {
          name: saved.name,
        })
      );
    },
    onError: (failed) => toast.error(errorMessage(failed, t, "kits.saveFailed")),
  });
  const remove = useMutation({ mutationFn: () => deleteKit(kitId) });

  if (error)
    return (
      <StatusMessage
        title={errorMessage(error, t, "kits.notFound")}
        onRetry={() => void refetch()}
      />
    );
  if (!kit) return <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <Link
          to="/stock/kits"
          className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
        >
          <ArrowLeft aria-hidden className="size-4" />
          {t("kits.back")}
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-semibold tracking-tight">{kit.name}</h2>
            {kit.status === "archived" && <Badge variant="outline">{t("kits.archived")}</Badge>}
          </div>
          {!read_only && (
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" onClick={() => setEditing(true)}>
                {t("kits.edit")}
              </Button>
              <Button
                variant="outline"
                pending={archive.isPending}
                onClick={() => archive.mutate(kit)}
              >
                {t(kit.status === "archived" ? "kits.restore" : "kits.archive")}
              </Button>
              <Button variant="outline" onClick={() => setDeleting(true)}>
                {t("kits.delete")}
              </Button>
            </div>
          )}
        </div>
      </div>
      <RecordColumns
        main={
          <>
            <section className="flex flex-col gap-2">
              <h3 className="text-base font-semibold">{t("kits.uses")}</h3>
              {kit.lines.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t("kits.usesNothing")}</p>
              ) : (
                <RecipeLinesTable
                  lines={kit.lines}
                  cost={seesCosts ? kit.cost : null}
                  minutes={null}
                  measures={false}
                />
              )}
            </section>
            {recent.data && recent.data.total > 0 && (
              <section className="flex flex-col gap-2">
                <h3 className="text-base font-semibold">{t("kits.recent")}</h3>
                <UsesTable uses={recent.data.items} />
              </section>
            )}
          </>
        }
        side={
          (seesCosts && kit.cost) || kit.notes ? (
            <>
              {seesCosts && kit.cost && (
                <ItemFacts
                  facts={[
                    [
                      t("kits.cost"),
                      <span key="cost" className="tabular-nums" title={t("kits.costHint")}>
                        <KitCostShown cost={kit.cost} />
                      </span>,
                    ],
                  ]}
                />
              )}
              {kit.notes && (
                <ReadField label={t("kits.notes")}>
                  <p className="text-sm whitespace-pre-wrap">{kit.notes}</p>
                </ReadField>
              )}
            </>
          ) : undefined
        }
      />
      <KitDialog
        kit={kit}
        open={editing}
        onOpenChange={setEditing}
        onSaved={() => void refetch()}
      />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("kits.deleteTitle", { name: kit.name })}
        description={t("kits.deleteBody")}
        confirmLabel={t("kits.delete")}
        isLoading={remove.isPending}
        onConfirm={async () => {
          try {
            await remove.mutateAsync();
            await refreshList();
            toast.success(t("kits.deleted", { name: kit.name }));
            void navigate({ to: "/stock/kits" });
          } catch (failed) {
            setDeleting(false);
            toast.error(errorMessage(failed, t, "kits.deleteFailed"));
          }
        }}
      />
    </div>
  );
}
