/**
 * A phone app's session. The session itself is kept in memory and sent as a
 * Bearer token; the renewal is kept on the phone, out of its backups, and
 * spent once for each new session, from this install. The sign-in reaches
 * every place the person may open the app in, and the session is open in one
 * of them at a time. Renewing, and opening the session in another place,
 * happens one at a time: a renewal spent twice ends the sign-in.
 */

import { type AxiosInstance, type InternalAxiosRequestConfig, isAxiosError } from "axios";

import { AUTH, auth, type DeviceSession, type PlacePick, type SignedIn } from "../auth";
import { installId } from "./server";
import { getItem, KEYS, removeItem, setItem } from "./storage";

/** Renew this long before the session expires, rather than meet a 401. */
const EARLY_MS = 30_000;

let session: { token: string; expiresAt: number } | null = null;
let spending: Promise<unknown> = Promise.resolve();
let renewing: Promise<SignedIn | null> | null = null;
const endings = new Set<(standing: SignedIn | null) => void>();

/** Keep the session `answer` carries, when it opened one, and the renewal
 *  that replaces the one spent. */
export async function adopt(answer: DeviceSession): Promise<SignedIn> {
  session =
    answer.session && answer.session_expires_at
      ? { token: answer.session, expiresAt: Date.parse(answer.session_expires_at) }
      : null;
  await setItem(KEYS.renewal, answer.renewal);
  return { me: answer.me, places: answer.places };
}

/** Whether the phone holds a sign-in to renew. */
export const holdsSignIn = (): boolean => getItem(KEYS.renewal) !== null;

/**
 * Call `ended` when the session ends while the app runs: with where the
 * person stands when its place has closed, null when the sign-in has ended.
 * Returns the undo.
 */
export function onSessionEnded(ended: (standing: SignedIn | null) => void): () => void {
  endings.add(ended);
  return () => endings.delete(ended);
}

async function forget(): Promise<void> {
  session = null;
  await removeItem(KEYS.renewal);
}

/** Spend the renewal once the one before it is spent. */
function spend(place?: PlacePick): Promise<SignedIn | null> {
  const spent = spending.then(async () => {
    const renewal = getItem(KEYS.renewal);
    if (!renewal) return null;
    const held = { renewal, install: installId() };
    try {
      return await adopt(await (place ? auth.devicePlace(held, place) : auth.deviceRefresh(held)));
    } catch (error) {
      if (isAxiosError(error) && error.response?.status === 401) {
        await forget();
        return null;
      }
      throw error;
    }
  });
  spending = spent.catch(() => undefined);
  return spent;
}

/**
 * Spend the renewal for a new session, in `place` or in the place it keeps
 * open: where the person stands, or null when the sign-in has ended. Throws
 * when the server couldn't answer, which leaves the renewal as it was.
 */
export function renew(place?: PlacePick): Promise<SignedIn | null> {
  if (place) return spend(place);
  renewing ??= spend().finally(() => {
    renewing = null;
  });
  return renewing;
}

/** End the sign-in here and on the server. The person stays signed in to Initiative. */
export async function signOut(): Promise<void> {
  const renewal = getItem(KEYS.renewal);
  await forget();
  if (renewal) await auth.deviceSignOut({ renewal, install: installId() }).catch(() => undefined);
}

type Retried = InternalAxiosRequestConfig & { _renewed?: boolean };

/**
 * Send the session with `client`'s calls, renewing it shortly before it
 * expires and once when a call finds it ended. Returns the undo.
 */
export function sendSession(client: AxiosInstance): () => void {
  const request = client.interceptors.request.use(async (config) => {
    if (config.url?.startsWith(`${AUTH}/device/`)) return config;
    if (session && Date.now() > session.expiresAt - EARLY_MS) {
      await renew().catch(() => undefined);
    }
    if (session) config.headers.set("Authorization", `Bearer ${session.token}`);
    return config;
  });
  const response = client.interceptors.response.use(undefined, async (error: unknown) => {
    const config = isAxiosError(error) ? (error.config as Retried | undefined) : undefined;
    const unauthorized = isAxiosError(error) && error.response?.status === 401;
    if (!unauthorized || !config || config._renewed || config.url?.startsWith(`${AUTH}/device/`)) {
      throw error;
    }
    const standing = await renew();
    if (!standing?.me) {
      for (const ended of endings) ended(standing);
      throw error;
    }
    return client({ ...config, _renewed: true } as Retried);
  });
  return () => {
    client.interceptors.request.eject(request);
    client.interceptors.response.eject(response);
  };
}
