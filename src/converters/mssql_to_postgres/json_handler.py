"""Render structured MSSQL OPENJSON table sources as PostgreSQL JSONB rows."""

import re
from collections.abc import Callable


class OpenJsonRenderer:
    """Render OPENJSON table sources using configured PostgreSQL mappings."""

    def __init__(
        self,
        source_mappings: dict,
        datatype_converter,
        translate_expression: Callable[[str], str],
        quote_identifier: Callable[[str], str],
        error_type: type[Exception],
    ):
        self._source_mappings = source_mappings
        self._datatype_converter = datatype_converter
        self._translate_expression = translate_expression
        self._quote_identifier = quote_identifier
        self._error_type = error_type

    def column_references(self, table: dict | None) -> dict[tuple[str, str], str]:
        if not isinstance(table, dict) or table.get("kind") != "OPENJSON":
            return {}
        options = self._handler_options()
        array_mode = options.get("array_mode")
        if array_mode != "single_object" and not self._uses_recordset(
            table, array_mode
        ):
            return {}

        alias = str(table.get("alias") or options.get("default_table_alias", ""))
        references = {}
        for column in table.get("columns", []):
            name = str(column.get("name") or "").strip()
            path = self._openjson_path(column.get("path") or f"$.{name}")
            if len(path) != 1 or path[0] != name:
                return {}
            exact_name = '"' + path[0].replace('"', '""') + '"'
            references[(alias.casefold(), name.casefold())] = exact_name
        return references

    def _uses_recordset(self, table: dict, array_mode: str) -> bool:
        """Check whether paths map directly to top-level column names."""
        if array_mode != "object_or_array":
            return False
        columns = table.get("columns", [])
        if not columns:
            return False
        for column in columns:
            name = str(column.get("name") or "").strip()
            if not name:
                return False
            path = self._openjson_path(column.get("path") or f"$.{name}")
            if path != [name]:
                return False
        return True

    def render_table(self, table: dict) -> str:
        options = self._handler_options()
        array_mode = options.get("array_mode")
        if array_mode == "single_object":
            required = {
                "object_function",
                "default_table_alias",
                "input_cast_template",
                "array_mode",
            }
        else:
            required = {
                "object_function",
                "array_elements_function",
                "object_constructor",
                "json_type",
                "default_table_alias",
                "rows_alias",
                "row_value_alias",
                "record_alias",
                "input_cast_template",
                "array_input_template",
                "path_expression_template",
                "array_mode",
            }
        missing = sorted(key for key in required if not options.get(key))
        if missing:
            self._fail(
                "Database OPENJSON mapping is missing options: " + ", ".join(missing)
            )
        if array_mode == "single_object":
            return self._render_single_object(table, options)
        if array_mode != "object_or_array":
            self._fail(f"Unsupported OPENJSON array_mode: {array_mode!r}.")

        columns = table.get("columns", [])
        if not columns:
            self._fail("OPENJSON without a WITH column declaration is not supported yet.")

        alias = table.get("alias") or options["default_table_alias"]
        input_expression = self._translate_expression(
            str(table.get("expression") or "")
        )
        try:
            json_input = options["input_cast_template"].format(
                expression=input_expression
            )
            if table.get("path"):
                json_input = self._openjson_path_expression(
                    json_input, self._openjson_path(table["path"]), options
                )
            array_input = options["array_input_template"].format(input=json_input)
        except (KeyError, ValueError, IndexError) as exc:
            self._fail(f"Invalid OPENJSON template in database mapping: {exc}")

        if self._uses_recordset(table, array_mode):
            definitions = self._record_definitions(columns, options)
            return (
                f"JSONB_TO_RECORDSET({array_input}) "
                f"AS {self._quote_identifier(alias)}({', '.join(definitions)})"
            )

        record_definitions = []
        record_projections = []
        json_object_arguments = []
        for column in columns:
            name = str(column.get("name") or "").strip()
            if not name:
                self._fail("OPENJSON column is missing its name.")
            target_type = self._column_type(column, options)
            target_column = self._quote_identifier(name)
            record_definitions.append(f"{target_column} {target_type}")
            record_projections.append(f"{options['record_alias']}.{target_column}")
            source_path = self._openjson_path(column.get("path") or f"$.{name}")
            value_expression = self._openjson_path_expression(
                f"{options['rows_alias']}.{self._quote_identifier(options['row_value_alias'])}",
                source_path,
                options,
            )
            json_object_arguments.extend((
                self._sql_string_literal(name.lower()),
                value_expression,
            ))

        object_expression = (
            f"{options['object_constructor']}({', '.join(json_object_arguments)})"
        )
        rows_alias = self._quote_identifier(options["rows_alias"])
        row_value_alias = self._quote_identifier(options["row_value_alias"])
        record_alias = self._quote_identifier(options["record_alias"])
        return (
            "LATERAL (SELECT "
            f"{', '.join(record_projections)} "
            f"FROM {options['array_elements_function']}({array_input}) "
            f"AS {rows_alias}({row_value_alias}) "
            f"CROSS JOIN LATERAL {options['object_function']}({object_expression}) "
            f"AS {record_alias}({', '.join(record_definitions)})"
            f") AS {self._quote_identifier(alias)}"
        )

    def _render_single_object(self, table: dict, options: dict) -> str:
        columns = table.get("columns", [])
        if not columns:
            self._fail("OPENJSON without a WITH column declaration is not supported yet.")

        alias = table.get("alias") or options["default_table_alias"]
        input_expression = self._translate_expression(
            str(table.get("expression") or "")
        )
        try:
            json_input = options["input_cast_template"].format(
                expression=input_expression
            )
            if table.get("path"):
                json_input = self._openjson_path_expression(
                    json_input, self._openjson_path(table["path"]), options
                )
        except (KeyError, ValueError, IndexError) as exc:
            self._fail(f"Invalid OPENJSON template in database mapping: {exc}")

        definitions = []
        seen = set()
        for column in columns:
            name = str(column.get("name") or "").strip()
            if not name:
                self._fail("OPENJSON column is missing its name.")
            path = self._openjson_path(column.get("path") or f"$.{name}")
            if len(path) != 1 or path[0] != name:
                self._fail(
                    "OPENJSON single_object mode requires each WITH column path "
                    "to name that same top-level JSON property."
                )
            if name.casefold() in seen:
                self._fail(f"OPENJSON contains duplicate output column {name!r}.")
            seen.add(name.casefold())
            exact_name = '"' + name.replace('"', '""') + '"'
            definitions.append(
                f"{exact_name} {self._column_type(column, options)}"
            )

        return (
            f"{options['object_function']}({json_input}) "
            f"AS {self._quote_identifier(alias)}({', '.join(definitions)})"
        )

    def _record_definitions(self, columns: list[dict], options: dict) -> list[str]:
        definitions = []
        for column in columns:
            name = str(column.get("name") or "").strip()
            if not name:
                self._fail("OPENJSON column is missing its name.")
            exact_name = '"' + name.replace('"', '""') + '"'
            definitions.append(f"{exact_name} {self._column_type(column, options)}")
        return definitions

    def _column_type(self, column: dict, options: dict) -> str:
        if column.get("as_json"):
            return str(options.get("json_type") or "JSONB")
        source_type = str(column.get("data_type") or "").strip()
        target_type, found = self._datatype_converter.convert_with_status(source_type)
        if not found:
            self._fail(
                f"No data type mapping was found for OPENJSON column "
                f"{column.get('name')!r} with source type {source_type!r}."
            )
        return target_type

    def _handler_options(self) -> dict:
        mapping = self._source_mappings.get("JSON", {}).get("OPENJSON", {})
        metadata = mapping.get("metadata", {})
        options = metadata.get("handler_options", {}) if isinstance(metadata, dict) else {}
        if not isinstance(options, dict):
            self._fail("Database OPENJSON mapping has invalid handler_options.")
        return options

    def _openjson_path(self, path: str) -> list[str]:
        normalized = str(path).strip()
        literal = re.fullmatch(r"N?'((?:''|[^'])*)'", normalized, re.IGNORECASE)
        if literal:
            normalized = literal.group(1).replace("''", "'")
        if normalized == "$":
            return []
        if not normalized.startswith("$."):
            self._fail(
                f"Unsupported OPENJSON path {path!r}; expected '$' or '$.property[.property]'."
            )
        parts = normalized[2:].split(".")
        if any(
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*|\d+", part)
            for part in parts
        ):
            self._fail(
                f"Unsupported OPENJSON path {path!r}; only simple properties and array indexes are supported."
            )
        return parts

    def _openjson_path_expression(self, input_expression, path, options):
        if not path:
            return input_expression
        path_array = "ARRAY[" + ", ".join(
            self._sql_string_literal(part) for part in path
        ) + "]::text[]"
        try:
            return options["path_expression_template"].format(
                input=input_expression,
                path=path_array,
            )
        except (KeyError, ValueError, IndexError) as exc:
            self._fail(f"Invalid OPENJSON path template in database mapping: {exc}")

    @staticmethod
    def _sql_string_literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    def _fail(self, message: str):
        raise self._error_type(message)
