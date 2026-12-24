# Repository Guidelines

Seneschal is a family of business apps, each a container plug-in for
[Initiative](https://github.com/beyonders-studio/initiative). Hoard (inventory
and production) is the only app being built.

Keep planning and design documents in `history/` at the repository root, which
is gitignored.

## Layout

| Path | What | Names |
|---|---|---|
| `apps/hoard/backend` | The Hoard service: FastAPI, SQLModel, asyncpg, Alembic | Python package `hoard`, project `hoard` |
| `apps/hoard/frontend` | Hoard's pages, which Initiative shows in its iframe: Vite, React, TypeScript | npm package `@seneschal/hoard` |
| `packages/core` | What every app's backend shares: organization isolation, the Initiative connection (token checks, handoff, hooks, statements) | Python package `seneschal_core`, project `seneschal-core` |
| `packages/ui` | Initiative's UI kit, copied whole by the kit's own `src/ui/refresh.mjs`, which writes Initiative's versions of the packages it imports into its `package.json`; `scripts/kit-versions.mjs` gives the workspace's other packages the same, and `kit-refresh.yml` takes the kit from Initiative's dev each month. Nobody edits the copy | npm package `@seneschal/ui` |
| `packages/app` | What every app's pages share outside the kit: the session however the app was opened (framed, at its own address, as its phone app), the bar outside Initiative's frame, the phone app's runtime | npm package `@seneschal/app` |
| `packages/native` | What every phone app's build shares: the Capacitor config, the Android build's id, version and signing, and `seneschal-native`, which makes and checks an app's native project | npm package `@seneschal/native` |
| `scripts/ci/check` | The fast checks CI and the pre-push hook run | |

Each app has its own Docker image, database, plug-in manifest, `VERSION` and
`CHANGELOG.md` (`apps/hoard/VERSION`, `apps/hoard/CHANGELOG.md`).

## Commands

- `uv sync`: the Python workspace (root `pyproject.toml`), one `uv.lock`.
- `uv run ruff check`, `uv run ruff format --check`, `uv run ty check`,
  `uv run pytest`.
- `pnpm install`, then from the root: `pnpm lint` (Biome), `pnpm typecheck`,
  `pnpm test` (Vitest), `pnpm build`, `pnpm check:kit` (the kit copy is the
  stamped Initiative revision's, and every package takes its versions).
- `docker compose up -d db`: Postgres 17 for dev and tests, on port 5236.
- Ports in dev: Hoard's backend on 8300, its Vite dev server on 5300.
- **Hoard** in the editor's Run and Debug (`.vscode/launch.json`) runs Hoard
  without Initiative: Docker (started when it isn't running), Postgres, the
  repository's `.env` (made once), migrations and a fresh seed of a dev
  organization, the pages, and the API under the debugger. The browser opens
  on Stock, and the page's own sign-in lists the seeded people to sign in as
  (an admin, a maker, a packer); **Switch place** lists them again. The seed
  (`apps/hoard/backend/scripts/dev.py`) writes through Hoard's own API, and
  `dev_test.py` runs it in CI, so a change the data no longer fits fails
  there: change the seed with the API.

## Releasing an app

1. **Actions → Release** (`release.yml`): pick the app and what to do; tick
   **dry-run** to see it first. It runs the release workflow every Beyonders
   Studio repository shares (`beyonders-studio/.github`) as the release app,
   once a code owner approves the run (the `release` environment).
   - **patch**, **minor** or **major** cuts `release/<app>-v<version>` from
     `dev`: it sets `apps/<app>/VERSION`, names the changelog's `[Unreleased]`
     section `[<version>] - <date>` under a new empty one, and runs
     `scripts/release/prepare`, which raises `MIN_NATIVE_VERSION` when native
     code changed (or **force-native** is ticked) and regenerates the API
     client, whose files carry the version. Then it opens the pull request
     into `dev`, set to merge itself.
   - **backport** brings pull requests already merged into `dev`
     (**pull-requests**: `160, 164`) into an open release (**into**:
     `release/hoard-v0.13.0`): it cherry-picks them onto a `backport/` branch,
     runs `prepare` again, and opens a pull request into the release branch.
     A fix's changelog entry joins the release's own section.

   Anything else the release needs, such as a newer `MIN_APP_VERSION` in the
   backend's `scripts/export_plugin.py`, merges into `dev` before the cut, or
   is backported after it.
2. Each push to the release branch builds the app's release candidate
   (`publish.yml`): its image, with the phone app's bundle signed with the
   release key, scanned and tagged `candidate-<tree>`, after the commit's tree.
   The release pull request merges itself, as a merge commit, once it is
   approved and its checks pass. `tag-release.yml` then tags the release
   branch's last commit `<app>-v<version>` (`hoard-v0.12.0`) as the release
   app, whose tag push starts the workflows a workflow's own token would not,
   and deletes the branch. Only the release app and the organization's admins
   create `release/*` branches and `*-v*` tags, and a release branch changes
   only through a pull request (the repository's rulesets).
   On the tag, `publish.yml` publishes the tagged tree's candidate as
   `:<version>` (building, signing and scanning one first when the tree has
   none), makes the GitHub Release with the app's registry source (`scripts/release/registry-source.sh`: its
   listing, built by the plug-in SDK for that image by digest), and asks
   initiative-packages to pin it. The pin puts it in the packages our
   deployments read; each runs it on its next deploy.

An app with a phone app gets its Android release from the same tag
(`native.yml`): an APK signed with the app's release key, attached to the
GitHub Release, and an AAB kept as the run's artifact for uploading to Google
Play by hand. Each push to `dev` builds its dev app (`<appId>.dev`), signed
with its dev key. The keys live in Secret Manager
(`seneschal-<app>-android-<kind>`), and the signing job reaches them only from
its environment (`<app>-android-<kind>`) on that ref, as the infra
repository's `docs/runbooks/android-signing.md` sets up. A new phone app needs
that setup, and its tag pattern in `native.yml`, before its first release.

**Over the air.** An app's image carries its phone app's pages as a bundle,
with a statement of it (the app, version, SHA-256 and the oldest phone app it
runs on) signed with the project's update key: the release key on a release
branch or tag, the dev key on `dev`, read from Secret Manager in `publish.yml` once the
repository's `OTA_SIGNING` variable is `on`. A phone app takes a newer bundle
from its server (`seneschal_core.native`) when a key it trusts signed it for
that app (`packages/app/src/native/otaTrust.ts`: release apps trust the
release key and its backup, `.dev` apps the dev key), and asks for a newer app
instead when the bundle needs native code it lacks. `apps/<app>/MIN_NATIVE_VERSION`
is that oldest phone app: a release whose native code changed since the app's
last release tag raises it to the release's version: `scripts/release/prepare`
raises it, and `scripts/ci/check native` checks it on the release pull
request.

The listing's runtime (how a deployment runs the image, in the backend's
`scripts/export_plugin.py`) names only variables the app reads. A change to it,
a new setting or secret, needs the deployments' infrastructure to agree before
the release reaches them. `scripts/ci/check listing` builds the listing on
every pull request.

## Phone apps

An app with an `apps/<app>/native.json` (its id, name, URL scheme and cloud
address) has a phone app: Android for now, built with Capacitor from the same
pages the image serves.

- **Making one:** write `native.json`, then `node packages/native/bin/seneschal-native.mjs new <app>`.
  It adds `apps/<app>/frontend/android` and applies what every phone app
  shares. `apply <app>` reapplies it; CI fails when the committed project
  differs from what `apply` makes. Its icon and splash come from
  `apps/<app>/frontend/assets` (icon-only, icon-foreground, icon-background
  at 1024 px; splash, splash-dark at 2732 px): `assets <app>` makes them again
  after the images change.
- **Its version** is the app's `VERSION`: versionCode is
  `major*10000 + minor*100 + patch`.
- **The app's pages** wrap `SessionGate` from `@seneschal/app/session`, with
  the app's identity (`phone: {scheme, cloudOrigin}`), and await `prepareApp()`
  before rendering.
- **The backend** passes `device_scheme` to `SignIn`, and allows
  `phone_app_origins(<appId>)` through CORS.
- **Building it:** `pnpm native:sync` in the app's frontend, then build the
  project in `android/` (Java 21, the Android SDK). `.github/workflows/native.yml`
  builds every app's debug app on pull requests.

## How an app meets Initiative

- **One image per app** serves its API under `/api/v1` and its built pages
  from the same origin.
- **An app's API** follows Initiative's conventions. A list answers an object
  with its rows under `items` (`seneschal_core.api.ItemList`), making something
  answers 201, and no path ends in a slash. `PATCH` keeps what it isn't sent;
  `PUT` replaces the whole of what it names. A refusal (`refuse`) answers the
  standard error body (RFC 9457) with its code. `hoard/openapi_test.py` checks
  what the API document shows of them.
- **The plug-in platform's routes** sit outside `/api/v1`, at the paths the
  protocol fixes: `POST /v1/endpoints` and `POST /v1/hooks/{name}`, each
  carrying an Initiative-signed context or lifecycle token, and
  `GET /.well-known/initiative-plugin.json`, the app's manifest with the
  release it is (its `VERSION`, `<VERSION>-dev.<commit>` on a dev image),
  which Initiative holds it to.
- **Initiative's changes** reach an app at `POST /v1/deliveries`, from the
  webhook subscription it keeps for each organization at its `app_origin`
  (Hoard's `hoard/calendar_changes.py`). The plug-in SDK's `read_delivery`
  checks each against the secret kept for the subscription it names before
  anything acts on it.
- **Another plug-in's connection:** an app's connection may borrow one a
  plug-in of the same publisher lends (`borrow` and `lend` in their
  manifests), once the community allows the app to use that plug-in. The app
  checks it in `after_connect` with the lent token, asks Initiative for that
  token by the connection's handle each time (`connection_token`), and hears
  the plug-in's events through a subscription. Hoard reaches a Shopify store
  through the Shopify plug-in this way (`hoard.channels.BORROWED`).
- **Backups:** Initiative asks an app for its own part of a community's
  backup, and hands the part back to restore, through the `backup` and
  `restore` hooks (`seneschal_core.parts`). Hoard's part is its organization's
  rows (`hoard/backups.py`): a new organization table is either kept there,
  with what its references and Initiative's ids are, or left out.
- **Hoard's pages** are `/stock`, `/production` and `/reports` at initiative
  level and `/settings` at community level.
- **Pages** receive Initiative's one-minute handoff over the parent bridge,
  exchange it at `POST /api/v1/auth/handoff/exchange` for the app's own signed
  session, and read who is signed in at `GET /api/v1/auth/me`.
- **At an app's own address** nobody frames the pages, so people sign in with
  their Initiative account (Sign in with Initiative, `seneschal_core.sign_in`,
  the manifest's `sign_in`). The session is renewed from a renewal that is
  spent once (`sign_ins`); one presented again ends the whole sign-in. Without
  `<APP>_SEALING_KEY` an app opens only inside Initiative. An unsafe request
  carrying an app's cookie must come from its own origin
  (`seneschal_core.csrf`).
- **An MCP client** (an assistant on the person's computer) reaches an app at
  `/api/v1/mcp` wherever Sign in with Initiative is offered. The app is the
  client's OAuth authorization server, the plug-in SDK's
  (`seneschal_core.sign_in.mcp_authorization`): the client registers with a
  loopback redirect and gets a Bearer session and a refresh token from the
  same sign-in chain. Its tools are the app's own routes, called in process
  with that session (`seneschal_core.mcp`, over the SDK's server), and only
  the ones the app names (Hoard's `hoard/mcp.py`). A new route is not a tool
  until it is named there.
- **Metrics** (`seneschal_core.metrics`): each app reports its requests by
  route template, its pool, its version and its background runners, under its
  own prefix (Hoard's `hoard_`), at `GET /api/v1/metrics` for a scrape
  presenting `METRICS_TOKEN`, which its listing's runtime declares; unset, the
  route answers 404. A loop the lifespan starts goes through
  `seneschal_core.runners.start` with its `Runner`: a stable name, and how
  long it may go without coming round before it counts as wedged. It ticks at
  each pass and each organization's turn. No label names an organization, a
  community or a person.
- The plug-in contract is the plug-in SDK's
  ([initiative-plugin-sdk](https://github.com/beyonders-studio/initiative-plugin-sdk)).
- `scripts/ci/check`: what CI runs, for what the branch changed against
  `origin/dev`; `scripts/ci/check all` runs everything.

## The database

**Two logins, never one.**

- `hoard_owner` (`HOARD_DATABASE_URL`) runs migrations and owns the tables. It
  never serves a request.
- `hoard_app` (`HOARD_DATABASE_URL_APP`) serves requests. It is not a
  superuser, does not bypass row security, and owns nothing. Hoard refuses to
  start on a serving login that breaks any of these.

**One organization per community install.** Every table but the organization
registry and the record of spent tokens carries `organization_id`, references
the registry, and has row security enabled and forced with one policy:
`organization_id` equals the transaction's organization (`app.organization_id`).
An unset organization matches no row. A token Initiative sends is spent before
any organization is known, so its record names none; the serving login holds
nothing on it and spends a token only through `spend_token`. The organization is set transaction-locally at the start of
every transaction, and comes only from a token Initiative signed: never from a
path, query, body or header. A catalog test fails on any table that lacks the
column, the forced row security or the policy.

**Tests** read `TEST_POSTGRES_URL`, a superuser URL (default
`postgresql://postgres:postgres@localhost:5236/postgres`), and each run creates
its own database and both roles. Tests run as the serving login wherever they
check access.

## Rules

- pnpm, not npm. uv, not pip.
- Tests sit beside their source: `thing_test.py`, `thing.test.ts(x)`.
- Every word a person reads is translated from day one: react-i18next on the
  frontend (`public/locales/en/<namespace>.json`), error codes rather than
  sentences from the backend.
- Hoard stores no documents but the emails members forward to it. Files stay in
  Initiative and are linked by id.
- Hoard has no till and no sales pipeline.
- Name no company or product in code, comments, commits or pull requests, except
  the stores a connector talks to.
- This repository is public: comments explain what code does, never how a
  protection could be defeated.
- Commits: an imperative first line of 50 characters or fewer. Pull requests
  target `dev`, the trunk and the only long-lived branch: each app releases
  from a tag on it (`<app>-v<version>`), so there is no `main`.
- Python: 3.12, 4-space indentation, full type hints, ruff and ty clean.
  TypeScript: Biome clean, strict.
