import { useState } from "react";
import { useTranslation } from "react-i18next";

import { days } from "@/features/items/CureDaysField";
import { IdSelect } from "@/features/items/IdSelect";
import { Field, FieldContext } from "@/ui/field";
import { Input } from "@/ui/input";

/** The units days after opening are typed in, each as the days it counts:
 *  a month counts 30. */
const UNITS = [
  { days: 30, key: "months" },
  { days: 7, key: "weeks" },
  { days: 1, key: "days" },
] as const;

/** The largest unit `count` days is a whole number of. */
const unitOf = (count: number | null) =>
  UNITS.find((unit) => count !== null && count > 0 && count % unit.days === 0) ?? UNITS[2];

/**
 * How long one of an item's lots keeps once opened, typed in days, weeks or
 * months and kept in days; empty for no limit beyond the lot's expiry.
 * `value` is the days, as typed into the dialog's state.
 */
export function OpenDaysField({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation("catalog");
  const [per, setPer] = useState<number>(() => unitOf(days(value)).days);
  const [count, setCount] = useState(() => {
    const held = days(value);
    return held === null ? "" : String(held / unitOf(held).days);
  });
  const report = (typed: string, unit: number) => {
    setCount(typed);
    setPer(unit);
    const counted = days(typed);
    onChange(counted === null ? "" : String(counted * unit));
  };
  return (
    <Field label={t("items.openDays")} hint={t("items.openDaysHint")}>
      <div className="flex gap-2">
        <Input
          type="number"
          min={0}
          step={1}
          inputMode="numeric"
          value={count}
          className="w-24"
          onChange={(event) => report(event.target.value, per)}
        />
        {/* The field names the count; the unit is named on its own. */}
        <FieldContext value={null}>
          <IdSelect
            aria-label={t("items.openDaysUnit")}
            value={per}
            options={UNITS.map((unit) => ({
              id: unit.days,
              name: t(`items.openDaysUnits.${unit.key}`),
            }))}
            onChange={(unit) => report(count, unit ?? 1)}
          />
        </FieldContext>
      </div>
    </Field>
  );
}

/** How long an item keeps once opened, as its page shows it; nothing for no limit. */
export function OpenDays({ days: count }: { days: number | null }) {
  const { t } = useTranslation("catalog");
  if (count === null) return null;
  if (count === 0) return t("items.openDaysSameDay");
  const unit = unitOf(count);
  return t(`items.openDaysValue.${unit.key}`, { count: count / unit.days });
}
