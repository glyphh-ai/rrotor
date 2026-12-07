---
name: publish
description: Publish what Claude made (a Claude Code artifact, a React page, a Markdown document or a Claude Doc, a Mermaid or SVG diagram, a deck or a design exported to PDF or an image, a dashboard) to the person's own rrotor as an app, served from there and, where that rrotor reviews changes, approved by its admin first. Use when the person says "publish this to my rrotor", "put this on our rrotor", "serve this dashboard from rrotor", or runs /rrotor:publish. Not for publishing to claude.ai (Claude Code does that itself) and not for programs without a page (the rrotor-programs skill).
---

# Publish an app to your rrotor

What Claude made in this session becomes an **app** on the person's own rrotor: a program of `"kind": "app"` that
rrotor serves at `<the rrotor's address>/apps/<name>/`. The file goes from this session to that rrotor and nowhere
else. "Artifact" is Claude's word for the file in the session; on the rrotor it is an app.

The rrotor's address is never assumed: it is `RROTOR_URL`, else the file the rrotor skill's installer wrote
(`~/.glyphh/rrotor/url`). `/rrotor` says which is in use, or how to set one.

Do it in this order.

## 1. Find the file

| Made as | The file |
|---|---|
| A Claude Code artifact (this session) | The file Claude wrote when it made it: one self-contained `.html` or `.md` in a temporary directory outside the project. Read it back |
| A React page Claude wrote | The one `.jsx` or `.tsx` (section 4) |
| A path the person names | That file |
| A Claude Doc (claude.ai) | Export it to Markdown with the Claude Docs connector's `export` and write the Markdown to a file (`<name>.md`) |
| A Claude Slides deck, or a Claude Design | Neither exports from here: ask the person to export it from claude.ai as PDF (a deck) or as PDF or PNG (a design) and give the path |
| A Claude Dashboard (claude.ai) | It has no export. Each chart on it shows its SQL: ask the person for the charts' queries and the data source (which warehouse, and the CLI they reach it with), and rebuild it as a dashboard app (section 5) |

One file. If there is more than one candidate, ask which, in one line. A page must be self-contained (styles and
scripts inline, libraries from the five CDN hosts cdnjs, jsDelivr, the Tailwind and jQuery CDNs and unpkg, fonts
from Google Fonts): rrotor serves it under those rules, so a page that works as a Claude Code artifact works as an
app.

## 2. The type

By the file's extension, unless the person says otherwise:

| Entry | Served as | Type |
|---|---|---|
| `.html`, `.htm` | as it is | `page` |
| `.jsx`, `.tsx` | rrotor's React shell (section 4) | `page` |
| `.md` | rrotor's document shell: the Markdown rendered | `doc` |
| `.pdf` | the browser's own viewer | `doc` |
| `.mmd`, `.mermaid` | rrotor's diagram shell: Mermaid rendered | `diagram` |
| `.svg` | as it is | `diagram` |
| `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif` | rrotor's image shell: the image centred, with the title | `design` |

`dashboard` (a page whose numbers come from the app's own functions) and `deck` (a presentation, usually a PDF) are
never inferred: say them in `type`. Any other file is refused by rrotor (`E_INPUTS`: "entry is a page (.html,
.jsx, .tsx), a document (.md, .pdf), a diagram (.mmd, .svg) or an image"): convert it first (a `.pptx` to PDF, a
`.docx` to Markdown), or say it cannot go.

## 3. Agree the name, the title, the description and the roles

- **name**: snake_case from the title (`deploy_failures`), `^[a-z][a-z0-9_]{0,62}$` (it is the app's program name:
  a hyphen is refused, `E_INPUTS`); confirm it with the person since it is the address (`/apps/<name>/`) and a new
  version of the same name replaces the old one.
- **title** (up to 120 characters) and a one-line **description**: what it shows, in the person's words.
- **roles**: leave them out (`[]`) unless the person names some. A local rrotor serves its apps to the browser on
  its own machine and ignores roles.

## 4. A React page

A `.jsx` or `.tsx` entry is what claude.ai's React artifacts are, and rrotor builds nothing: it serves the file in
its React shell, an HTML page with an import map for `react`, `react-dom` (and `react-dom/client`), `recharts`,
`lucide-react`, `d3`, `three`, `framer-motion`, `date-fns`, `lodash`, `papaparse`, `mathjs` and `@radix-ui/*` (the
React family from esm.sh so the page holds one React, the rest from jsDelivr), the Tailwind CDN, and Babel in the
browser (the automatic JSX runtime, and TypeScript for `.tsx`). So:

- One file, with ES imports of those packages only (`import React from 'react'` is not needed for JSX, hooks are
  imported from `react`); Tailwind classes are fine; `export default` the component, which the shell mounts into
  `#root`.
- A package outside that list fails in the browser as it would on claude.ai: inline what it did, or drop it.
- No build step, no `package.json`, no CSS file: styles as Tailwind classes or a `<style>` element.

## 5. A dashboard, or any page with live data

A Claude Code artifact or a Claude Dashboard pulls live data through claude.ai connectors or claude.ai's own
warehouse links. On rrotor there is no claude.ai in the path: the page may `fetch` only its own origin. So each
chart or table becomes a function of the app, called **as the viewer**:

- **One function per chart** in `program.py` (the rrotor-programs skill: `def failures(ctx, inputs) -> Result`).
  **First choice: the rrotor's graph**, when a pipeline already keeps the data there (`graph_schema` says what it
  holds; the `rrotor-graph` skill): publish with `graph: "read"` and read it with `ctx.graph.nodes(type, where=…)`,
  `ctx.graph.search(query)` and `ctx.graph.neighbours(type, key)`. Everyone who may open the app sees the same
  data, with no sign-in of their own and no call to the source. Otherwise the data comes through `ctx.cli` with a CLI on the rrotor (`bq`, `snowsql`, `databricks`, `psql`,
  `clickhouse-client`, `gh`, any CLI the manifest's `clis` names), which each person signs in to once with
  `cli_login`, so two people opening the same dashboard see what their own accounts allow; or through `ctx.http` to
  the hosts the manifest declares. Name each function in the manifest's `functions` and in `app.functions`.
- **A slow source: cache it.** Keep the last answer in `ctx.db` (the app's SQLite) and add a `schedules` entry that
  refreshes it (a schedule runs as the program with its own secrets, not as a person). Answer the rows with when
  they were refreshed (`{"rows": [...], "refreshed_at": "..."}`).
- **In the page**, replace each connector call with `fetch("/apps/<name>/call/<function>", {method: "POST",
  headers: {"content-type": "application/json"}, body: JSON.stringify(inputs)})`; the answer is the function's
  Result (`{status: "done", data: ...}`). Show each chart's refreshed time from its answer. A `needs_input` or
  `needs_approval` Result carries a `run_id` the page may answer at `POST /apps/<name>/runs/<run_id>/continue`.
- **Or leave the section out**, with a short note in the page where it was ("Live data is not on this copy"), when
  the person prefers a static page or the data has no source the rrotor can reach.

The type is `dashboard`. Say which you did, in one line each.

## 6. Publish

Call the rrotor's `app_publish` tool (the rrotor skill connects the person's rrotor to Claude Code). The person can
do the same from the mod without Claude: `/rrotor publish <file> [--name n] [--title t] [--description d]
[--type t] [--roles a,b]` sends one file to their rrotor, and `apps_list` lists the apps it holds.

**No `app_publish` among `mcp__rrotor__*`** while `programs_list` is there: the rrotor is older than this plugin
(before 0.2.0 it had no apps; before 0.3.0 only HTML and Markdown; before 0.4.0 no graph; before 0.11.0 no Ada
models, no reviews and no app pages inside Claude). Never write the page to a file and hand it to the
person instead: run the rrotor skill's `rrotor.sh update` (it keeps everything on the volume), tell them Claude Code
loads the tools again at `/mcp` or its next start, and publish from there; or publish now with `/rrotor publish
<file>`, which the mod sends to the updated rrotor without the tools.

```json
{
  "name": "deploy_failures",
  "title": "Deploy failures",
  "description": "Last week's deploy failures by service.",
  "type": "dashboard",
  "roles": [],
  "files": { "index.html": "<the page's text>" },
  "entry": "index.html",
  "functions": { "failures": { "description": "The failures by service", "inputs": { "type": "object" } } },
  "program": "<program.py's text>",
  "hosts": ["api.github.com"],
  "clis": ["gh"]
}
```

`files` is each file's text, or `{"base64": "..."}` for a PDF or an image, up to 64 files and 16 MiB; `entry`
defaults to `index.html` (the one file, when there is one); `type` is the table's word, else the entry's own;
`functions`, `program`, `hosts`, `clis`, `secrets`, `graph` (`"read"`: its functions read the graph with
`ctx.graph`), `ada` (`"read"`: they ask the rrotor's Ada models with `ctx.ada`), `limits`, and `databases`
(`["sqlite"]`, for a cache) and `schedules` (rrotor takes both though the tool's schema does not list them) only when
the page calls functions. The tool answers `{program, version, commit_sha, deployed_at, type, active, state, url}`. A refusal is
`{error: {code, message}}`: say the message (`E_INPUTS` and `E_MANIFEST` say what to fix).

**Which rrotor takes a publish.** A local rrotor's token publishes, and its `/apps/*` is served to the browser on
its own machine. A rrotor at a public address (`self` mode) refuses `app_publish` from a runtime key (`E_FORBIDDEN`,
as of rrotor 1.7.2): say so plainly, with rrotor's message, and do not work around it.

**Review.** The rrotor's admin (the local token, or a runtime key its owner named as admin) reviews, and the
admin's own changes never wait: a publish with the local token is served at once (`active: true`). Where the
rrotor's owner has changes wait (`RROTOR_REVIEW`, the rrotor skill) and the publisher is not its admin, the answer
is `state: pending` with its `review` request, and nothing is served until the admin approves it (`reviews` shows
what waits, `program_approve` and `program_reject` decide).

## 7. Tell the person

- Whether it is **served now** (`active: true`) or **waits for the rrotor's admin** (`state: pending`). `/rrotor
  publish` says the same: "Published <title> (<type>) as <program> v<version> to your rrotor at <address>.", then
  "It is served now." or "It waits for this rrotor's admin to approve it.", then "Open: <url>".
- The **Open** link: the `url` the tool answered.
- Where it is listed: `apps_list`. The rrotor also lists its page in Claude as the tool `<name>__open` (an applet).

## Example: a static page

The person: "publish the release notes page to my rrotor". Claude finds `/tmp/claude-artifacts/release-notes.html`,
agrees `release_notes`, "Release notes, 1.7", "What changed in 1.7"; the page has no connector calls; calls
`app_publish` with `files: {"index.html": ...}`, `type: "page"` and nothing else; answers: "Published
release_notes v1 (page) to your rrotor. It is served now. Open: <the url the tool answered>".

## Example: a deck

The person: "put the Q3 review deck on my rrotor". It is a Claude Slides deck: Claude asks them to export it as
PDF from claude.ai and name the path; reads it as bytes; calls `app_publish` with `files: {"index.pdf":
{"base64": "..."}}`, `type: "deck"`. Then: "Published q3_review v1 (deck). It is served now."

## Example: a Claude Dashboard rebuilt

The person: "put my deploy_failures dashboard on our rrotor". It is a Claude Dashboard on claude.ai with
one chart whose SQL reads BigQuery. Claude asks for the query and that they use `bq`; writes `program.py`:

```python
import json

from rrotor import Ctx, Result

QUERY = "SELECT workflow, COUNT(*) AS failures FROM ops.deploys WHERE failed AND day >= CURRENT_DATE() - 7 GROUP BY 1"


def failures(ctx: Ctx, inputs: dict) -> Result:
    # Runs as the person viewing the page, with their own bq sign-in (cli_login).
    out = ctx.cli("bq", ["query", "--format=json", "--use_legacy_sql=false", QUERY])
    if out.exit_code != 0:
        return Result.failed("query", out.stderr.strip())
    return Result.done({"rows": json.loads(out.stdout), "refreshed_at": str(ctx.now())})
```

replaces the chart's data with `fetch("/apps/deploy_failures/call/failures", {method: "POST", headers:
{"content-type": "application/json"}, body: "{}"})` and shows `refreshed_at` under the chart, and calls
`app_publish` with `type: "dashboard"`, `functions`, `program` and `clis: ["bq"]`. The publish brings in a CLI, so
where the rrotor reviews dependencies and the publisher is not its admin it answers `state: pending`. Then:
"Published deploy_failures v1 (dashboard). It waits for this rrotor's admin to approve it. `bq` is signed in once
with cli_login."
