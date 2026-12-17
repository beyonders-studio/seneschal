import { FileImage } from "@seneschal/app/files";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { ProductDetail } from "@/api/generated/hoard.schemas";
import {
  createProductImage,
  deleteProductImage,
  getListProductImagesQueryKey,
  useListProductImages,
} from "@/api/generated/products/products";
import { useReadStoreProduct } from "@/api/generated/stores/stores";
import { toast } from "@/components/Toaster";
import { IMAGE_TYPES, pictureRefused } from "@/features/items/ItemPicture";
import { errorMessage } from "@/lib/errors";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { FileDropArea } from "@/ui/file-drop";

/** Where a product's image is read from. */
export const imageUrl = (productId: number, imageId: number) =>
  `/api/v1/products/${productId}/images/${imageId}`;

/** A product's pictures, first to last. A product a synced store sells
 *  shows the store's, which change in the store; any other keeps its own,
 *  added and removed while Hoard may change. */
export function ProductImages({ product }: { product: ProductDetail }) {
  const { t } = useTranslation("catalog");
  const { read_only } = useSession();
  const queryClient = useQueryClient();
  const productId = product.id;
  const sold = product.store_products.length > 0;
  const images = useListProductImages(productId).data?.items ?? [];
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
      {product.store_products.map((held) => (
        <StorePictures
          key={`${held.store_id}:${held.product_id}`}
          storeId={held.store_id}
          productId={held.product_id}
          name={product.name}
        />
      ))}
      {!sold && images.length === 0 && read_only && (
        <p className="text-sm text-muted-foreground">{t("products.noImages")}</p>
      )}
      {images.length > 0 && (
        <ul className="grid grid-cols-fill-32/6 gap-3">
          {images.map((image, index) => (
            <li key={image.id} className="relative overflow-hidden rounded-md border">
              <FileImage
                path={imageUrl(productId, image.id)}
                alt={t("products.imageOf", { name: product.name, number: index + 1 })}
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
      {!read_only && !sold && (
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

/** The pictures a store shows a product with, as Hoard's copy holds them:
 *  only those it serves over HTTPS. */
function StorePictures({
  storeId,
  productId,
  name,
}: {
  storeId: number;
  productId: string;
  name: string;
}) {
  const { t } = useTranslation("catalog");
  const read = useReadStoreProduct(storeId, productId);
  if (!read.data) return null;
  const images = read.data.images.filter((image) => image.url.startsWith("https://"));
  return (
    <figure className="flex flex-col gap-2">
      {images.length > 0 && (
        <ul className="grid grid-cols-fill-32/6 gap-3">
          {images.map((image, index) => (
            <li key={image.id ?? image.url} className="overflow-hidden rounded-md border">
              <img
                src={image.url}
                alt={image.alt || t("products.imageOf", { name, number: index + 1 })}
                loading="lazy"
                referrerPolicy="no-referrer"
                className="aspect-square w-full object-cover"
              />
            </li>
          ))}
        </ul>
      )}
      <figcaption className="text-xs text-muted-foreground">
        {t(images.length > 0 ? "products.storeImages" : "products.noStoreImages", {
          section: t("stores:product.title"),
        })}
      </figcaption>
    </figure>
  );
}
