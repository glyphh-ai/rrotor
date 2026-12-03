# Applets: a program's page inside Claude

[Docs](../README.md) › Concepts

A rrotor connected to Claude as an MCP server shows its programs' pages right in the conversation, as MCP Apps
(`rrotord/applets.py`). Two things have one:

- **A function** that names a page in its manifest: `"functions": {"start": {"ui": "panel.html"}}`. Listed as the
  tool `<program>__<function>`, with the function's description and inputs; calling it runs the function and the host
  shows the page with the run's Result.
- **An [app](apps.md)**: its entry, listed as the tool `<app>__open`; calling it answers what the app is
  (`{app, title, type, version, functions, url}`) and shows its page.

`ui` is a file in the program's `src/`: a page (`.html`, `.jsx`, `.tsx`), a `.md` document, a diagram (`.mmd`,
`.svg`) or an image, served inside the same shells as an app (a PDF is not one). A deploy whose `ui` names no file is
refused `E_MANIFEST`.

## The page

An MCP App is one HTML document in a frame with no address of its own, so rrotor makes the page whole: its shell, the
files it names beside it inlined (scripts, stylesheets, images; 4 MiB in all), and the bridge. The page may load from
the CDNs an app's Content-Security-Policy allows, said to the host as `_meta.ui.csp`. Each page is a resource
(`ui://rrotor/program/<name>/<function>/<version>`, `ui://rrotor/app/<name>/<version>`): a new version is a new page.

The bridge gives the page `window.rrotor`:

| | |
|---|---|
| `rrotor.program`, `rrotor.function`, `rrotor.version` | what this page is |
| `await rrotor.call(function, inputs)` | a run of one of the program's functions, through the host: its Result |
| `await rrotor.continue(run_id, answer)` | answers a run waiting for input or an approval |
| `await rrotor.tell(text)` | tells Claude what the person did here |
| `rrotor.result`, the `rrotor:result` event | the Result the page is shown for |

A page written for `/apps/<name>/` runs unchanged: its `fetch("call/<function>")` and
`fetch("runs/<run_id>/continue")` are carried through the host the same way.

## What is listed

Only active versions: a program waiting for the admin, or revoked ([reviews](reviews.md)), shows nothing. An app's
page only for a caller who may open it (the catalogue's approval and the app's `roles`).
