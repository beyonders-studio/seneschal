import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { type CategoryKind, type SettingsTypeRead, TypeShape } from "@/api/generated/hoard.schemas";
import {
  createSettingsType,
  deleteSettingsType,
  getListSettingsCategoriesQueryKey,
  getListSettingsTypesQueryKey,
  updateSettingsType,
  useListSettingsTypes,
} from "@/api/generated/settings/settings";
import { NamedList } from "@/features/settings/NamedList";
import { useTypeName } from "@/features/settings/names";
import { SettingChoice } from "@/features/settings/SettingChoice";
import { SettingsSection } from "@/features/settings/SettingsSection";
import { errorMessage } from "@/lib/errors";
import { useKinds } from "@/lib/features";
import { Badge } from "@/ui/badge";

/** The shapes each kind's types take, the first its default type's, as the
 *  backend's `SHAPES` holds them. */
const SHAPES: Record<CategoryKind, TypeShape[]> = {
  material: [TypeShape.ingredient, TypeShape.packaging, TypeShape.chemical],
  base: [TypeShape.base],
  product: [TypeShape.made, TypeShape.bought, TypeShape.bundle],
};

/** The types of material, base and product, each kind its own and side by
 *  side, with the shape each one's page is drawn as until it is laid out. A
 *  kind's default type stays. */
export function TypesSection() {
  const { t } = useTranslation("catalog");
  const queryClient = useQueryClient();
  const types = useListSettingsTypes().data?.items;
  const kinds = useKinds();
  const typeName = useTypeName();
  const queryKey = getListSettingsTypesQueryKey();
  const shape = (type: SettingsTypeRead) => (
    <span className="inline-flex items-center gap-2">
      {SHAPES[type.kind].length > 1 ? (
        <SettingChoice
          label={t("settings.types.shape", { name: typeName(type) })}
          value={type.shape}
          choices={SHAPES[type.kind].map((each) => ({
            value: each,
            label: t(`settings.types.shapes.${each}`),
          }))}
          save={(chosen) => updateSettingsType(type.id, { shape: chosen })}
          queryKey={queryKey}
          failed={(error) => errorMessage(error, t, "settings.saveFailed")}
        />
      ) : (
        t(`settings.types.shapes.${type.shape}`)
      )}
      {type.is_default && <Badge variant="outline">{t("settings.types.default")}</Badge>}
    </span>
  );
  return (
    <SettingsSection
      id="types"
      title={t("settings.types.title")}
      description={t("settings.types.hint")}
      tables
    >
      <div className="grid grid-cols-fill-80 gap-6">
        {kinds.map((kind) => (
          <div key={kind} className="flex min-w-0 flex-col gap-2">
            <h3 className="text-sm font-medium">{t(`settings.types.${kind}`)}</h3>
            <NamedList
              words={`types.${kind}s`}
              items={types?.filter((type) => type.kind === kind)}
              queryKey={queryKey}
              nameOf={typeName}
              add={(name) => createSettingsType({ kind, name })}
              rename={(type, name) => updateSettingsType(type.id, { name })}
              remove={async (type) => {
                await deleteSettingsType(type.id);
                // The categories naming it as their default no longer do.
                await queryClient.invalidateQueries({
                  queryKey: getListSettingsCategoriesQueryKey(),
                });
              }}
              removable={(type) => !type.is_default}
              columns={[{ id: "shape", header: t("settings.types.shapeColumn"), cell: shape }]}
            />
          </div>
        ))}
      </div>
    </SettingsSection>
  );
}
