/**
 * The core's auth routes (`seneschal_core.auth` and `seneschal_core.sign_in`),
 * which every app serves under `/api/v1/auth`, called through the app's own
 * axios instance so its base address, interceptors and tests apply.
 */

import type { AxiosInstance } from "axios";

export type Theme = "light" | "dark";

/** Who is signed in, where, and where the organization stands. */
export interface Me {
  member_ref: string;
  community_ref: string;
  initiative_id: number | null;
  page: string;
  admin: boolean;
  permissions: string[];
  theme: Theme | null;
  locale: string | null;
  read_only: boolean;
  plan: string | null;
}

/** A place someone may open the app in: a community as a whole, or an
 *  initiative in it. */
export interface Place {
  /** The app's own id for the community. */
  organization_id: number;
  community_name: string | null;
  /** Null for the community as a whole. */
  initiative_id: number | null;
  initiative_name: string | null;
}

/** The place to open: its community, and its initiative or null for the
 *  community as a whole. */
export type PlacePick = Pick<Place, "organization_id" | "initiative_id">;

/** Where someone signed in outside Initiative's frame stands: their session
 *  in the place it is open in, none until they pick one, and every place they
 *  may open the app in. */
export interface SignedIn {
  me: Me | null;
  places: Place[];
}

/** A phone app's session in its place (none until one is picked), its expiry
 *  and the renewal that renews it. */
export interface DeviceSession extends SignedIn {
  session: string | null;
  session_expires_at: string | null;
  renewal: string;
}

/** A phone app's renewal, from its install. */
interface DeviceRenewal {
  renewal: string;
  install: string;
}

/** The sign-ins an app offers at its own address. */
export interface SignInOffer {
  app: string;
  browser: boolean;
  device: boolean;
}

export const AUTH = "/api/v1/auth";

let client: AxiosInstance | null = null;

/** Make `api` the instance every call here goes through. Called at boot. */
export function bindApiClient(api: AxiosInstance): void {
  client = api;
}

/** The app's axios instance, which `bindApiClient` named. */
export const api = (): AxiosInstance => {
  if (!client) throw new Error("call bindApiClient before the auth routes");
  return client;
};

const data = <T>(request: Promise<{ data: T }>): Promise<T> => request.then(({ data }) => data);

export const auth = {
  exchangeHandoff: (body: { handoff_token: string; theme: Theme | null; locale: string }) =>
    data(api().post<Me>(`${AUTH}/handoff/exchange`, body)),
  readMe: () => data(api().get<Me>(`${AUTH}/me`)),
  refresh: () => data(api().post<SignedIn>(`${AUTH}/refresh`)),
  place: ({ organization_id, initiative_id }: PlacePick) =>
    data(api().post<SignedIn>(`${AUTH}/place`, { organization_id, initiative_id })),
  signOut: () => data(api().post<void>(`${AUTH}/sign-out`)),
  offer: () => data(api().get<SignInOffer>(`${AUTH}/sign-in`)),
  deviceToken: (body: { code: string; verifier: string; install: string }) =>
    data(api().post<DeviceSession>(`${AUTH}/device/token`, body)),
  deviceRefresh: (body: DeviceRenewal) =>
    data(api().post<DeviceSession>(`${AUTH}/device/refresh`, body)),
  devicePlace: (
    { renewal, install }: DeviceRenewal,
    { organization_id, initiative_id }: PlacePick
  ) =>
    data(
      api().post<DeviceSession>(`${AUTH}/device/place`, {
        renewal,
        install,
        organization_id,
        initiative_id,
      })
    ),
  deviceSignOut: (body: DeviceRenewal) => data(api().post<void>(`${AUTH}/device/sign-out`, body)),
};
