import { FileImage } from "@seneschal/app/files";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  createProductImage,
  deleteProductImage,
  getListProductImagesQueryKey,
  useListProductImages,
} from "@/api/generated/products/products";
import { toast } from "@/components/Toaster";
import { IMAGE_TYPES, pictureRefused } from "@/features/items/ItemPicture";
import { errorMessage } from "@/lib/errors";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { FileDropArea } from "@/ui/file-drop";

/** Where a product's image is read from. */
export const imageUrl = (productId: number, imageId: number) =>
  `/api/v1/products/${productId}/images/${imageId}`;

/** A product's pictures, first to last, and adding and removing them while
 *  Hoard may change. Without any, the picture a synced store shows it with
 *  (`storeImage`), marked as the store's. */
export function ProductImages({
  productId,
  name,
  storeImage,
}: {
  productId: number;
  name: string;
  storeImage?: string | null;
}) {
  const { t } = useTranslation("catalog");
  const { read_only } = useSession();
  const queryClient = useQueryClient();
  const images = useListProductImages(productId).data ?? [];
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: getListProductImagesQueryKey(productId) });
  const add = useMutation({
    mutationFn: (file: File) =>
      createProductImage(productId, file, { headers: { "Content-Type": file.type } }),
    onSuccess: refresh,
    onError: (error) => toast.error(errorMessage(error, t, "products.imageFailed")),
  });
  const remove = useMutation({
    mutationFn: (imageId: number) => deleteProductImage(productId, imageId),
    onSuccess: refresh,
    onError: (error) => toast.error(errorMessage(error, t, "products.imageFailed")),
  });

  const addFile = (file: File) => {
    const refused = pictureRefused(file, t);
    if (refused) return toast.error(refused);
    add.mutate(file);
  };

  return (
    <div className="flex flex-col gap-3">
      {images.length === 0 && storeImage && (
        <figure className="flex w-32 flex-col gap-1">
          <img
            src={storeImage}
            alt={t("products.imageOf", { name, number: 1 })}
            referrerPolicy="no-referrer"
            className="aspect-square w-full rounded-md border object-cover"
          />
          <figcaption className="text-xs text-muted-foreground">
            {t("products.storeImage")}
          </figcaption>
        </figure>
      )}
      {images.length === 0 && !storeImage && read_only && (
        <p className="text-sm text-muted-foreground">{t("products.noImages")}</p>
      )}
      {images.length > 0 && (
        <ul className="grid grid-cols-fill-32/6 gap-3">
          {images.map((image, index) => (
            <li key={image.id} className="relative overflow-hidden rounded-md border">
              <FileImage
                path={imageUrl(productId, image.id)}
                alt={t("products.imageOf", { name, number: index + 1 })}
                className="aspect-square w-full object-cover"
              />
              {!read_only && (
                <Button
                  variant="secondary"
                  size="icon-sm"
                  className="absolute top-1 right-1"
                  aria-label={t("products.removeImage", { number: index + 1 })}
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(image.id)}
                >
                  <Trash2 aria-hidden />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {!read_only && (
        <FileDropArea
          accept={IMAGE_TYPES.join(",")}
          onFile={addFile}
          prompt={t("products.imagePrompt")}
          disabled={add.isPending}
        />
      )}
    </div>
  );
}
