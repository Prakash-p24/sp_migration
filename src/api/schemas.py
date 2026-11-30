"""Pydantic schemas for the migration API."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class MigrationRequest(BaseModel):
    """Validated request body for a stored-procedure migration."""

    source: Literal["mssql", "mysql"] = Field(description="Source SQL dialect")
    target: Literal["postgres"] = Field(description="Target SQL dialect")
    source_code: str = Field(
        min_length=1, description="Stored procedure SQL to migrate"
    )


class MigrationData(BaseModel):
    """Data payload containing conversion results."""

    source: str
    target: str
    converted_code: str


class MigrationResponse(BaseModel):
    """Successful PostgreSQL procedure generation response."""

    status_code: int = 200
    message: str = "Stored procedure converted successfully."
    data: MigrationData
