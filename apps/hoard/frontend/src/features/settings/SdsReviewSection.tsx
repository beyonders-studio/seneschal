import { useTranslation } from "react-i18next";

import {
  getReadSettingsQueryKey,
  updateSettings,
  useReadSettings,
} from "@/api/generated/settings/settings";
import { SettingChoice } from "@/features/settings/SettingChoice";
import { SettingsSection } from "@/features/settings/SettingsSection";
import { errorMessage } from "@/lib/errors";

/** The value that stands for never flagging a sheet as due for review. */
const NEVER = "never";
/** The years a sheet may be reviewed after, beside never. */
const YEARS = [1, 2, 3, 5];

/** How many years after its revision a safety data sheet is flagged as due
 *  for review in the binder, or never: every member reads it, and an admin
 *  changes it. */
export function SdsReviewSection() {
  const { t } = useTranslation("sds");
  const settings = useReadSettings().data;
  if (!settings) return null;
  const held = settings.sds_review_years ?? null;
  return (
    <SettingsSection id="sdsReview" title={t("review.title")}>
      <p className="text-sm text-muted-foreground">{t("review.description")}</p>
      <SettingChoice
        label={t("review.label")}
        value={held === null ? NEVER : String(held)}
        choices={[
          { value: NEVER, label: t("review.never") },
          ...[...new Set([...YEARS, ...(held === null ? [] : [held])])]
            .sort((one, other) => one - other)
            .map((years) => ({ value: String(years), label: t("review.years", { count: years }) })),
        ]}
        save={(chosen) =>
          updateSettings({ sds_review_years: chosen === NEVER ? null : Number(chosen) })
        }
        queryKey={getReadSettingsQueryKey()}
        failed={(error) => errorMessage(error, t, "catalog:settings.saveFailed")}
      />
    </SettingsSection>
  );
}
