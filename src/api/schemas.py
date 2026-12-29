"""Pydantic schemas for the migration API."""

from typing import Literal

from pydantic import BaseModel, Field


class MigrationRequest(BaseModel):
    """Validated request body for a stored-procedure migration."""

    source: Literal["mssql", "postgres", "mysql"] = Field(
        description="Source SQL dialect"
    )
    target: Literal["mssql", "postgres", "mysql"] = Field(
        description="Target SQL dialect"
    )
    source_code: str = Field(
        min_length=1, description="Stored procedure SQL to migrate"
    )
    max_sp: int = Field(
        default=None,
        ge=1,
        description=(
            "Reserved for future use. Currently not enforced; all procedures in "
            "the request are processed."
        ),
    )


class MigrationData(BaseModel):
    """Converted procedure payload returned to the API caller."""

    source: str
    target: str
    converted_code: str
    issues: list[dict[str, str]] = Field(default_factory=list)


class MigrationResponse(BaseModel):
    """Standard success envelope for procedure conversion."""

    status_code: Literal[200]
    message: str
    data: MigrationData
