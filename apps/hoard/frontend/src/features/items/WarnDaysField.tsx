import { useTranslation } from "react-i18next";

import { Field } from "@/ui/field";
import { Input } from "@/ui/input";

/**
 * How many days before one of an item's lots expires it is flagged as
 * expiring soon, in whole days; empty takes its category's.
 */
export function WarnDaysField({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation("catalog");
  return (
    <Field label={t("items.warnDays")} hint={t("items.warnDaysHint")}>
      <Input
        type="number"
        min={0}
        max={3650}
        step={1}
        inputMode="numeric"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

/** An item's warning days, as its page shows them; nothing when it takes its category's. */
export function WarnDays({ days }: { days: number | null }) {
  const { t } = useTranslation("catalog");
  return days !== null && t("items.warnDaysValue", { count: days });
}
