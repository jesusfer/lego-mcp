"""Validated query contracts and structured tool results."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonnegativeInteger = Annotated[int, Field(ge=0, le=2**63 - 1, strict=True)]
PositiveInteger = Annotated[int, Field(gt=0, le=2**63 - 1, strict=True)]
SearchText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PageQuery(Model):
    limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 50
    offset: NonnegativeInteger = 0


class SetQuery(PageQuery):
    set_num: SearchText | None = None
    name: SearchText | None = None
    year: PositiveInteger | None = None
    minimum_year: PositiveInteger | None = None
    maximum_year: PositiveInteger | None = None
    theme_id: PositiveInteger | None = None
    theme_name: SearchText | None = None
    num_parts: NonnegativeInteger | None = None
    minimum_num_parts: NonnegativeInteger | None = None
    maximum_num_parts: NonnegativeInteger | None = None

    @model_validator(mode="after")
    def validate_filter_combinations(self) -> Self:
        if self.theme_id is not None and self.theme_name is not None:
            raise ValueError("Supply theme_id or theme_name, not both")
        for field_name in ("year", "num_parts"):
            exact_value = getattr(self, field_name)
            minimum_value = getattr(self, f"minimum_{field_name}")
            maximum_value = getattr(self, f"maximum_{field_name}")
            if exact_value is not None and (minimum_value is not None or maximum_value is not None):
                raise ValueError(f"Supply {field_name} or its range, not both")
            if (
                minimum_value is not None
                and maximum_value is not None
                and minimum_value > maximum_value
            ):
                raise ValueError(f"minimum_{field_name} must not exceed maximum_{field_name}")
        return self


class ThemeQuery(PageQuery):
    id: PositiveInteger | None = None
    name: SearchText | None = None
    parent_id: PositiveInteger | None = None


class MinifigureQuery(PageQuery):
    name: SearchText | None = None


class ThemeReference(Model):
    id: PositiveInteger
    name: SearchText


class ThemeRow(ThemeReference):
    parent_id: PositiveInteger | None


class Theme(ThemeRow):
    path: list[ThemeReference]


class SetRow(Model):
    set_num: SearchText
    name: SearchText
    year: PositiveInteger
    theme_id: PositiveInteger
    num_parts: NonnegativeInteger
    img_url: str


class LegoSet(SetRow):
    theme_name: str
    theme_path: list[ThemeReference]


class Minifigure(Model):
    fig_num: SearchText
    name: SearchText
    num_parts: NonnegativeInteger
    img_url: str


class SearchResults[Item](Model):
    items: list[Item]
    total: int
    limit: int
    offset: int
    next_offset: int | None


class SetSearchResults(SearchResults[LegoSet]):
    matched_themes: list[Theme]
