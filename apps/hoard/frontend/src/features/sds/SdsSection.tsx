import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText, X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getListDocumentsQueryKey,
  linkDocument,
  unlinkDocument,
  useListDocuments,
} from "@/api/generated/documents/documents";
import type { MaterialDetail } from "@/api/generated/hoard.schemas";
import { getReadMaterialQueryKey } from "@/api/generated/materials/materials";
import { getReadSdsBinderQueryKey } from "@/api/generated/sds/sds";
import { toast } from "@/components/Toaster";
import { ConsentNotice } from "@/features/documents/DocumentsSection";
import { needsConsent, useInitiativeFiles } from "@/features/documents/files";
import { errorMessage } from "@/lib/errors";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { formatDate } from "@/ui/lib/formatDate";
import { FileFieldInput } from "@/ui/properties/FileFieldInput";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

/** Marks a material that needs a safety data sheet and has none. */
export function SdsMissingBadge() {
  const { t } = useTranslation("sds");
  return <Badge variant="warning">{t("missing")}</Badge>;
}

/**
 * A material's safety data sheets, on its page: whether it needs one and has
 * none, each sheet with the date it was revised, and, while Hoard may change,
 * a way to link another from Initiative's files or unlink one. The file stays
 * in Initiative.
 */
export function SdsSection({ material }: { material: MaterialDetail }) {
  const { t } = useTranslation("sds");
  const { read_only } = useSession();
  const record = { material_id: material.id };
  const { data: documents, error } = useListDocuments(record);
  const files = useInitiativeFiles();
  const [revisedOn, setRevisedOn] = useState("");
  const queryClient = useQueryClient();
  const refresh = () =>
    Promise.all(
      [
        getListDocumentsQueryKey(record),
        getReadMaterialQueryKey(material.id),
        getReadSdsBinderQueryKey(),
      ].map((queryKey) => queryClient.invalidateQueries({ queryKey }))
    );
  const link = useMutation({
    mutationFn: (fileId: number) =>
      linkDocument({
        file_id: fileId,
        material_id: material.id,
        role: "sds",
        revised_on: revisedOn || null,
      }),
    onSuccess: async () => {
      setRevisedOn("");
      await refresh();
    },
    onError: (error) => toast.error(errorMessage(error, t, "section.linkFailed")),
  });
  const unlink = useMutation({
    mutationFn: (documentId: number) => unlinkDocument(documentId),
    onSuccess: refresh,
    onError: (error) => toast.error(errorMessage(error, t, "section.unlinkFailed")),
  });

  if (needsConsent(error)) return <ConsentNotice onGranted={() => void refresh()} />;
  if (error)
    return (
      <p className="text-sm text-muted-foreground">{errorMessage(error, t, "section.failed")}</p>
    );
  if (!documents) return null;
  const sheets = documents.items.filter((document) => document.role === "sds");
  return (
    <div className="flex flex-col gap-2">
      {material.sds_missing && (
        <p className="inline-flex items-center gap-2 text-sm">
          <SdsMissingBadge />
          {t("section.missing")}
        </p>
      )}
      {sheets.length === 0 && !material.sds_missing && (
        <p className="text-sm text-muted-foreground">{t("section.empty")}</p>
      )}
      {sheets.length > 0 && (
        <ul className="flex flex-col gap-1">
          {sheets.map((sheet) => {
            const name = sheet.name ?? t("documents:section.hidden");
            return (
              <li key={sheet.id} className="flex min-w-0 items-center gap-2 text-sm">
                <FileText aria-hidden className="size-4 shrink-0 text-muted-foreground" />
                <span
                  className={
                    sheet.name ? "min-w-0 truncate" : "min-w-0 truncate text-muted-foreground"
                  }
                >
                  {name}
                </span>
                <span className="shrink-0 text-muted-foreground">
                  {sheet.revised_on
                    ? t("revised", { date: formatDate(sheet.revised_on) })
                    : t("undated")}
                </span>
                {!read_only && (
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    className="ml-auto"
                    aria-label={t("section.unlink", { name })}
                    disabled={unlink.isPending}
                    onClick={() => unlink.mutate(sheet.id)}
                  >
                    <X aria-hidden />
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {!read_only && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label={t("section.revisedOn")}>
            <Input
              type="date"
              value={revisedOn}
              className="w-44"
              onChange={(event) => setRevisedOn(event.target.value)}
            />
          </Field>
          <div className="min-w-48 flex-1">
            <FileFieldInput
              value={null}
              shown={null}
              onChange={(fileId) => {
                if (fileId !== null) link.mutate(fileId);
              }}
              files={files}
              disabled={link.isPending}
            />
          </div>
        </div>
      )}
    </div>
  );
}

/** How a material's need for a safety data sheet is chosen: by its category,
 *  or its own yes or no. */
type Needs = "category" | "yes" | "no";

const NEEDS: Needs[] = ["category", "yes", "no"];

/** A material's own say whether it needs a safety data sheet, as sent: null
 *  takes its category's. */
export const needsSds = (needs: Needs): boolean | null =>
  needs === "category" ? null : needs === "yes";

/** A material's own say, as {@link NeedsSdsField} shows it. */
export const needsOf = (needsSds: boolean | null | undefined): Needs =>
  needsSds == null ? "category" : needsSds ? "yes" : "no";

/** Whether a material needs a safety data sheet: as its category says, or
 *  its own yes or no. */
export function NeedsSdsField({
  value,
  onChange,
}: {
  value: Needs;
  onChange: (needs: Needs) => void;
}) {
  const { t } = useTranslation("sds");
  return (
    <Field label={t("needs.label")}>
      <Select value={value} onValueChange={(next) => onChange(next as Needs)}>
        <SelectTrigger>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {NEEDS.map((needs) => (
            <SelectItem key={needs} value={needs}>
              {t(`needs.${needs}`)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  );
}
