"""Validate generated PostgreSQL SQL using a PostgreSQL server or parser."""

import re
from typing import Any
from sqlalchemy import text


class OutputValidator:
    def analyze(self, sql: str) -> dict[str, Any]:
        """Validate generated PL/pgSQL using PostgreSQL connection if available,
        plus heuristic checks for unrendered Python artifacts.
        """
        errors: list[str] = []

        # 1. Heuristic check: detect any leaked Python IR object representations
        python_object_patterns = [
            r"ComparisonExpression\(",
            r"VariableReference\(",
            r"ColumnReference\(",
            r"BinaryExpression\(",
            r"UnaryExpression\(",
            r"CaseExpression\(",
            r"RawExpression\(",
            r"Literal\(",
            r"Statement\(",
        ]
        for pattern in python_object_patterns:
            if re.search(pattern, sql):
                errors.append(f"Generated SQL contains unrendered IR object pattern: {pattern}")

        # 2. Database validation via rollback transaction (if DB engine is available)
        validated_by_db = False
        try:
            from src.database.connection import engine
            with engine.connect() as conn:
                trans = conn.begin()
                try:
                    conn.execute(text("SET check_function_bodies = false;"))
                    conn.execute(text(sql))
                    validated_by_db = True
                except Exception as db_err:
                    err_msg = str(db_err).split("\n")[0]
                    errors.append(f"PostgreSQL syntax check failed: {err_msg}")
                finally:
                    trans.rollback()
        except Exception:
            # If database is unreachable, rely on heuristic validation
            pass

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "method": "postgres_server" if validated_by_db else "heuristic",
        }
