import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import type { KitRead, KitWrite } from "@/api/generated/hoard.schemas";
import {
  createKit,
  getListKitsQueryKey,
  getReadKitQueryKey,
  updateKit,
} from "@/api/generated/kits/kits";
import { orNull } from "@/features/items/format";
import {
  isPositive,
  lineWritten,
  RecipeLinesField,
  useDraftLines,
  useRecipePreview,
  writtenLines,
} from "@/features/recipes/RecipeLines";
import { errorMessage } from "@/lib/errors";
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
import { Textarea } from "@/ui/textarea";

/**
 * Adding a kit, or editing `kit`, in a dialog: its name, notes, and what
 * one uses, its recipe's lines, typed as a recipe's are: each item in any
 * unit that converts to the one it is counted in.
 * Answers the kit saved.
 */
export function KitDialog({
  kit,
  open,
  onOpenChange,
  onSaved,
}: {
  kit?: KitRead;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved?: (saved: KitRead) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {open && (
          <KitForm
            kit={kit}
            onSaved={(saved) => {
              onOpenChange(false);
              onSaved?.(saved);
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function KitForm({ kit, onSaved }: { kit?: KitRead; onSaved: (saved: KitRead) => void }) {
  const { t } = useTranslation("kits");
  const queryClient = useQueryClient();
  const [name, setName] = useState(kit?.name ?? "");
  const [notes, setNotes] = useState(kit?.notes ?? "");
  const [lines, setLines] = useState(useDraftLines(kit?.lines));
  const filled = writtenLines(lines);
  const { worked } = useRecipePreview(filled.length ? { lines: filled } : null);

  const save = useMutation({
    mutationFn: () => {
      const body: KitWrite = {
        name,
        notes: orNull(notes),
        status: kit?.status,
        lines: filled,
      };
      return kit ? updateKit(kit.id, body) : createKit(body);
    },
    onSuccess: async (saved) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: getListKitsQueryKey() }),
        queryClient.invalidateQueries({ queryKey: getReadKitQueryKey(saved.id) }),
      ]);
      onSaved(saved);
    },
  });

  // A line left empty is dropped; one half filled in holds the form back.
  const complete =
    name.trim() !== "" &&
    lines.every(
      (line) =>
        (line.itemId === null && line.written.trim() === "") ||
        (line.itemId !== null && isPositive(lineWritten(line)))
    );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (complete) save.mutate();
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>
          {kit ? t("dialog.editTitle", { name: kit.name }) : t("dialog.addTitle")}
        </DialogTitle>
      </DialogHeader>
      <DialogBody className="flex flex-col gap-4">
        <Field label={t("dialog.name")}>
          <Input
            required
            maxLength={200}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <RecipeLinesField
          lines={lines}
          onChange={setLines}
          worked={worked}
          legend={t("dialog.lines")}
          hint={t("dialog.linesHint")}
          measures={false}
        />
        <Field label={t("dialog.notes")}>
          <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
        </Field>
        {save.isError && (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(save.error, t, "kits.saveFailed")}
          </p>
        )}
      </DialogBody>
      <DialogFooter
        submitLabel={t("hoard:common.save")}
        pending={save.isPending}
        pendingLabel={t("hoard:common.saving")}
        disabled={!complete}
      />
    </form>
  );
}
