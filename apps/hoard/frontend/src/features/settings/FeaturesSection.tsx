import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import {
  getReadSettingsQueryKey,
  updateSettings,
  useReadSettings,
} from "@/api/generated/settings/settings";
import { toast } from "@/components/Toaster";
import { useChangesSettings } from "@/features/settings/NamedList";
import { SettingsSection } from "@/features/settings/SettingsSection";
import { errorMessage } from "@/lib/errors";
import { type Feature, useFeatures } from "@/lib/features";
import { Label } from "@/ui/label";
import { Switch } from "@/ui/switch";

const FEATURES: Feature[] = ["making", "selling", "kits"];

/** What Hoard is for: whether the organization makes things, sells things
 *  and records what is used up by kit. Off, their pages and settings are
 *  hidden, and kept as they are; every member reads it, and an admin
 *  switches it. */
export function FeaturesSection() {
  const { t } = useTranslation("catalog");
  const queryClient = useQueryClient();
  const settings = useReadSettings().data;
  const on = useFeatures();
  const changes = useChangesSettings();
  const save = useMutation({
    mutationFn: (change: Partial<Record<Feature, boolean>>) => updateSettings(change),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: getReadSettingsQueryKey() });
      toast.success(t("settings.features.saved"));
    },
    onError: (error) => toast.error(errorMessage(error, t, "settings.saveFailed")),
  });
  if (!settings) return null;
  return (
    <SettingsSection id="features" title={t("settings.features.title")}>
      <p className="text-sm text-muted-foreground">{t("settings.features.description")}</p>
      <div className="flex flex-col gap-3">
        {FEATURES.map((feature) => (
          <div key={feature} className="flex flex-col gap-1">
            {changes ? (
              <span className="inline-flex items-center gap-2">
                <Switch
                  id={`feature-${feature}`}
                  checked={on[feature]}
                  disabled={save.isPending}
                  onCheckedChange={(on) => save.mutate({ [feature]: on })}
                />
                <Label htmlFor={`feature-${feature}`} className="text-sm font-normal">
                  {t(`settings.features.${feature}.field`)}
                </Label>
              </span>
            ) : (
              <p className="text-sm">
                {t(`settings.features.${feature}.field`)}:{" "}
                {t(on[feature] ? "settings.features.on" : "settings.features.off")}
              </p>
            )}
            <p className="text-sm text-muted-foreground">
              {t(`settings.features.${feature}.hint`)}
            </p>
          </div>
        ))}
      </div>
    </SettingsSection>
  );
}
