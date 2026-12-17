# LEGO catalog MCP server implementation plan

## Approach

Build a read-only Python MCP server with FastMCP, Streamable HTTP, and an
in-memory SQLite catalog populated from the three existing CSVs. Use uv with
https://packagefeedproxy.microsoft.io/pypi/simple as its default index, without
public PyPI fallback. Deploy on Linux behind an external reverse proxy, using
the framework's Python HTTP runtime and no separate Nginx/Apache server.

## Scope and contracts

- Put all application Python code under `src/lego_mcp`; tests under `tests`.
- Expose exactly three tools: `search_sets`, `search_themes`, and
  `search_minifigures`. All authenticated callers see all records.
- `search_sets`: exact set number, partial name, exact year or inclusive year
  range, theme ID or exact theme name, exact part count or inclusive part-count
  range. Combine independent filters with AND.
- Theme filtering includes the selected themes and every descendant. Duplicate
  names search the union of all matching branches, without duplicate sets.
  Return directly matched themes and their ancestor paths in `matched_themes`.
- `search_themes`: exact ID, partial name, and direct parent ID filters.
- `search_minifigures`: partial name. The CSVs provide no minifigure-to-set or
  minifigure-to-theme relationships; do not invent them.
- Name matching is case-insensitive and literal, not SQL wildcard matching.
- Return all CSV columns, resolved theme details for sets, and theme paths.
- Use typed result envelopes with `items`, `total`, `limit`, `offset`, and
  `next_offset`. Stable primary-ID ordering; default limit 50, maximum 200.
- Reject blank search names, conflicting exact/range filters, reversed ranges,
  invalid numeric values, and invalid pagination explicitly.
- Unknown themes produce empty results. Image URLs are returned, never fetched.

## Catalog lifecycle

- Load `sets.csv`, `themes.csv`, and `minifigs.csv` once at startup using
  `csv` and `sqlite3`; refresh on restart, not by live reload.
- Preserve string IDs with leading zeros, quoted text, nullable parent IDs,
  and every source column.
- Reject missing files/columns, malformed records, duplicate primary IDs,
  orphan references, and theme cycles with explicit startup errors.
- Use parameterized queries, indexed IDs, recursive SQL for descendants,
  and a clear connection lifecycle/concurrency strategy.
- Current snapshot: 28,948 sets, 499 themes, 17,421 minifigures; years
  1949 through 2027, including 1,449 sets for 2025. Do not reject future years.

## Authentication

- Require nonempty `LEGO_MCP_API_KEY`. Accept it as `Authorization: Bearer`.
- Optionally accept externally issued OAuth JWTs on the same endpoint.
- Read OAuth configuration from `LEGO_MCP_OAUTH_ISSUER`,
  `LEGO_MCP_OAUTH_AUDIENCE`, `LEGO_MCP_OAUTH_JWKS_URL`,
  `LEGO_MCP_OAUTH_AUTHORIZATION_SERVER_URL`, and `LEGO_MCP_PUBLIC_BASE_URL`.
  Require the complete configuration if any OAuth setting is supplied.
- Optionally read whitespace-separated `LEGO_MCP_OAUTH_SCOPES`; require every listed scope in validated OAuth JWTs and publish them as protected-resource `scopes_supported`. API-key verification remains independent of OAuth scopes.
- Use FastMCP `JWTVerifier`, `MultiAuth`, and `RemoteAuthProvider` for JWT
  validation, combined authentication, and OAuth resource discovery.
- Validate signature, allowed algorithm, required expiry, issuer, and audience.
  Use JWKS for public-key retrieval and rotation.
- Prefer packaged static-key validation if production-suitable; otherwise use
  only a minimal `TokenVerifier` adapter with `secrets.compare_digest`.
- Invalid/missing credentials return 401; no anonymous mode or data trimming.
  Never expose secrets in errors or logs.
- Clients obtain JWTs externally. No token issuance, hosted login, interactive
  OAuth proxy, opaque-token support, or client secret is needed.

## Components and deliverables

- `pyproject.toml`, `uv.lock`, `.python-version`: installable src-layout
  package and CLI; compatible Python runtime pinned consistently; FastMCP
  3.1+, pydantic-settings, pytest, Ruff, and a type checker.
- `src/lego_mcp/settings.py`: validated environment settings.
- `src/lego_mcp/models.py`: typed query constraints and results.
- `src/lego_mcp/catalog.py`: CSV validation and SQLite catalog queries.
- `src/lego_mcp/auth.py`: authentication composition.
- `src/lego_mcp/server.py`: three tools, lifecycle, and Streamable HTTP at
  `/mcp`, listening on `0.0.0.0:8000`.
- `Dockerfile`, `.dockerignore`: reproducible uv/lockfile build, runtime-only
  dependencies, non-root Linux process, and bundled CSVs under `/app/data`.
  Declare `VOLUME ["/app/data"]`. Support read-only external directory mounts;
  all three CSVs must be readable by the runtime user.
- External mounts hide bundled data. Incomplete mounts must fail startup rather
  than fall back. Replace CSVs consistently and restart to refresh without an
  image rebuild; the volume is not a live-reload mechanism.
- `README.md`, `.env.example`, `.gitignore`: setup, settings, examples, Linux
  bind-mount commands, client configuration, secret exclusions, and proxy
  requirements. Do not include Windows mount examples.
- `tests/`: focused catalog, tool, configuration, and HTTP/authentication tests.

## Verification

1. Resolve and lock dependencies through the required index; verify frozen uv
   sync, Ruff, type checking, and pytest.
2. Verify year 2025 returns exactly 1,449 sets in this snapshot. Compare Technic
   descendant results against an independently computed CSV result.
3. Cover duplicate theme names, overlapping branches, nested descendants,
   matched-theme metadata, literal case-insensitive matching, combined filters,
   ranges, empty results, errors, and pagination boundaries.
4. Verify malformed catalogs and incomplete settings fail explicitly without
   logging secrets.
5. Use a real MCP client over loopback HTTP to initialize, discover tools,
   and call all three. Test API key and OAuth JWT success on one server;
   missing/wrong keys; expired, wrongly signed, wrong-issuer and wrong-audience
   tokens; API-key-only mode; and OAuth discovery. Use local keys/JWKS fixtures.
6. When Docker is available, build/run as non-root with bundled data and a
   read-only external CSV mount. Verify mounted queries, refresh after restart
   without rebuilding, and failures for incomplete mounts. Docker was not
   available during planning: report image execution as unverified if it
   remains unavailable.

## Implementation sequence

1. Establish Python/uv project configuration and locked dependencies.
2. Implement the catalog and typed query contracts; depends on 1.
3. Implement settings and combined authentication; depends on 1.
4. Wire tools and HTTP lifecycle; depends on 2 and 3.
5. Add container packaging and documentation; depends on 4.
6. Add focused tests and run acceptance verification; depends on 4 and 5.

## Operational boundaries

- No cloud provisioning, write tools, ingestion endpoints, external database,
  ORM, pandas, or upstream LEGO API requests.
- Use a single application process; revisit scale only if requirements change.
- Terminate TLS at the external proxy; preserve Authorization/MCP headers,
  route MCP and discovery paths, and permit streaming without buffering.
- Set the public URL explicitly rather than trusting arbitrary forwarded headers.
- Supply secrets only at runtime. API-key rotation requires restart.

## References

- https://gofastmcp.com/docs/v3/servers/auth/multi-auth
- https://gofastmcp.com/docs/v3/servers/auth/token-verification
- https://gofastmcp.com/docs/v3/servers/auth/remote-oauth
- https://gofastmcp.com/docs/v3/deployment/http
- https://docs.astral.sh/uv/concepts/indexes/
