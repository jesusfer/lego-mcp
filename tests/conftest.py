import asyncio
import csv
import os
import socket
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from starlette.types import ASGIApp

from lego_mcp.catalog import Catalog


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in os.environ:
        if variable.startswith("LEGO_MCP_"):
            monkeypatch.delenv(variable)


@pytest.fixture
def data_directory(tmp_path: Path) -> Path:
    files: dict[str, list[list[str | int]]] = {
        "themes.csv": [
            ["id", "name", "parent_id"],
            [1, "Technic", ""],
            [2, "Space", 1],
            [3, "Space", 2],
            [4, "Space", ""],
            [5, "Lunar", 4],
            [6, "Straße", ""],
        ],
        "sets.csv": [
            ["set_num", "name", "year", "theme_id", "num_parts", "img_url"],
            ["001-1", "Space, Rover", 2025, 1, 100, "https://example.com/1.jpg"],
            ["002-1", "Moon 100%_Base", 2024, 2, 0, ""],
            ["003-1", "Space Shuttle", 2025, 3, 200, ""],
            ["004-1", "Space Station", 2026, 4, 300, ""],
            ["005-1", "Lunar Module", 2025, 5, 400, ""],
            ["006-1", "Straße", 2027, 6, 500, ""],
        ],
        "minifigs.csv": [
            ["fig_num", "name", "num_parts", "img_url"],
            ["fig-001", "Captain, Blue", 4, ""],
            ["fig-002", "CAPTAIN Red", 5, "https://example.com/fig.jpg"],
            ["fig-003", "Droid", 6, ""],
        ],
    }
    for filename, rows in files.items():
        with (tmp_path / filename).open("w", encoding="utf-8", newline="") as output:
            csv.writer(output).writerows(rows)
    return tmp_path


@pytest.fixture
def catalog(data_directory: Path) -> Iterator[Catalog]:
    instance = Catalog(data_directory)
    try:
        yield instance
    finally:
        instance.close()


@asynccontextmanager
async def running_http(application: ASGIApp) -> AsyncIterator[str]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.setblocking(False)
    base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(application, log_level="error", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("HTTP server exited before startup")
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient() as client:
            response = await client.get(base_url)
            assert response.status_code < 500
        yield base_url
    finally:
        server.should_exit = True
        try:
            await asyncio.wait_for(task, timeout=10)
        finally:
            listener.close()
