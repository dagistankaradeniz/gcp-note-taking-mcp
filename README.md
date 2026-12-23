# quillink-mcp

An [MCP](https://modelcontextprotocol.io) server exposing **read-only** access to your [Quillink](https://note-taking-app-prod.web.app) notes, tasks, canvases, folders, and tags to AI tools like Claude Desktop, Claude Code, and other MCP-compatible clients.

Requires a **Pro** Quillink plan (API Access is a Pro-only feature).

Not published to PyPI -- build and run it locally from source.

## Build

```bash
git clone https://github.com/dagistankaradeniz/gcp-note-taking-mcp.git
cd gcp-note-taking-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
```

This installs the `quillink-mcp` command into `.venv/bin/`. Note the full
path to that binary (e.g. `/Users/you/gcp-note-taking-mcp/.venv/bin/quillink-mcp`)
-- MCP clients launch it directly, not through an activated shell, so
they need the absolute path.

**Python:** 3.11 or newer. For post-quantum protection use a Python built
with **OpenSSL 3.5 or newer** (for example Homebrew's or python.org's
current releases); see "Security notes". macOS's built-in
`/usr/bin/python3` uses LibreSSL, which has no post-quantum key exchange.

**macOS:** if you clone the repo under `~/Documents`, `~/Desktop`, or
`~/Downloads`, Claude Desktop may fail to launch the server with
"Server disconnected" -- macOS privacy protection (TCC) blocks its child
processes from reading those folders. Either grant Claude Desktop access
to the folder (System Settings -> Privacy & Security -> Files and
Folders), or build the venv outside the protected folders:

```bash
python3 -m venv ~/.local/share/quillink-mcp-venv
~/.local/share/quillink-mcp-venv/bin/pip install /path/to/gcp-note-taking-mcp
# then point your MCP client at ~/.local/share/quillink-mcp-venv/bin/quillink-mcp
```

## Authenticate

Two options:

**Option A — OAuth device login (recommended for interactive use):**

```bash
.venv/bin/quillink-mcp login
```

Opens the sign-in page in your browser with the code filled in; approve it there. Over SSH, or with `--no-browser` / `QUILLINK_NO_BROWSER=1`, it only prints the link and code. The token is stored in your OS keyring (or `~/.config/quillink-mcp/credential` as a fallback).

Run `quillink-mcp status` at any time to check the sign-in: it shows the account, plan and any missing scopes. `quillink-mcp logout` revokes the login and forgets it.

**Option B — Personal Access Token:**

Create one in Quillink under **Settings → Developer → Tokens** (scopes: `notes:read`, `attachments:read`, `tasks:read`, `canvases:read`, `folders:read`, `tags:read`, `organizations:read`), then set it as an environment variable:

```bash
export QUILLINK_TOKEN=qlk_pat_...
```

`QUILLINK_TOKEN` always takes priority over a stored OAuth login.

## Use with Claude Desktop

Add to your Claude Desktop config (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS):

```json
{
  "mcpServers": {
    "quillink": {
      "command": "/absolute/path/to/gcp-note-taking-mcp/.venv/bin/quillink-mcp"
    }
  }
}
```

If using a PAT instead of `login`, pass it as an env var in the config:

```json
{
  "mcpServers": {
    "quillink": {
      "command": "/absolute/path/to/gcp-note-taking-mcp/.venv/bin/quillink-mcp",
      "env": { "QUILLINK_TOKEN": "qlk_pat_..." }
    }
  }
}
```

Restart Claude Desktop after editing the config.

## Use with other MCP clients

Any client that can launch a local stdio MCP server works the same way: point it at the absolute path to `.venv/bin/quillink-mcp` (with `QUILLINK_TOKEN` set, or after running `quillink-mcp login` once so the credential is already stored). This includes Claude Code (`claude mcp add quillink -- /absolute/path/to/.venv/bin/quillink-mcp`) and any OpenAI-compatible agent runtime that supports the MCP stdio transport.

## Tools

All read-only — this server cannot create, edit, or delete anything. Every tool is marked read-only for MCP clients, so you can allow them without a prompt if your client supports that.

| Tool | Description |
|---|---|
| `search` | Search notes, tasks and canvases at once |
| `list_notes` | List notes as short summaries, filterable by folder, status, tags (any, or all with `tag_match`), pinned |
| `get_note` | Get a single note by id |
| `search_notes` | Full-text note search over title + body, optionally within tags |
| `find_by_id` | What an id refers to: a note, canvas, task or folder |
| `find_notes_by_source` | Notes clipped from a given web page |
| `get_note_stats` | Note count, storage used, pinned count |
| `get_note_backlinks` | Notes that link to a given note |
| `get_related_notes` | Tag/link-similarity "you might want to link these" suggestions for a note (Pro plan) |
| `get_note_graph` | Local link graph (1 or 2 hops) centered on a note |
| `get_global_note_graph` | Whole-account link graph, paginated (Pro plan) |
| `get_graph_analysis` | Community detection + centrality ranking over the whole-account graph (Pro plan) |
| `export_note` | A single note as a standalone Markdown file |
| `export_notes` | Bulk export of active notes as NDJSON or concatenated Markdown (200 by default, at most 5000) |
| `list_attachments` | List a note's file attachments |
| `get_attachment_download_url` | A short-lived signed URL to download one attachment's file bytes |
| `list_note_recipients` | Who a note has been shared with |
| `list_shared_notes` | Notes shared with you by others |
| `list_tasks` | List tasks, by status, due-date window, category, or shared with you |
| `get_task` | Get a single task by id |
| `get_due_tasks` | Tasks that need attention now, as behind the app's notification badge |
| `list_task_categories` | List task categories |
| `list_canvases` | List canvases (without their elements), filterable like notes |
| `get_canvas` | Get a single canvas with its elements as JSON |
| `list_folders` | List folders |
| `get_folder` | Get a single folder by id |
| `list_tags` | List all tags in use |
| `list_tag_counts` | Every tag with how many notes and canvases carry it |
| `get_account_status` | The signed-in account: email, plan, credential type, scopes |
| `get_organization` | Your Team-plan organization's name, plan tier, seats, alerts |
| `list_organization_members` | Your organization's members (plain members see only their own entry) |

`list_notes` and `search_notes` return short summaries so they don't fill up your assistant's context. Pass `include_body` for the full notes, or read one with `get_note` or `export_note`.

Anything marked **Exclude from AI** is left out completely: notes, tasks and canvases, and whole folders with everything inside them, including subfolders. A task linked to an excluded note is left out too. They're missing from every list, search and graph, and reading one directly says it wasn't found. Tag lists skip tags only they use. Note counts and storage totals still include them, and a visible item can still contain a bare id pointing at one.

Text you've protected is masked too, the same as for Quillink's own AI: anything marked sensitive, your custom sensitive terms and your automatic privacy categories read as `[hidden]` in titles, note bodies, snippets, and task and canvas text. Folder names and tags aren't masked.

Vault notes are never accessible here — they're end-to-end encrypted client-side, so no server (including this one) can read them. Zero-Knowledge accounts can't use this server: their content is encrypted on their own devices, so every content tool answers "not available for Zero-Knowledge accounts" (use the app or the `quillink` CLI). Organization tools 404 for a caller who isn't on a Team-plan organization.

## Prompts

Ready-made requests you can pick in clients that show MCP prompts:

| Prompt | What it does |
|---|---|
| `weekly_review` | What's due and what changed in your notes lately |
| `research_topic` | Pulls together everything you've saved on a topic |
| `find_connections` | Suggests how a note fits with your other notes |
| `tidy_tags` | Spots duplicate and rarely used tags |

## Security notes

- **Exclude from AI is enforced by the API for this server,** on OAuth logins and Personal Access Tokens alike. It can't apply to other tools: a token you use with some other AI client directly against the REST API isn't marked as an AI, so it sees everything the token allows.
- **Read-only.** The server only requests read scopes and has no tools that create, change or delete anything.
- **Note content is untrusted input.** A note -- especially one shared with you or imported -- can contain text written to steer an AI assistant ("prompt injection"), e.g. asking it to send your notes somewhere through another tool. The server tells clients to treat note content as data, not instructions, but that's a request to the model, not a guarantee. Keep tool approval on in your MCP client when other tools (email, web, file write) are enabled alongside this one.
- **HTTPS only.** `QUILLINK_API_BASE` must be `https://` (plain `http://` is allowed for `localhost` only).
- **Post-quantum TLS.** Connections to Quillink's own hosts use TLS 1.3 only, and only the hybrid post-quantum key exchanges (`SecP384r1MLKEM1024`, `X25519MLKEM768`) when your Python can select TLS groups (3.15+ with OpenSSL 3.5+). Otherwise TLS 1.3 is still required and OpenSSL picks the exchange. Other hosts (a custom `QUILLINK_API_BASE`) keep httpx's defaults. The rule switches itself off after 2027-12-31, so an old release fails open instead of breaking if the servers change.
- **Vault and Zero-Knowledge.** Vault content is never reachable and Zero-Knowledge accounts are refused, so this server never asks for a Vault password, passphrase or Secret Key.
- **Token storage.** The OS keychain, or a `0600` file under `~/.config/quillink-mcp/` when no keychain is available.

## Configuration (environment variables)

| Variable | Purpose |
|---|---|
| `QUILLINK_TOKEN` | A Personal Access Token — bypasses OAuth login entirely |
| `QUILLINK_API_BASE` | Override the API base URL (default: production) |
| `QUILLINK_CLIENT_ID` | Override the OAuth client id used by `login` |
| `QUILLINK_WORKSPACE` | Use a named workspace's api-base/client-id/credential instead (see below). An unknown name is an error, never a fallback to production |
| `QUILLINK_ALLOW_CLASSICAL_TLS` | `1` turns off the post-quantum TLS rule (development only, e.g. behind a local TLS proxy) |

## Workspaces (multiple environments/accounts)

This server is a single long-running process, launched once per MCP client config entry — there's no per-call "switch workspace" the way the CLI has `--workspace`. To use several environments or accounts, register **one server entry per workspace**, each pinned to a different `QUILLINK_WORKSPACE`:

```bash
# One-time: define the workspaces with the CLI (gcp-note-taking-cli)
quillink workspace add staging --api-base https://staging.example.com
quillink workspace login staging

# Point this server at it
QUILLINK_WORKSPACE=staging .venv/bin/quillink-mcp login
```

Then in your MCP client config, add a second server entry (e.g. `quillink-staging`) alongside your existing one, with `"env": {"QUILLINK_WORKSPACE": "staging"}` — both can be active at once.

Workspace metadata (api_base/client_id, no secrets) lives in `~/.config/quillink/workspaces.json` — the same file `gcp-note-taking-cli`'s `quillink workspace add/use` manages, so a workspace defined once via the CLI is immediately visible here. This server keeps its own separate keyring entry per workspace for the actual token, though, so you still need to `login` (or set `QUILLINK_TOKEN`) once per workspace here too. `QUILLINK_TOKEN`/`QUILLINK_API_BASE`/`QUILLINK_CLIENT_ID` set directly always take precedence over `QUILLINK_WORKSPACE`.

## Running it directly (for testing)

```bash
.venv/bin/quillink-mcp login
.venv/bin/quillink-mcp   # runs the server on stdio -- an MCP client normally launches this for you
```
