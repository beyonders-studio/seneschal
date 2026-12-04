import { useMutation } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowLeft, Pencil, Trash2 } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { toast } from "@/components/Toaster";
import { errorMessage } from "@/lib/errors";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ReadField } from "@/ui/layouts/editing";
import { Section } from "@/ui/layouts/section";

/**
 * The top of an item's page: the way back to its list, its name and marks,
 * and, while Hoard may change, editing and deleting it. Deleting asks first;
 * an item that is `kept` says why instead, and offers what can be done.
 */
export function ItemHeader({
  back,
  title,
  subtitle,
  marks,
  onEdit,
  remove,
  onRemoved,
  more,
  kept,
}: {
  back: { to: "/stock/materials" | "/stock/bases" | "/stock/products"; label: string };
  title: string;
  /** What stands under its name, such as its SKU. */
  subtitle?: ReactNode;
  marks?: ReactNode;
  onEdit: () => void;
  remove: () => Promise<unknown>;
  onRemoved: () => void;
  /** What else can be done with it, before editing it. */
  more?: ReactNode;
  /** Why it is not deleted, and what is offered instead, if anything. */
  kept?: { reason: string; offer?: { label: string; run: () => Promise<unknown> } };
}) {
  const { t } = useTranslation("catalog");
  const { read_only } = useSession();
  const [removing, setRemoving] = useState(false);
  const removal = useMutation({
    mutationFn: remove,
    onSuccess: onRemoved,
    onError: (error) => toast.error(errorMessage(error, t, "items.removeFailed")),
  });
  const offer = kept?.offer;
  const instead = useMutation({
    mutationFn: async () => offer?.run(),
    onError: (error) => toast.error(errorMessage(error, t, "items.keptFailed")),
  });
  return (
    <div className="flex flex-col gap-2">
      <Link
        to={back.to}
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
      >
        <ArrowLeft aria-hidden className="size-4" />
        {back.label}
      </Link>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
          {marks}
        </div>
        {!read_only && (
          <div className="flex gap-2">
            {more}
            <Button variant="outline" size="sm" onClick={onEdit}>
              <Pencil aria-hidden />
              {t("hoard:common.edit")}
            </Button>
            <Button variant="outline" size="sm" onClick={() => setRemoving(true)}>
              <Trash2 aria-hidden />
              {t("hoard:common.delete")}
            </Button>
          </div>
        )}
      </div>
      {subtitle && <p className="text-sm text-muted-foreground">{subtitle}</p>}
      {kept ? (
        <ConfirmDialog
          open={removing}
          onOpenChange={setRemoving}
          title={t("items.keptTitle", { name: title })}
          description={kept.reason}
          confirmLabel={offer?.label}
          cancelLabel={offer ? undefined : t("hoard:common.close")}
          isLoading={instead.isPending}
          onConfirm={offer && (() => instead.mutate())}
        />
      ) : (
        <ConfirmDialog
          open={removing}
          onOpenChange={setRemoving}
          title={t("items.removeTitle", { name: title })}
          description={t("items.removeBody")}
          confirmLabel={t("hoard:common.delete")}
          destructive
          isLoading={removal.isPending}
          onConfirm={() => removal.mutate()}
        />
      )}
    </div>
  );
}

/** How a record's facts are laid out: in rows, as many to a row as fit.
 *  A record's page lays out its fields' section the same way. */
export const FACT_ROWS = "grid grid-cols-fill-44/4 gap-x-6 gap-y-4";

/** What an item is, as labelled facts in rows; one left blank is left out. */
export function ItemFacts({ facts }: { facts: [string, ReactNode][] }) {
  return (
    <Section>
      <div className={FACT_ROWS}>
        {facts
          .filter(([, value]) => Boolean(value))
          .map(([label, value]) => (
            <ReadField key={label} label={label}>
              {value}
            </ReadField>
          ))}
      </div>
    </Section>
  );
}
