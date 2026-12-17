import csv
from pathlib import Path

import pytest
from pydantic import ValidationError

from lego_mcp.catalog import Catalog, CatalogError
from lego_mcp.models import MinifigureQuery, SetQuery, ThemeQuery


def test_theme_descendants_and_duplicate_name_union(catalog: Catalog) -> None:
    technic = catalog.search_sets(SetQuery(theme_name="technic"))
    assert [item.set_num for item in technic.items] == ["001-1", "002-1", "003-1"]
    assert [theme.id for theme in technic.matched_themes] == [1]
    space = catalog.search_sets(SetQuery(theme_name="sPaCe"))
    assert [item.set_num for item in space.items] == ["002-1", "003-1", "004-1", "005-1"]
    assert [theme.id for theme in space.matched_themes] == [2, 3, 4]
    assert [item.id for item in space.matched_themes[1].path] == [1, 2, 3]
    assert [item.id for item in space.items[1].theme_path] == [1, 2, 3]
    specific = catalog.search_sets(SetQuery(theme_id=4))
    assert [item.set_num for item in specific.items] == ["004-1", "005-1"]
    unknown = catalog.search_sets(SetQuery(theme_name="Not a theme"))
    assert unknown.items == []
    assert unknown.matched_themes == []
    assert unknown.total == 0


def test_combined_ranges_literal_text_and_all_csv_fields(catalog: Catalog) -> None:
    result = catalog.search_sets(
        SetQuery(
            name="space",
            minimum_year=2025,
            maximum_year=2025,
            minimum_num_parts=100,
            maximum_num_parts=200,
            theme_id=1,
        )
    )
    assert [item.set_num for item in result.items] == ["001-1", "003-1"]
    assert result.items[0].name == "Space, Rover"
    assert result.items[0].img_url == "https://example.com/1.jpg"
    exact = catalog.search_sets(SetQuery(set_num="002-1", num_parts=0))
    assert [item.set_num for item in exact.items] == ["002-1"]
    assert catalog.search_sets(SetQuery(name="100%_")).total == 1
    assert catalog.search_sets(SetQuery(name="' OR 1=1 --")).total == 0
    assert catalog.search_sets(SetQuery(name="STRASSE")).total == 1


def test_pagination_boundaries(catalog: Catalog) -> None:
    first = catalog.search_sets(SetQuery(year=2025, limit=2))
    assert (first.total, first.limit, first.offset, first.next_offset) == (3, 2, 0, 2)
    assert [item.set_num for item in first.items] == ["001-1", "003-1"]
    last = catalog.search_sets(SetQuery(year=2025, limit=2, offset=2))
    assert [item.set_num for item in last.items] == ["005-1"]
    assert last.next_offset is None
    beyond = catalog.search_sets(SetQuery(offset=100))
    assert beyond.items == []
    assert beyond.total == 6
    assert beyond.next_offset is None


def test_theme_lookup_and_minifigure_search(catalog: Catalog) -> None:
    themes = catalog.search_themes(ThemeQuery(name="SPACE", parent_id=1))
    assert [item.id for item in themes.items] == [2]
    assert catalog.search_themes(ThemeQuery(id=3)).items[0].parent_id == 2
    assert catalog.search_themes(ThemeQuery(name="STRASSE")).total == 1
    figures = catalog.search_minifigures(MinifigureQuery(name="CAPTAIN", limit=1))
    assert figures.total == 2
    assert figures.next_offset == 1
    assert figures.items[0].name == "Captain, Blue"
    assert figures.items[0].fig_num == "fig-001"


@pytest.mark.parametrize(
    "values",
    [
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
        {"limit": True},
        {"year": "2025"},
        {"name": "  "},
        {"theme_id": 1, "theme_name": "Technic"},
        {"year": 2025, "minimum_year": 2020},
        {"minimum_year": 2026, "maximum_year": 2025},
        {"num_parts": 0, "maximum_num_parts": 10},
        {"minimum_num_parts": 4, "maximum_num_parts": 2},
        {"num_parts": -1},
        {"offset": 2**63},
        {"year": 2**63},
        {"nonexistent_filter": "value"},
    ],
)
def test_reject_invalid_queries(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SetQuery.model_validate(values)


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("themes.csv", "id,name,parent_id\n1,Technic,2\n2,Space,1\n", "cycle"),
        ("themes.csv", "id,name,parent_id\n1,Technic,99\n", "unknown parent"),
        ("themes.csv", "id,name,parent_id\n1,Technic,\n1,Other,\n", "duplicate theme"),
        ("themes.csv", "id,name,parent_id\n1,,\n", "name"),
        ("sets.csv", "wrong,columns\nx,y\n", "expected CSV columns"),
        (
            "sets.csv",
            "set_num,name,year,theme_id,num_parts,img_url\n001,A,2025,99,1,\n",
            "FOREIGN KEY",
        ),
        (
            "sets.csv",
            "set_num,name,year,theme_id,num_parts,img_url\n001,A,no,1,1,\n",
            "invalid integer",
        ),
        (
            "sets.csv",
            "set_num,name,year,theme_id,num_parts,img_url\n001,A,2025,1,-1,\n",
            "num_parts",
        ),
        (
            "sets.csv",
            "set_num,name,year,theme_id,num_parts,img_url\n001,A,2025,1,1,,extra\n",
            "column count",
        ),
        (
            "sets.csv",
            'set_num,name,year,theme_id,num_parts,img_url\n001,"Unclosed',
            "unexpected end",
        ),
        (
            "minifigs.csv",
            "fig_num,name,num_parts,img_url\nfig-1,A,1,\nfig-1,B,2,\n",
            "UNIQUE",
        ),
    ],
)
def test_invalid_catalog(data_directory: Path, filename: str, content: str, message: str) -> None:
    (data_directory / filename).write_text(content, encoding="utf-8")
    with pytest.raises(CatalogError, match=message):
        Catalog(data_directory)


def test_missing_external_csv_fails_instead_of_using_bundled_data(data_directory: Path) -> None:
    (data_directory / "sets.csv").unlink()
    with pytest.raises(CatalogError, match="sets.csv"):
        Catalog(data_directory)


def test_catalog_refresh_requires_recreation(data_directory: Path) -> None:
    catalog = Catalog(data_directory)
    try:
        with (data_directory / "minifigs.csv").open("a", encoding="utf-8", newline="") as file:
            csv.writer(file).writerow(["fig-004", "New figure", 3, ""])
        assert catalog.search_minifigures(MinifigureQuery(name="New figure")).total == 0
    finally:
        catalog.close()
    restarted_catalog = Catalog(data_directory)
    try:
        assert restarted_catalog.search_minifigures(MinifigureQuery(name="New figure")).total == 1
    finally:
        restarted_catalog.close()


def test_real_catalog_year_and_independent_technic_descendants() -> None:
    data_directory = Path(__file__).resolve().parents[1] / "data"
    with (data_directory / "themes.csv").open(encoding="utf-8", newline="") as source:
        themes = list(csv.DictReader(source))
    technic_ids = {row["id"] for row in themes if row["name"] == "Technic"}
    while True:
        expanded_ids = technic_ids | {
            row["id"] for row in themes if row["parent_id"] in technic_ids
        }
        if expanded_ids == technic_ids:
            break
        technic_ids = expanded_ids
    with (data_directory / "sets.csv").open(encoding="utf-8", newline="") as source:
        sets = list(csv.DictReader(source))
    expected_ids = sorted(row["set_num"] for row in sets if row["theme_id"] in technic_ids)
    catalog = Catalog(data_directory)
    try:
        assert catalog.search_sets(SetQuery(year=2025)).total == 1449
        actual_ids: list[str] = []
        offset = 0
        while True:
            page = catalog.search_sets(SetQuery(theme_name="Technic", limit=200, offset=offset))
            actual_ids.extend(item.set_num for item in page.items)
            assert page.total == len(expected_ids)
            if page.next_offset is None:
                break
            offset = page.next_offset
        assert actual_ids == expected_ids
    finally:
        catalog.close()
