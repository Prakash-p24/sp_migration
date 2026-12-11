"""Pydantic schemas for the migration API."""

from typing import Literal

from pydantic import BaseModel, Field


class MigrationRequest(BaseModel):
    """Validated request body for a stored-procedure migration."""

    source: Literal["mssql", "mysql"] = Field(description="Source SQL dialect")
    target: Literal["postgres"] = Field(description="Target SQL dialect")
    target_version: Literal["16", "17", "18", "19"] = Field(
        default="16",
        description="PostgreSQL major version targeted by generated SQL",
    )
    source_code: str = Field(
        min_length=1, description="Stored procedure SQL to migrate"
    )


class MigrationData(BaseModel):
    """Converted procedure payload returned to the API caller."""

    source: str
    target: str
    target_version: str = "16"
    converted_code: str
    issues: list[dict[str, str]] = Field(default_factory=list)


class MigrationResponse(BaseModel):
    """Standard success envelope for procedure conversion."""

    status_code: Literal[200]
    message: str
    data: MigrationData
