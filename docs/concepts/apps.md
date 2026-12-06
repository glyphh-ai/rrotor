# Apps

[Docs](../README.md) › Concepts

An app is what Claude made (a Claude Code artifact: one `.html` or `.md` file and any files beside it; or a React
page, a Markdown document, a diagram, a PDF, an image) published to this rrotor for the org's people, reviewed in
the Glyphh catalogue and served to a browser signed in to Glyphh for this rrotor (`rrotord/apps.py`,
`rrotord/browser.py`, `rrotord/catalogue.py`; the spec is the server's `docs/specs/apps.md`, pointed at by
[`specs/apps.md`](../specs/apps.md)). It is a program of `"kind": "app"` ([the manifest](../reference/manifest.md)): the
same deploy, versions, sandbox, vault, hosts, CLIs and audit; its page's calls run its functions as the viewer.

- **The entry and its type.** `app.entry` is the file opened at `/apps/<name>/`; its extension, lower-cased, says
  how it is served and what type the app is unless the manifest says one (`rrotord/manifest.py`, `ENTRIES`):

  | Entry | Served as | Default `type` |
  |---|---|---|
  | `.html`, `.htm` | as it is | `page` |
  | `.jsx`, `.tsx` | rrotor's React shell (below) | `page` |
  | `.md` | rrotor's document shell: `marked` from cdnjs renders it; the source as text when the library does not load | `doc` |
  | `.pdf` | as it is (`application/pdf`, `Content-Disposition: inline`: the browser's own viewer) | `doc` |
  | `.mmd`, `.mermaid` | rrotor's diagram shell: `mermaid` from jsDelivr renders it; the source as text when the library does not load | `diagram` |
  | `.svg` | as it is (`image/svg+xml`, inline) | `diagram` |
  | `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif` | rrotor's image shell: the image centred on a page, at its size, with the title | `design` |

  Any other entry is refused (`E_INPUTS` at publish, `E_MANIFEST` from a repo: "entry is a page (.html, .jsx,
  .tsx), a document (.md, .pdf), a diagram (.mmd, .svg) or an image"). `app.type` is one of `page`, `dashboard`,
  `doc`, `diagram`, `deck`, `design`; `dashboard` and `deck` are never inferred, the publisher says them. A
  dashboard is a page whose numbers come from the app's own functions, one per chart, called as the viewer.
- **The React shell** (a `.jsx` or `.tsx` entry: what claude.ai's React artifacts are, one file with ES imports and
  a default export that is the component): an HTML page with an import map for `react`, `react-dom`,
  `react-dom/client`, `react/jsx-runtime`, `recharts`, `lucide-react`, `framer-motion`, `d3`, `three`, `date-fns`,
  `lodash`, `papaparse`, `mathjs` and the common `@radix-ui/*` packages, each at a pinned major (one table,
  `REACT_PACKAGES`), the Tailwind CDN, and `@babel/standalone` from cdnjs transforming the file in the browser:
  the source is inline in one `<script type="text/babel" data-type="module">` with a trailer that mounts the
  default export into `#root` with `createRoot` (the `export default` rewritten to a binding, since a module inline
  in a page exports to nobody; Babel standalone transforms each script on its own, so a second script could not
  import the entry). Two presets are registered before Babel runs: React's with the automatic runtime and, for
  `.tsx`, TypeScript's for any filename. The packages that import React come from esm.sh with `react` and
  `react-dom` external, so the page has one React (jsDelivr's `+esm` bundles pin their own exact React each, which
  gives two and breaks hooks); the libraries that do not import React come from jsDelivr. rrotor builds nothing; a
  package the import map does not name fails in the browser as it would on claude.ai.
- **Publishing** (`POST /v1/apps`, MCP `app_publish`): `{name, title, description?, type?, roles?, files, entry?,
  functions?, program?, hosts?, secrets?, clis?, limits?}`; `files` the app's files by relative path (text, or
  `{base64: …}` for a PDF or an image; 64 files and 16 MiB in all at most; never `glyphh.json`, `program.py`,
  `requirements.lock` or `files/`, which are rrotor's own), `entry` default `index.html`, or the one file when one
  is sent, `type` as above, `functions` as a manifest's (`{name: {description, inputs}}`) with `program` the text of
  `program.py` when any are named. rrotor writes the manifest beside the files, commits them in a scratch repo (the
  commit is the version's SHA; the same files again are the same commit, held already) and deploys the version as
  any (`Deployer.from_files`): activated, unless an **approved** version of the app is active, which keeps serving
  until the catalogue approves the new one (the `approved` message activates the version it names). The answer is
  `{program, version, commit_sha, deployed_at, type, active, state, url}`, `url` where a browser opens it
  (`https://<host>/apps/<name>/`; a local rrotor's `http://127.0.0.1:7777/apps/<name>/`). `deployed` goes up the
  link with the manifest and `by`, the Glyphh subject who published (null for the local token). On a hosted or
  self-hosted rrotor publishing is a person's act: a runtime key is refused 403 `E_FORBIDDEN`; a local rrotor's
  token publishes. A follower sends it to its head.
- **The catalogue's word** (`/data/apps.json`): the server tells this rrotor each app's reviewed version, its
  state (`draft`, `approved`, `rejected`, `retired`) and roles, and the reviewer groups, down the link (`app`
  messages, and the welcome's `apps` and `reviewers`, [the link](../reference/link-protocol.md)), kept across restarts (what a
  0.2.0 left in `/data/artifacts.json` is read once and written as `apps.json`). An app is served only while its
  active version is the approved one; a newer version here is a `draft`, an older one `retired`, one the catalogue
  has not spoken of `unknown`. With the link off (air-gapped), or with no [licence](licence.md), there is no
  catalogue: the deploy is the approval and the manifest's `roles` decide. `GET /v1/apps` (MCP `apps_list`) lists each app: `{name, title, description,
  type, version, active, roles, functions, state, url}`.
- **Serving** (`GET /apps/{name}/`, `GET /apps/{name}/{path}`): the active version's `src/` (`/` the entry, inside
  its shell when it has one; a `.md` fetched by its path is shelled too, so a document may link to another; any
  other file by its path as it is, a `.jsx` or `.tsx` as text), with `Content-Type` by extension (`.html`, `.htm`,
  `.css`, `.js`, `.mjs`, `.json`, `.map`, `.svg`, `.txt`, `.md`, `.csv`, `.mmd`, `.mermaid`, `.jsx`, `.tsx`,
  `.wasm`, `.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.ico`, `.woff`, `.woff2`; anything else
  `application/octet-stream`), `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` and a
  Content-Security-Policy that lets the page load scripts and styles only from itself (inline too: an artifact is
  one file), the five CDN hosts Claude Code's artifacts use (cdnjs, jsDelivr, the Tailwind and jQuery CDNs, unpkg)
  and esm.sh (the React shell's packages), fonts from Google Fonts, images from itself, `data:` and `blob:`, and
  `fetch` only its own origin. A refusal is a page too, since a browser is reading, in the welcome page's look
  ([error pages](#error-pages)), its code in `X-Error`: 404
  `E_APP_MISSING` (no such app, a program that is not one, a file not there or rrotor's own), 409 `E_APP_UNREVIEWED`
  (nothing approved yet, or rejected), 403 `E_APP_FORBIDDEN` (the viewer's roles do not open it; the page has a
  sign-out form). A **reviewer** (the org's admin, or a member of a reviewer group) opens any app, any version
  (`?version=N`, to review a draft), whatever its roles.
- **The viewer's sign-in** (`rrotord/browser.py`, a hosted or self-hosted rrotor with the link on and a
  [licence](licence.md); without one `/auth/start` answers 403 `E_LICENSE_REQUIRED`): a page asked
  for with no session is sent (302) to `/auth/start?next=…`, which sends the browser to the Glyphh server's
  `/oauth/authorize` with PKCE (rrotor registered itself once as a public client at `POST /oauth/register`, its id
  in `/data/oauth-client.json`; the sign-in in flight in the `rrotor_signin` cookie, signed with a secret in
  `/data/browser-secret`, ten minutes) and `resource` this rrotor's own `/mcp`; `/auth/callback` exchanges the code
  at `/oauth/token` and keeps the tokens in a **session** (`/data/sessions/<id>.json`, private: the access and
  refresh tokens, the subject, when the access token expires), named by the `rrotor_session` cookie (HttpOnly,
  SameSite Lax, Secure, 30 days), then goes on to `next` (a path on this host only). The gate takes the session on
  `/apps/*`, `/auth/*` and `/v1/apps` only (never on `/v1/*` or `/mcp`, which take bearers as before), introspects
  its access token exactly as a bearer (`POST /v1/runtime/introspect`, a minute kept; the answer's `sub`, `role`
  and `groups` are the viewer, [the API](../reference/rest-api.md)), refreshes an access token about to expire with the refresh token,
  and drops a session that cannot be refreshed or that the Cloud no longer vouches for (the browser signs in again).
  An `Origin` other than this host's is refused `E_ORIGIN`; a page's calls are same-site by the cookie's `Lax`.
  `POST /auth/logout` ends the session. A **local** rrotor has no sign-in to make: its `/apps/*` is served to the
  browser on its own machine with no session, roles ignored (the person's own machine).
- **Roles:** a viewer's `role` (`admin` or `member`) and `groups` (the identity provider's, as the Cloud names them)
  are matched, lower-cased, against the app's `roles`; empty roles open to everyone in the org. The per-person HOME
  a CLI runs in ([CLIs](clis.md)) is the session's subject, as for a bearer sign-in.
- **Calls** (`POST /apps/{name}/call/{function}`, the JSON body the inputs): a run of the app's function as the
  viewer (caller `app`, origin `app`, the run's subject the viewer's), answered as `POST /v1/runs` answers; a
  `needs_input` or `needs_approval` is answered with `POST /apps/{name}/runs/{run_id}/continue` `{answer}`. A
  function `app.functions` does not name is 403 `E_APP_FUNCTION`; a run of another program 404 `E_RUN_MISSING`.
  Every call is a run: `run_status`, `run_log` and the audit log's `run.call` as any.

## Passes: a page rides no session

A page is code someone else wrote, shown to a signed-in person. So it never runs with their session:

- **The door.** `/apps/<name>/` (and the root, for the app there) answers a viewer the gate lets in with a 302 to
  `/apps/<name>/@<pass>/`: a pass signed by this rrotor (`/data/app_pass.key`) for that app, its version and that
  viewer, good for 12 hours. A link to the door always works; a stale or forged pass is sent back to it.
- **An origin of its own.** Under the pass, the page is served with CSP `sandbox` (scripts and forms, never
  `allow-same-origin`): the browser gives it an opaque origin, so it reads no cookie, sends none, and its requests
  carry no session. `localStorage` and cookies are not there: keep state in the program. Responses under a pass say
  `Access-Control-Allow-Origin: null`, `Referrer-Policy: no-referrer` and `Cross-Origin-Opener-Policy: same-origin`.
- **Its calls carry the pass**, not the person: `./call/…`, `./runs/…/continue` and `./events` resolve under it, and
  a small script rrotor adds to an HTML page rewrites an absolute `/apps/<name>/…` to the pass's address. Each call
  is the pass's viewer, at the pass's version, with that app's functions alone (401 `E_APP_PASS` for a bad one).
- **The API takes no cookie.** The session cookie is read on the doors and `/auth/` alone, never on `/v1` or `/mcp`:
  a page, or any other site, that sends it there is a caller with nothing.
- **A host of its own, for the microphone.** No browser lets a page with an opaque origin use the microphone. An
  app whose manifest says `"permissions": ["microphone"]` (a dependency: adding it waits for the admin) is, on a
  rrotor at one label under its public domain (`<slug>.glyphh.app`), sent by its door to
  `https://<slug>--<name, _ as ->.glyphh.app/apps/<name>/@<pass>/` instead. There the page is served unsandboxed,
  with the same CSP otherwise and `Permissions-Policy: microphone=(self)`, so its origin is that host: the session
  cookie is the rrotor host's alone (no `Domain`) and never sent there, and that host answers this app's paths under
  its pass and nothing else (421), its door sending the viewer back to the rrotor's host. Anywhere else (a local
  rrotor, one at a host of its own) the page stays sandboxed and has no microphone.

## The app at the root

The admin may set one app this rrotor serves at its root, its address alone (`PUT /v1/apps/default` `{name}`, MCP
`app_default`; `{name: null}` for none; kept on the node in `/data/default_app.json`): `nous.glyphh.app/` opens that
app's page as `/apps/<name>/` would. Its calls are `POST /call/{function}` and `POST /runs/{run_id}/continue`, its
stream `GET /events`, and its files are served at any path that is not one of rrotor's own (`/v1`, `/mcp`, `/auth`,
`/apps`, `/cluster`, `/.well-known`, `/healthz`, `/readyz`), so a page that asks for `./call/…`, `./events` and
`./app.js` works at either address. `GET /v1/apps` says which app is the `default`.

With none set, a browser at the root is shown the **welcome page**: rrotor's logo, this rrotor's MCP address
(`https://<host>/mcp`, the host `RROTOR_PUBLIC_HOST` names, else the one asked for; locally the loopback address)
with a button that copies it, and how to add it to any MCP client. It answers `GET` and `HEAD /` alone,
to anyone, with no sign-in, since it shows nothing but the host and that address; every other path is as before.
The page is one file with everything inlined, under a policy that lets in nothing from anywhere else. Setting an app
at the root is how an org puts its own page there instead; `RROTOR_WELCOME=off`
([configuration](../reference/configuration.md)) leaves the root as any path nothing is served at.

## Public apps

An app whose manifest says `"public": true` opens to anyone, signed in or not: the gate lets a visitor with no
session and no bearer in as `public`, on that app's paths alone, and only once the catalogue has approved its active
version (a draft is never shown to a visitor). A visitor may call only the functions `app.public_functions` names
(each one of `app.functions`; 403 `E_APP_FUNCTION` for any other), never answers a waiting run (403
`E_APP_FORBIDDEN`), and each address may make `RROTOR_PUBLIC_CALLS_PER_MINUTE` (30) calls of the public apps a
minute (429 `E_RATE` past it); an answer from the cache is not counted, nor are the page, its files, published
state and the stream, which are reads served from memory. At most `RROTOR_PUBLIC_CALLS_AT_ONCE` (6) visitors' calls run at once, every
visitor together, and two for one address: each is a run in its own process, and a call past either waits in line,
addresses taking turns. At most `RROTOR_PUBLIC_QUEUE` (200) wait, four for one address, each for
`RROTOR_PUBLIC_WAIT` (20) seconds; past those a call is refused (503 `E_BUSY`, `Retry-After: 5`), so a burst of
visitors waits a moment, never runs the machine out of memory. A
visitor's run has no subject: its functions run as the program, with nobody's CLIs,
and are on record as any run. Signed-in viewers see a public app as before, by its roles.

## Streams

A run tells the pages following its program what is happening with `ctx.emit(topic, **data)` (16 KiB of JSON at
most; secrets masked). A page follows `GET /apps/{name}/events` (`GET /events` at the root), server-sent events from
its own program and the programs `app.streams` names: the last 100 each kept (after `Last-Event-ID`, when the page
reconnects), then each new one as `id: <n>`, `event: <topic>`, `data: {id, at, program, run_id, topic, data}`; a
comment every 15 seconds of quiet. In a page: `new EventSource("events")`. Events live in memory, and with a shared
Redis every node's events reach every node, so a page on any node follows them all: what should last, a program
writes to the graph or its database. A page that falls 500 events behind is
dropped and reconnects.

## Reads that cost no run

Every call is a run, a sandboxed process of its own; a page many people open must not start one each time it reads.
Two ways ([the app server](../specs/app-server.md)):

- **Published state.** A run publishes a JSON document with `ctx.publish(key, data, seconds=None)` (1 MB at most);
  the page reads `GET ./state/<key>` (or `./state/<program>/<key>` for a program `app.streams` names) with no run at
  all, an `ETag` (304 to `If-None-Match`), and for a public app `Cache-Control: public, max-age=<seconds or 5>` so a
  CDN can hold it. Publishing emits `state` with its key on the program's stream, so a page that follows events reads
  again only when it changed. Kept under `/data/state/<program>/` until published again or the program is removed.
- **Cached functions.** A function whose manifest says `cache` ([manifest](../reference/manifest.md)) is run once
  for everyone within its `seconds`, and the rest are answered from the cache (Redis, bundled in the image).

## Error pages

A browser is never shown a refusal as JSON. Any GET or HEAD that accepts `text/html` and is refused or fails, on any
path (an app, the API, a file, a page that is not there), is answered with a page in the welcome page's look
(`rrotord/api/pages.py`, `welcome/error.html`, everything inlined): the status, its name and the code, a heading
that says what happened in words, the refusal's own message, and **Try again** and **Home** (a **Sign out** form
when someone signed in was refused an app). It keeps the refusal's status, its `Retry-After` (and refreshes itself
after it, a minute at most) and its code in `X-Error`; a 5xx is marked red, a 4xx amber. Every other caller (an MCP
client, the SDKs, curl, a page's own `fetch`) keeps the [JSON refusal](../reference/errors.md).

## Libraries and packages

A page loads scripts and styles from rrotor's CDNs (above) and from the https origins `app.libraries` names, which
are added to its Content-Security-Policy. An app's functions bring in packages with a `requirements.lock` (the
`requirements` text when publishing). Both, like a program's hosts and CLIs, are the app's **dependencies**: a
version that brings in anything new waits for the rrotor's admin ([reviews](reviews.md#dependencies)).
