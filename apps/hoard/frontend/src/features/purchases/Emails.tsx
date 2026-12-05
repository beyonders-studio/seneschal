import { FileLink } from "@seneschal/app/files";
import { keepPreviousData, useQueryClient } from "@tanstack/react-query";
import { Mail, Paperclip } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getListEmailsQueryKey,
  useDeleteEmail,
  useListEmails,
  useUpdateEmail,
} from "@/api/generated/emails/emails";
import type { EmailRead } from "@/api/generated/hoard.schemas";
import { useSearchRecords } from "@/api/generated/search/search";
import { DataTable } from "@/components/DataTable";
import { toast } from "@/components/Toaster";
import { pagedTable, usePaging } from "@/features/items/ItemList";
import { errorMessage } from "@/lib/errors";
import { useMemberNames } from "@/lib/members";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { Combobox } from "@/ui/combobox";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { Field } from "@/ui/field";
import { formatBytes } from "@/ui/lib/fileUtils";
import { dateTimeFormat } from "@/ui/lib/intl";
import type { AppColumnDef } from "@/ui/lib/table";
import { RowActionsMenu } from "@/ui/row-actions-menu";

const emailPath = (email: EmailRead) => `/api/v1/emails/${email.id}`;

/** Refreshes every list of emails once one moves or goes. */
function useRefresh() {
  const queries = useQueryClient();
  return () => queries.invalidateQueries({ queryKey: getListEmailsQueryKey() });
}

/**
 * A purchase's emails, or with `purchaseId` null those waiting for someone to
 * pick theirs, the latest first: each one's subject, which downloads it, its
 * attachments, who sent the email it forwards, when it arrived and who
 * forwarded it. While Hoard may change, an email's purchase is picked, or
 * taken back, or the email is deleted. Waiting, the list shows only while it
 * holds one.
 */
export function Emails({ purchaseId }: { purchaseId: number | null }) {
  const { t, i18n } = useTranslation("movements");
  const { read_only } = useSession();
  const paging = usePaging("emails");
  const emails = useListEmails(
    { purchase_id: purchaseId, ...paging.params },
    { query: { placeholderData: keepPreviousData } }
  );
  const items = emails.data?.items ?? [];
  const memberName = useMemberNames(items.map((email) => email.created_by));
  const [picking, setPicking] = useState<EmailRead | null>(null);
  const [deleting, setDeleting] = useState<EmailRead | null>(null);
  const update = useUpdateEmail();
  const remove = useDeleteEmail();
  const refresh = useRefresh();

  const columns = useMemo<AppColumnDef<EmailRead>[]>(
    () => [
      {
        id: "subject",
        header: () => t("purchases.emails.subject"),
        cell: ({ row: { original: email } }) => (
          <div className="flex min-w-0 flex-col gap-1">
            <FileLink
              path={`${emailPath(email)}/message`}
              fileName="email.eml"
              className="inline-flex items-center gap-2 font-medium underline-offset-4 hover:underline"
              onFailed={(error) =>
                toast.error(errorMessage(error, t, "purchases.emails.downloadFailed"))
              }
            >
              <Mail aria-hidden className="size-4 shrink-0 text-muted-foreground" />
              {email.subject || t("purchases.emails.noSubject")}
            </FileLink>
            {email.attachments.map((attachment, index) => {
              const name = attachment.name ?? t("purchases.emails.attachment");
              return (
                <FileLink
                  // An attachment is named by its place among the email's.
                  // biome-ignore lint/suspicious/noArrayIndexKey: its place is its key
                  key={index}
                  path={`${emailPath(email)}/attachments/${index}`}
                  fileName={name}
                  className="inline-flex items-center gap-2 text-sm text-muted-foreground underline-offset-4 hover:underline"
                  onFailed={(error) =>
                    toast.error(errorMessage(error, t, "purchases.emails.downloadFailed"))
                  }
                >
                  <Paperclip aria-hidden className="size-3.5 shrink-0" />
                  {name} ({formatBytes(attachment.size)})
                </FileLink>
              );
            })}
          </div>
        ),
      },
      {
        id: "sender",
        header: () => t("purchases.emails.sender"),
        cell: ({ row }) => row.original.sender,
      },
      {
        id: "arrived",
        header: () => t("purchases.emails.arrived"),
        cell: ({ row }) =>
          dateTimeFormat(i18n.resolvedLanguage, { dateStyle: "medium", timeStyle: "short" }).format(
            new Date(row.original.created_at)
          ),
      },
      {
        id: "forwardedBy",
        header: () => t("purchases.emails.forwardedBy"),
        cell: ({ row }) => memberName(row.original.created_by),
      },
      ...(read_only
        ? []
        : [
            {
              id: "actions",
              header: () => <span className="sr-only">{t("purchases.emails.actions")}</span>,
              cell: ({ row: { original: email } }) => (
                <RowActionsMenu subject={email.subject}>
                  <DropdownMenuItem onSelect={() => setPicking(email)}>
                    {t("purchases.emails.pick")}
                  </DropdownMenuItem>
                  {email.purchase_id !== null && (
                    <DropdownMenuItem
                      onSelect={async () => {
                        try {
                          await update.mutateAsync({
                            emailId: email.id,
                            data: { purchase_id: null },
                          });
                          void refresh();
                        } catch (error) {
                          toast.error(errorMessage(error, t, "purchases.emails.saveFailed"));
                        }
                      }}
                    >
                      {t("purchases.emails.notThis")}
                    </DropdownMenuItem>
                  )}
                  <DropdownMenuItem onSelect={() => setDeleting(email)}>
                    {t("hoard:common.delete")}
                  </DropdownMenuItem>
                </RowActionsMenu>
              ),
            } satisfies AppColumnDef<EmailRead>,
          ]),
    ],
    [t, i18n.resolvedLanguage, memberName, read_only, update, refresh]
  );

  if (purchaseId === null && !emails.data?.total) return null;
  let body: ReactNode;
  if (emails.isError)
    body = (
      <p className="text-sm text-muted-foreground">
        {errorMessage(emails.error, t, "purchases.emails.loadFailed")}
      </p>
    );
  else if (!emails.data)
    body = <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (emails.data.total === 0)
    body = <p className="text-sm text-muted-foreground">{t("purchases.emails.empty")}</p>;
  else
    body = (
      <DataTable
        shownFrom={{ sender: "sm", arrived: "md", forwardedBy: "md" }}
        columns={columns}
        data={items}
        getRowId={(email) => String(email.id)}
        {...pagedTable({ paging, total: emails.data.total })}
      />
    );

  return (
    <section className="flex flex-col gap-2">
      <h3 className="text-lg font-semibold tracking-tight">
        {purchaseId === null ? t("purchases.emails.waitingTitle") : t("purchases.emails.title")}
      </h3>
      <p className="text-sm text-muted-foreground">
        {purchaseId === null ? t("purchases.emails.waitingBody") : t("purchases.emails.body")}
      </p>
      {body}
      <PickPurchaseDialog email={picking} onClose={() => setPicking(null)} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={t("purchases.emails.deleteTitle")}
        description={t("purchases.emails.deleteBody")}
        confirmLabel={t("hoard:common.delete")}
        destructive
        isLoading={remove.isPending}
        onConfirm={async () => {
          if (!deleting) return;
          try {
            await remove.mutateAsync({ emailId: deleting.id });
            void refresh();
          } catch (error) {
            toast.error(errorMessage(error, t, "purchases.emails.deleteFailed"));
          }
          setDeleting(null);
        }}
      />
    </section>
  );
}

/** Picks the purchase `email` is about, found by its code or supplier. */
function PickPurchaseDialog({ email, onClose }: { email: EmailRead | null; onClose: () => void }) {
  const { t } = useTranslation("movements");
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<{ id: number; label: string } | null>(null);
  const found = useSearchRecords(
    { q: search, kind: "purchase" },
    { query: { enabled: open && search.length > 0 } }
  );
  const update = useUpdateEmail();
  const refresh = useRefresh();
  const close = () => {
    setPicked(null);
    setSearch("");
    onClose();
  };

  const save = async () => {
    if (!email || !picked) return;
    try {
      await update.mutateAsync({ emailId: email.id, data: { purchase_id: picked.id } });
      void refresh();
      close();
    } catch (error) {
      toast.error(errorMessage(error, t, "purchases.emails.saveFailed"));
    }
  };

  return (
    <Dialog open={email !== null} onOpenChange={(next) => !next && close()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("purchases.emails.pickTitle")}</DialogTitle>
          <DialogDescription>{email?.subject}</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <Field label={t("purchases.emails.purchase")}>
            <Combobox
              items={(found.data?.items ?? []).map((hit) => ({
                value: String(hit.record_id),
                label: hit.title,
                sublabel: hit.subtitle ?? undefined,
              }))}
              onSearchChange={setSearch}
              onOpenChange={setOpen}
              loading={found.isFetching}
              value={picked ? String(picked.id) : null}
              selectedLabel={picked?.label ?? null}
              onValueChange={(value) => {
                const hit = found.data?.items.find((one) => String(one.record_id) === value);
                if (hit) setPicked({ id: hit.record_id, label: hit.title });
              }}
              placeholder={t("purchases.emails.purchasePlaceholder")}
              searchPlaceholder={t("purchases.emails.purchaseSearch")}
              emptyMessage={
                search ? t("purchases.emails.purchaseNone") : t("purchases.emails.purchaseType")
              }
            />
          </Field>
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={close}>
            {t("hoard:common.cancel")}
          </Button>
          <Button onClick={() => void save()} disabled={!picked || update.isPending}>
            {update.isPending ? t("hoard:common.saving") : t("hoard:common.save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
