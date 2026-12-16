import axios from "axios";
import type { TFunction } from "i18next";

/**
 * Why Hoard refused a call, in the reader's words: the API's code looked
 * up as `errors.<code>` in `t`'s own namespace, then among
 * Hoard's common codes (`hoard:errors.<code>`), else the words `fallbackKey`
 * names. Each area maps its own codes in its namespace.
 */
export function errorMessage(error: unknown, t: TFunction, fallbackKey: string): string {
  const code = axios.isAxiosError(error) ? error.response?.data?.code : undefined;
  if (typeof code !== "string") return t(fallbackKey);
  return t([`errors.${code}`, `hoard:errors.${code}`, fallbackKey]);
}
