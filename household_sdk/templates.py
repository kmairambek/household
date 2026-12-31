"""A setup in one file: the templates that ship with the app and the ones families give each other."""

from typing import Annotated, Any, Literal

from pydantic import Field

from .contracts import (
    Contract,
    CreateRecord,
    Icon,
    Key,
    Label,
    LinkRecord,
    PutPage,
    PutQuery,
    PutRelation,
    PutType,
    PutWorkflow,
)

FORMAT = "household.template.v1"
Text = Annotated[str, Field(max_length=1000)]
Language = Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")]

# A template can only add these. Nothing here can touch people, access, connections, settings or files.
Part = Annotated[
    PutType | PutRelation | PutQuery | PutPage | PutWorkflow,
    Field(discriminator="op"),
]
Sample = Annotated[CreateRecord | LinkRecord, Field(discriminator="op")]


class TemplateFile(Contract):
    """Texts may be written as `$t:name`, with the words for each language in `strings`."""

    format: Literal["household.template.v1"]
    key: Key
    label: dict[Language, Label] = Field(min_length=1, max_length=40)
    description: dict[Language, Annotated[str, Field(max_length=500)]] = Field(
        default_factory=dict, max_length=40
    )
    icon: Icon | None = None
    tags: list[Label] = Field(default_factory=list, max_length=10)
    # Checked as `Part` and `Sample` once the words of one language are filled in.
    operations: list[dict[str, Any]] = Field(min_length=1, max_length=150)
    samples: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    strings: dict[Language, dict[str, Text]] = Field(default_factory=dict, max_length=40)
