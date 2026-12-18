# LEGO catalog MCP server

A read-only Python MCP server for the CSV files in [data](data). Data comes from Rebrickable downloads.

## Run locally

Requires Python 3.14 and [uv](https://docs.astral.sh/uv/). Commands below use a
Linux shell and run from the project root.

```sh
uv sync --frozen
export LEGO_MCP_API_KEY="$(openssl rand -hex 32)"
uv run --frozen lego-mcp
```

```powershell
uv sync --frozen
$env:LEGO_MCP_API_KEY=(new-guid).ToString().replace("-", "")
$env:LEGO_MCP_API_KEY="01a2840c443072a18b476f89303c6f4f"
uv run --frozen lego-mcp
```

The Streamable HTTP endpoint is `http://localhost:8000/mcp`. Requests require
`Authorization: Bearer <api-key>`. Keep the generated key available for your
client configuration without committing it to source control.

uv is configured to resolve packages through
`https://packagefeedproxy.microsoft.io/pypi/simple`, replacing default PyPI.
The lockfile is shared by development and container builds.

## MCP tools

Each tool takes a **`query` object**. Use `{"query": {}}` to browse.

| Tool | Optional filters |
| --- | --- |
| `search_sets` | `set_num`, `name`, `year`, `minimum_year`, `maximum_year`, `theme_id`, `theme_name`, `num_parts`, `minimum_num_parts`, `maximum_num_parts` |
| `search_themes` | `id`, `name`, `parent_id` (direct children only) |
| `search_minifigures` | `name` |

All tools also accept `limit` (default 50, maximum 200) and `offset` (default 0)
inside `query`. Independent filters combine with AND. Names match
case-insensitive literal substrings, except `theme_name`, which matches a
case-insensitive exact theme name. IDs match exactly and remain strings for
sets and minifigures, preserving leading zeros. Numeric filters must be JSON
integers, not strings or booleans. Ranges are inclusive.

Supply `theme_id` **or** `theme_name`, not both. A theme filter includes the theme
itself and all its descendants. When names repeat, the search combines every
matching branch without duplicate sets. Inspect `matched_themes` for the
directly matched theme IDs and full ancestor paths. Unknown themes return zero
matches. Exact year/part-count filters cannot be combined with their respective
ranges; reversed ranges and invalid inputs return tool errors.

Examples of tool arguments:

```json
{"query": {"year": 2025, "limit": 50}}
```

```json
{"query": {"theme_name": "Technic", "minimum_num_parts": 1000}}
```

```json
{"query": {"name": "Darth Vader"}}
```

The third example is for `search_minifigures`. Results contain `items`, `total`,
`limit`, `offset`, and `next_offset` (null when exhausted). Pass `next_offset`
as the next request's `offset`, keeping other filters unchanged.

Items contain all source CSV columns. Sets additionally include `theme_name`
and `theme_path`; themes include `path`. Paths are root-to-leaf lists of
`{"id": ..., "name": ...}` objects. Set results also contain `matched_themes`
(empty when no theme filter was supplied). Results sort by ascending source
primary ID: numeric theme IDs, textual set/minifigure IDs. Image URLs are
returned but never fetched.

The CSVs contain no minifigure-to-set or minifigure-to-theme relationships.
All authenticated callers can read all records.

## Environment configuration

See [.env.example](.env.example). The process reads environment variables; it
does **not** automatically load `.env` files.

| Variable | Default / purpose |
| --- | --- |
| `LEGO_MCP_API_KEY` | Required nonempty static key without whitespace |
| `LEGO_MCP_DATA_DIR` | `data`; container default `/app/data` |
| `LEGO_MCP_HOST` | `0.0.0.0` |
| `LEGO_MCP_PORT` | `8000` |
| `LEGO_MCP_OAUTH_ISSUER` | Optional expected JWT issuer, matched exactly |
| `LEGO_MCP_OAUTH_AUDIENCE` | Expected JWT audience |
| `LEGO_MCP_OAUTH_SCOPES` | Optional, space-separated list of required and advertised JWT scopes |
| `LEGO_MCP_OAUTH_JWKS_URL` | Public signing-key endpoint |
| `LEGO_MCP_OAUTH_AUTHORIZATION_SERVER_URL` | Authorization-server URL advertised for discovery |
| `LEGO_MCP_PUBLIC_BASE_URL` | Externally reachable base URL, e.g. `https://lego.example.com` |
| `LEGO_MCP_RESOURCE_BASE_URL` | Optional public base URL for the protected resource; defaults to `LEGO_MCP_PUBLIC_BASE_URL` |

OAuth is optional, but supplying any of its five core settings requires all five.
`LEGO_MCP_OAUTH_SCOPES` is optional and can only be used with the complete OAuth
configuration, as can `LEGO_MCP_RESOURCE_BASE_URL`.
API-key authentication remains enabled alongside OAuth. JWTs must use RS256,
have an expiration, and pass signature, expiry, issuer, and audience checks.
Startup logs list the enabled authentication methods without logging credentials.
JWT validation failures are logged to the console. If the verifier does not
provide a reason, the encoded JWT is logged instead; it is a bearer credential,
so keep console logs private and remove them after debugging.
Public keys are obtained and cached by FastMCP's JWKS verifier, supporting key
rotation. The issuer string is preserved exactly, including any trailing slash.
The authorization-server URL is separate because a provider's discovery URL
can differ from its token issuer.

When set, `LEGO_MCP_RESOURCE_BASE_URL` determines the resource URL in OAuth
metadata and the metadata URL in the authentication challenge. The server
appends `/mcp`, so configure the base URL without that suffix. The resource
URL and its discovery endpoint must be reachable through the reverse proxy.
This setting does not change JWT audience validation; configure
`LEGO_MCP_OAUTH_AUDIENCE` separately.

When `LEGO_MCP_OAUTH_SCOPES` is set, separate scope names with spaces, for
example `lego.read sets.read`. Every listed scope must be present in an OAuth
JWT's `scope` or `scp` claim. The same names are published in the protected
resource metadata's `scopes_supported` field. API-key authentication does not
require scopes and remains valid. When the setting is omitted, no scope
validation is performed and no scopes are advertised.

Clients acquire access tokens from an existing provider and send
`Authorization: Bearer <access-token>`. This server publishes OAuth protected
resource metadata at `/.well-known/oauth-protected-resource/mcp`; it does not
issue tokens, implement interactive login/proxy flows, or accept opaque OAuth
tokens. A provider client secret is not needed for public-JWKS validation.
Automatic login depends on your client's compatibility with the external
provider; use a pre-obtained bearer token when necessary.

Use HTTPS public and identity-provider URLs in production. No unauthenticated
MCP mode is provided. Missing/invalid credentials return HTTP 401.

## Linux container deployment

```sh
docker build -t lego-mcp .
docker run --rm --name lego-mcp \
  -p 127.0.0.1:8000:8000 \
  -e LEGO_MCP_API_KEY \
  lego-mcp
```

The image includes the three CSVs and declares `/app/data` as a volume.
It runs as UID/GID `10001:10001`, contains only runtime Python dependencies,
and launches the Python MCP runtime directly. No Nginx or Apache is included.
Supply secrets at runtime, never as build arguments or image files.

To supply an external catalog instead:

```sh
docker run --rm --name lego-mcp \
  -p 127.0.0.1:8000:8000 \
  -e LEGO_MCP_API_KEY \
  --mount type=bind,source=/srv/lego-data,target=/app/data,readonly \
  lego-mcp
```

The host directory must contain **all three** files, named exactly
`sets.csv`, `themes.csv`, and `minifigs.csv`. The directory needs traversal
permission and the files need read permission for the container's non-root
user. A mount hides the bundled snapshot; missing or invalid mounted files
cause startup failure rather than falling back to bundled data.

The catalog is loaded once into in-memory SQLite. To update external CSVs
without rebuilding:

1. Prepare a consistent replacement of all three CSVs in the mounted directory.
2. Restart the container: `docker restart lego-mcp`.

There is no live reload. Coordinate catalog updates with restarts so startup
cannot observe a partially replaced snapshot. API-key changes also require
restart; changed environment variables require recreating the container.

### GitHub Actions

The [test workflow](.github/workflows/test.yml) runs `pytest` on every push using
the Python version in `.python-version` and the frozen dependency lockfile.
Only after tests pass does it call the
[image publishing workflow](.github/workflows/publish-image.yml) to build the
same commit and push to `ghcr.io/<owner>/<repository>` (lowercase).

Images receive branch and `sha-<short-commit>` tags; the default branch also
updates `latest`. Publishing uses the automatic `GITHUB_TOKEN` with
`packages: write`, so no registry secret is required. The publishing workflow
cannot be triggered independently to bypass tests.

### Reverse proxy

- Terminate TLS at the external reverse proxy.
- Route `/mcp` and `/.well-known/oauth-protected-resource` discovery paths,
  including the `/mcp` suffix, to the Python service.
- Preserve `Authorization`, `MCP-Protocol-Version`, and other MCP headers.
- Permit POST/GET/DELETE, streaming responses, and appropriate idle timeouts;
  disable response buffering for MCP.
- Set `LEGO_MCP_PUBLIC_BASE_URL` to the actual public base URL when enabling
  OAuth. The service does not derive it from untrusted forwarded headers.
- Keep the Python port private; the examples bind it only to loopback.

## Client example

For a client supporting HTTP MCP configuration with headers:

```json
{
  "mcpServers": {
    "lego": {
      "url": "https://lego.example.com/mcp",
      "headers": {
        "Authorization": "Bearer <API-key-or-OAuth-access-token>"
      }
    }
  }
}
```

The exact configuration schema and secret-variable substitution depend on the
client. Do not commit credentials in client configuration files.

## Validation

```sh
uv sync --frozen
uv run --frozen ruff check src tests
uv run --frozen ruff format --check src tests
uv run --frozen mypy
uv run --frozen pytest -q
```

Tests cover catalog validation, literal and hierarchical queries, pagination,
snapshot refresh, environment validation, real HTTP MCP calls, combined
authentication, and discovery using local signing keys/JWKS fixtures.
The supplied snapshot contains 1,449 sets for 2025; update that regression
expectation intentionally when replacing the tracked snapshot.
