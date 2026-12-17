"""Streamable HTTP MCP application."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastmcp import FastMCP
from pydantic import ValidationError

from lego_mcp.auth import create_authentication
from lego_mcp.catalog import Catalog, CatalogError
from lego_mcp.models import (
    Minifigure,
    MinifigureQuery,
    SearchResults,
    SetQuery,
    SetSearchResults,
    Theme,
    ThemeQuery,
)
from lego_mcp.settings import Settings

logger = logging.getLogger(__name__)


def create_server(settings: Settings) -> FastMCP:
    catalog: Catalog | None = None

    @asynccontextmanager
    async def lifespan(server: FastMCP) -> AsyncIterator[dict[str, object]]:
        nonlocal catalog
        catalog = Catalog(settings.data_dir)
        logger.info("Catalog loaded from %s", settings.data_dir)
        enabled_authentication_methods = ["API key"]
        if settings.oauth_issuer is not None:
            enabled_authentication_methods.append("OAuth JWT")
        logger.info("Enabled authentication methods: %s", ", ".join(enabled_authentication_methods))
        try:
            yield {}
        finally:
            catalog.close()
            catalog = None

    server = FastMCP(
        "LEGO catalog",
        instructions=(
            "Read-only LEGO CSV catalog. Each tool takes a query object; use {} to browse. "
            "Theme names can identify multiple branches; inspect matched_themes. "
            "No minifigure-to-set relationships are available."
        ),
        auth=create_authentication(settings),
        lifespan=lifespan,
        strict_input_validation=True,
    )

    # Async tools execute these small SQLite reads on their owning event-loop thread.
    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    async def search_sets(query: SetQuery) -> SetSearchResults:
        """Search sets by ID, partial name, year/parts ranges, or theme and descendants.

        Filters combine with AND. Use theme_id OR exact theme_name; duplicate theme names
        search all matching branches and identify them in matched_themes. Exact year and
        num_parts cannot be combined with their respective ranges. Ranges are inclusive.
        Results use stable set_num ordering, limit 1..200 (default 50), and offset pagination.
        """
        if catalog is None:
            raise RuntimeError("Catalog is not running")
        return catalog.search_sets(query)

    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    async def search_themes(query: ThemeQuery) -> SearchResults[Theme]:
        """Find themes by ID, case-insensitive partial name, or direct parent_id.

        Includes ancestor paths to distinguish duplicate names. Filters combine with AND.
        Results use ascending numeric ID order and limit/offset pagination.
        """
        if catalog is None:
            raise RuntimeError("Catalog is not running")
        return catalog.search_themes(query)

    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    async def search_minifigures(query: MinifigureQuery) -> SearchResults[Minifigure]:
        """Find minifigures by case-insensitive partial name, or browse using an empty query.

        Returns all CSV fields in stable fig_num order with limit/offset pagination.
        The catalog does not contain minifigure-to-set or minifigure-to-theme relationships.
        """
        if catalog is None:
            raise RuntimeError("Catalog is not running")
        return catalog.search_minifigures(query)

    return server


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        settings = Settings()
    except ValidationError as error:
        logger.error("Invalid configuration: %s", error)
        raise SystemExit(1) from None
    try:
        create_server(settings).run(
            transport="http",
            host=settings.host,
            port=settings.port,
            path="/mcp",
            stateless_http=True,
            show_banner=False,
        )
    except CatalogError as error:
        logger.error("%s", error)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
