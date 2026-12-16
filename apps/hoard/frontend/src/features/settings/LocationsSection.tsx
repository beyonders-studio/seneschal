import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import type { SettingsLocationRead } from "@/api/generated/hoard.schemas";
import {
  createSettingsLocation,
  deleteSettingsLocation,
  getListSettingsLocationsQueryKey,
  updateSettingsLocation,
  useListSettingsLocations,
} from "@/api/generated/settings/settings";
import { toast } from "@/components/Toaster";
import { ContactPicker, useContactNames } from "@/features/contacts/ContactPicker";
import { NamedList, useChangesSettings } from "@/features/settings/NamedList";
import { useLocationName } from "@/features/settings/names";
import { SettingsSection } from "@/features/settings/SettingsSection";
import { errorMessage } from "@/lib/errors";
import { Badge } from "@/ui/badge";
import { Switch } from "@/ui/switch";

/** The places stock is kept: the main location, which stays, and the rest,
 *  each with the contact holding its address, which may be a consignee's. */
export function LocationsSection() {
  const { t } = useTranslation("catalog");
  const nameOf = useLocationName();
  return (
    <SettingsSection
      id="locations"
      title={t("settings.locations.title")}
      description={t("settings.locations.description")}
      tables
    >
      <NamedList
        words="locations"
        items={useListSettingsLocations().data?.items}
        queryKey={getListSettingsLocationsQueryKey()}
        nameOf={nameOf}
        add={(name) => createSettingsLocation({ name })}
        rename={(location, name) => updateSettingsLocation(location.id, { name })}
        remove={(location) => deleteSettingsLocation(location.id)}
        removable={(location) => !location.main}
        columns={[
          {
            id: "contact",
            header: t("settings.locations.contactColumn"),
            cell: (location) => <LocationContact location={location} name={nameOf(location)} />,
          },
          {
            id: "consignee",
            header: t("settings.locations.consignee"),
            cell: (location) =>
              !location.main && <LocationConsignee location={location} name={nameOf(location)} />,
          },
        ]}
      />
    </SettingsSection>
  );
}

/** The contact holding a location's address and phone, which an admin picks
 *  among the community's contacts; everyone else reads its name. */
function LocationContact({ location, name }: { location: SettingsLocationRead; name: string }) {
  const { t } = useTranslation("catalog");
  const queries = useQueryClient();
  const changes = useChangesSettings();
  const contactName = useContactNames();
  const save = useMutation({
    mutationFn: (contactId: number | null) =>
      updateSettingsLocation(location.id, { name: location.name, contact_id: contactId }),
    onSuccess: () => queries.invalidateQueries({ queryKey: getListSettingsLocationsQueryKey() }),
    onError: (error) => toast.error(errorMessage(error, t, "settings.saveFailed")),
  });
  if (!changes)
    return <span className="text-muted-foreground">{contactName(location.contact_id)}</span>;
  return (
    <ContactPicker
      of="locations"
      label={t("settings.locations.contact", { name })}
      labelHidden
      value={location.contact_id}
      onChange={(contactId) => save.mutate(contactId)}
    />
  );
}

/** Whether a location is a consignee's, a shop holding stock to sell, whose
 *  stock is consigned and never offered to a store. An admin marks it once
 *  it names its contact; everyone else sees the mark. */
function LocationConsignee({ location, name }: { location: SettingsLocationRead; name: string }) {
  const { t } = useTranslation("catalog");
  const queries = useQueryClient();
  const changes = useChangesSettings();
  const save = useMutation({
    mutationFn: (consignee: boolean) =>
      updateSettingsLocation(location.id, { name: location.name, consignee }),
    onSuccess: () => queries.invalidateQueries({ queryKey: getListSettingsLocationsQueryKey() }),
    onError: (error) => toast.error(errorMessage(error, t, "settings.saveFailed")),
  });
  if (!changes)
    return location.consignee ? (
      <Badge variant="outline">{t("settings.locations.consignee")}</Badge>
    ) : null;
  return (
    <Switch
      checked={location.consignee}
      disabled={location.contact_id === null || save.isPending}
      onCheckedChange={(consignee) => save.mutate(consignee)}
      aria-label={t("settings.locations.consigneeOf", { name })}
    />
  );
}
