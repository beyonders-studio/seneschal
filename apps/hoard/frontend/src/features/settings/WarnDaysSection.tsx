import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getReadSettingsQueryKey,
  updateSettings,
  useReadSettings,
} from "@/api/generated/settings/settings";
import { toast } from "@/components/Toaster";
import { days } from "@/features/items/CureDaysField";
import { useChangesSettings } from "@/features/settings/NamedList";
import { SettingsSection } from "@/features/settings/SettingsSection";
import { errorMessage } from "@/lib/errors";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";

/** How many days before a lot expires it is flagged as expiring soon, for an
 *  item that neither it nor its category names: every member reads it, and
 *  an admin changes it. */
export function WarnDaysSection() {
  const { t } = useTranslation("catalog");
  const settings = useReadSettings().data;
  const changes = useChangesSettings();
  if (!settings) return null;
  return (
    <SettingsSection id="warnDays" title={t("settings.warnDays.title")}>
      <p className="text-sm text-muted-foreground">{t("settings.warnDays.description")}</p>
      {changes ? (
        <WarnDaysForm key={settings.warn_days} current={settings.warn_days} />
      ) : (
        <p className="text-sm">{t("items.warnDaysValue", { count: settings.warn_days })}</p>
      )}
    </SettingsSection>
  );
}

function WarnDaysForm({ current }: { current: number }) {
  const { t } = useTranslation("catalog");
  const queryClient = useQueryClient();
  const [value, setValue] = useState(String(current));
  const typed = days(value);
  const save = useMutation({
    mutationFn: (warn_days: number) => updateSettings({ warn_days }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: getReadSettingsQueryKey() });
      toast.success(t("settings.warnDays.saved"));
    },
    onError: (error) => toast.error(errorMessage(error, t, "settings.saveFailed")),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (typed !== null) save.mutate(typed);
  };
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
      <Field label={t("settings.warnDays.field")}>
        <Input
          type="number"
          min={0}
          max={3650}
          step={1}
          inputMode="numeric"
          value={value}
          className="w-32"
          onChange={(event) => setValue(event.target.value)}
        />
      </Field>
      <Button type="submit" pending={save.isPending} disabled={typed === null || typed === current}>
        {t("hoard:common.save")}
      </Button>
    </form>
  );
}
