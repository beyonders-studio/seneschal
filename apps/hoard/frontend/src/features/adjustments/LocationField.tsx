import { useTranslation } from "react-i18next";

import { useListSettingsLocations } from "@/api/generated/settings/settings";
import { useLocationName } from "@/features/settings/names";
import { Field } from "@/ui/field";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

/** The location a movement happens at: the main location until there are
 *  others to choose. `value` is null for the main location before it is made. */
export function LocationField({
  value,
  onChange,
}: {
  value: number | null;
  onChange: (value: number) => void;
}) {
  const { t } = useTranslation("movements");
  const locations = useListSettingsLocations().data?.items ?? [];
  const locationName = useLocationName();
  const chosen = value ?? locations.find((place) => place.main)?.id;
  return (
    <Field label={t("hoard:common.location")}>
      <Select
        value={chosen === undefined ? "" : String(chosen)}
        onValueChange={(next) => onChange(Number(next))}
        disabled={locations.length < 2}
      >
        <SelectTrigger>
          <SelectValue placeholder={t("hoard:common.mainLocation")} />
        </SelectTrigger>
        <SelectContent>
          {locations.map((place) => (
            <SelectItem key={place.id} value={String(place.id)}>
              {locationName(place)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  );
}
