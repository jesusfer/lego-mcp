"""Startup-loaded, read-only SQLite catalog."""

import csv
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, ValidationError

from lego_mcp.models import (
    LegoSet,
    Minifigure,
    MinifigureQuery,
    PageQuery,
    SearchResults,
    SetQuery,
    SetRow,
    SetSearchResults,
    Theme,
    ThemeQuery,
    ThemeReference,
    ThemeRow,
)


class CatalogError(ValueError):
    """The catalog cannot be loaded safely."""


def _read_rows[Row: BaseModel](
    path: Path, model: type[Row], integer_columns: set[str]
) -> Iterator[Row]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        expected_columns = list(model.model_fields)
        if reader.fieldnames != expected_columns:
            raise CatalogError(f"{path}: expected CSV columns {', '.join(expected_columns)}")
        for record in reader:
            if None in record or any(value is None for value in record.values()):
                raise CatalogError(f"{path}:{reader.line_num}: inconsistent column count")
            values: dict[str, object] = dict(record)
            try:
                for column in integer_columns:
                    raw_value = record[column]
                    values[column] = (
                        None if column == "parent_id" and raw_value == "" else int(raw_value)
                    )
                yield model.model_validate(values)
            except ValidationError as error:
                details = "; ".join(
                    f"{'.'.join(map(str, entry['loc']))}: {entry['msg']}"
                    for entry in error.errors(include_input=False)
                )
                raise CatalogError(f"{path}:{reader.line_num}: {details}") from error
            except ValueError as error:
                raise CatalogError(f"{path}:{reader.line_num}: invalid integer") from error


def _resolve_themes(rows: list[ThemeRow]) -> dict[int, Theme]:
    by_id = {row.id: row for row in rows}
    if len(by_id) != len(rows):
        raise CatalogError("themes.csv: duplicate theme ID")
    themes: dict[int, Theme] = {}
    for theme_row in rows:
        ancestors: list[ThemeReference] = []
        visited: set[int] = set()
        current_id: int | None = theme_row.id
        while current_id is not None:
            if current_id in visited:
                raise CatalogError(f"themes.csv: cycle at theme {current_id}")
            if current_id not in by_id:
                raise CatalogError(f"themes.csv: unknown parent theme {current_id}")
            visited.add(current_id)
            current_theme = by_id[current_id]
            ancestors.append(ThemeReference(id=current_theme.id, name=current_theme.name))
            current_id = current_theme.parent_id
        themes[theme_row.id] = Theme(**theme_row.model_dump(), path=list(reversed(ancestors)))
    return themes


class Catalog:
    def __init__(self, data_directory: Path) -> None:
        self._connection = sqlite3.connect(":memory:")
        self._connection.row_factory = sqlite3.Row
        self._connection.create_function("casefold", 1, str.casefold, deterministic=True)
        try:
            self._connection.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE themes (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    parent_id INTEGER REFERENCES themes(id) DEFERRABLE INITIALLY DEFERRED
                );
                CREATE INDEX themes_parent ON themes(parent_id);
                CREATE TABLE sets (
                    set_num TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    year INTEGER NOT NULL,
                    theme_id INTEGER NOT NULL REFERENCES themes(id),
                    num_parts INTEGER NOT NULL,
                    img_url TEXT NOT NULL
                );
                CREATE INDEX sets_theme ON sets(theme_id);
                CREATE INDEX sets_year ON sets(year);
                CREATE TABLE minifigures (
                    fig_num TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    num_parts INTEGER NOT NULL,
                    img_url TEXT NOT NULL
                );
                """
            )
            theme_rows = list(
                _read_rows(data_directory / "themes.csv", ThemeRow, {"id", "parent_id"})
            )
            self._themes = _resolve_themes(theme_rows)
            with self._connection:
                self._connection.executemany(
                    "INSERT INTO themes VALUES (:id, :name, :parent_id)",
                    (row.model_dump() for row in theme_rows),
                )
                self._connection.executemany(
                    "INSERT INTO sets VALUES "
                    "(:set_num, :name, :year, :theme_id, :num_parts, :img_url)",
                    (
                        row.model_dump()
                        for row in _read_rows(
                            data_directory / "sets.csv",
                            SetRow,
                            {"year", "theme_id", "num_parts"},
                        )
                    ),
                )
                self._connection.executemany(
                    "INSERT INTO minifigures VALUES (:fig_num, :name, :num_parts, :img_url)",
                    (
                        row.model_dump()
                        for row in _read_rows(
                            data_directory / "minifigs.csv", Minifigure, {"num_parts"}
                        )
                    ),
                )
            self._connection.execute("PRAGMA query_only = ON")
        except (OSError, UnicodeError, csv.Error, sqlite3.Error, ValueError) as error:
            self._connection.close()
            raise CatalogError(f"Cannot load catalog from {data_directory}: {error}") from error

    def close(self) -> None:
        self._connection.close()

    def _page(
        self,
        table: str,
        primary_key: str,
        query: PageQuery,
        conditions: list[str],
        parameters: dict[str, str | int],
        prefix: str = "",
    ) -> tuple[list[sqlite3.Row], int, int | None]:
        where_clause = " AND ".join(conditions) if conditions else "1"
        total: int = self._connection.execute(
            f"{prefix} SELECT COUNT(*) FROM {table} WHERE {where_clause}", parameters
        ).fetchone()[0]
        rows = self._connection.execute(
            f"{prefix} SELECT * FROM {table} WHERE {where_clause} "
            f"ORDER BY {primary_key} LIMIT :limit OFFSET :offset",
            {**parameters, "limit": query.limit, "offset": query.offset},
        ).fetchall()
        following_offset = query.offset + len(rows)
        next_offset = following_offset if following_offset < total else None
        return rows, total, next_offset

    def search_sets(self, query: SetQuery) -> SetSearchResults:
        conditions: list[str] = []
        parameters: dict[str, str | int] = {}
        for column in ("set_num", "year", "num_parts"):
            value = getattr(query, column)
            if value is not None:
                conditions.append(f"{column} = :{column}")
                parameters[column] = value
        for column in ("year", "num_parts"):
            for boundary, operator in (("minimum", ">="), ("maximum", "<=")):
                parameter = f"{boundary}_{column}"
                value = getattr(query, parameter)
                if value is not None:
                    conditions.append(f"{column} {operator} :{parameter}")
                    parameters[parameter] = value
        if query.name is not None:
            conditions.append("instr(casefold(name), :name) > 0")
            parameters["name"] = query.name.casefold()

        prefix = ""
        matched_themes: list[Theme] = []
        if query.theme_id is not None or query.theme_name is not None:
            matched_themes = sorted(
                (
                    theme
                    for theme in self._themes.values()
                    if theme.id == query.theme_id
                    or (
                        query.theme_name is not None
                        and theme.name.casefold() == query.theme_name.casefold()
                    )
                ),
                key=lambda theme: theme.id,
            )
            if query.theme_id is not None:
                selector = "id = :selected_theme"
                parameters["selected_theme"] = query.theme_id
            else:
                assert query.theme_name is not None
                selector = "casefold(name) = :selected_theme"
                parameters["selected_theme"] = query.theme_name.casefold()
            prefix = f"""
                WITH RECURSIVE selected_themes(id) AS (
                    SELECT id FROM themes WHERE {selector}
                    UNION
                    SELECT themes.id FROM themes
                    JOIN selected_themes ON themes.parent_id = selected_themes.id
                )
            """
            conditions.append("theme_id IN (SELECT id FROM selected_themes)")

        rows, total, next_offset = self._page(
            "sets", "set_num", query, conditions, parameters, prefix
        )
        return SetSearchResults(
            items=[
                LegoSet(
                    **dict(row),
                    theme_name=self._themes[row["theme_id"]].name,
                    theme_path=self._themes[row["theme_id"]].path,
                )
                for row in rows
            ],
            matched_themes=matched_themes,
            total=total,
            limit=query.limit,
            offset=query.offset,
            next_offset=next_offset,
        )

    def search_themes(self, query: ThemeQuery) -> SearchResults[Theme]:
        conditions: list[str] = []
        parameters: dict[str, str | int] = {}
        for column in ("id", "parent_id"):
            value = getattr(query, column)
            if value is not None:
                conditions.append(f"{column} = :{column}")
                parameters[column] = value
        if query.name is not None:
            conditions.append("instr(casefold(name), :name) > 0")
            parameters["name"] = query.name.casefold()
        rows, total, next_offset = self._page("themes", "id", query, conditions, parameters)
        return SearchResults[Theme](
            items=[self._themes[row["id"]] for row in rows],
            total=total,
            limit=query.limit,
            offset=query.offset,
            next_offset=next_offset,
        )

    def search_minifigures(self, query: MinifigureQuery) -> SearchResults[Minifigure]:
        conditions: list[str] = []
        parameters: dict[str, str | int] = {}
        if query.name is not None:
            conditions.append("instr(casefold(name), :name) > 0")
            parameters["name"] = query.name.casefold()
        rows, total, next_offset = self._page(
            "minifigures", "fig_num", query, conditions, parameters
        )
        return SearchResults[Minifigure](
            items=[Minifigure.model_validate(dict(row)) for row in rows],
            total=total,
            limit=query.limit,
            offset=query.offset,
            next_offset=next_offset,
        )
