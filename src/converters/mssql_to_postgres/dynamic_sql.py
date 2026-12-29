"""Helpers for reading SQL Server sp_executesql parameter declarations."""

from __future__ import annotations

import re


def decode_tsql_string_literal(value: str) -> str | None:
    """Return a decoded T-SQL string literal, or None for other expressions."""
    match = re.fullmatch(
        r"\s*N?'(?P<body>(?:''|[^'])*)'\s*;?\s*",
        value,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return None
    return match.group("body").replace("''", "'")


def bind_dynamic_sql_parameters(
    sql: str, parameters: list[dict[str, object]]
) -> str:
    """Replace declared T-SQL bind names with PostgreSQL positional markers.

    Only SQL code is rewritten; occurrences in SQL string literals, identifiers,
    and comments remain text. Marker order matches the input parameter order used
    by ``EXECUTE ... USING``.
    """
    positions = {
        str(item["name"]).casefold(): f"${index}"
        for index, item in enumerate(
            (item for item in parameters if not item.get("output")), 1
        )
    }
    if not positions:
        return sql

    result: list[str] = []
    index = 0
    state = "code"
    block_depth = 0
    while index < len(sql):
        char = sql[index]
        next_char = sql[index + 1] if index + 1 < len(sql) else ""
        if state == "code":
            if char == "'":
                state = "single"
                result.append(char)
                index += 1
                continue
            if char == '"':
                state = "double"
                result.append(char)
                index += 1
                continue
            if char == "[":
                state = "bracket"
                result.append(char)
                index += 1
                continue
            if char == "-" and next_char == "-":
                state = "line_comment"
                result.append("--")
                index += 2
                continue
            if char == "/" and next_char == "*":
                state = "block_comment"
                block_depth = 1
                result.append("/*")
                index += 2
                continue
            if char == "@" and next_char == "@":
                result.append("@@")
                index += 2
                continue
            if char == "@" and (
                index == 0 or not (sql[index - 1].isalnum() or sql[index - 1] in "_$@")
            ):
                match = re.match(r"@([A-Za-z_][\w$]*)", sql[index:])
                if match:
                    replacement = positions.get(match.group(1).casefold())
                    if replacement:
                        result.append(replacement)
                        index += len(match.group(0))
                        continue
            result.append(char)
            index += 1
            continue

        result.append(char)
        if state == "single" and char == "'":
            if next_char == "'":
                result.append(next_char)
                index += 2
                continue
            state = "code"
        elif state == "double" and char == '"':
            if next_char == '"':
                result.append(next_char)
                index += 2
                continue
            state = "code"
        elif state == "bracket" and char == "]":
            if next_char == "]":
                result.append(next_char)
                index += 2
                continue
            state = "code"
        elif state == "line_comment" and char in "\r\n":
            state = "code"
        elif state == "block_comment":
            if char == "/" and next_char == "*":
                block_depth += 1
                result.append(next_char)
                index += 2
                continue
            if char == "*" and next_char == "/":
                block_depth -= 1
                result.append(next_char)
                index += 2
                if block_depth == 0:
                    state = "code"
                continue
        index += 1
    return "".join(result)


def rewrite_temp_table_references_in_literals(sql: str) -> str:
    """Remove SQL Server temp-table markers inside dynamic SQL string literals."""
    temp_reference = re.compile(
        r"(?is)(?P<prefix>\b(?:FROM|JOIN|UPDATE|INTO|TABLE|TRUNCATE\s+TABLE|DELETE\s+FROM)\s+)"
        r"(?:(?:\[?tempdb\]?\s*\.\s*\.\s*))?"
        r"(?:\[(?P<bracket>#{1,2}[^\]]+)\]|(?P<plain>#{1,2}[A-Za-z_][\w$]*))"
    )

    def rewrite_literal_body(body: str) -> str:
        def replace(match: re.Match[str]) -> str:
            identifier = match.group("bracket") or match.group("plain")
            return match.group("prefix") + identifier.lstrip("#")

        return temp_reference.sub(replace, body)

    result: list[str] = []
    index = 0
    while index < len(sql):
        quote_start = index
        if sql[index:index + 1].casefold() == "n" and index + 1 < len(sql) and sql[index + 1] == "'":
            quote_start += 1
        if sql[quote_start:quote_start + 1] != "'":
            result.append(sql[index])
            index += 1
            continue

        result.append(sql[index:quote_start + 1])
        cursor = quote_start + 1
        body_start = cursor
        body: list[str] = []
        while cursor < len(sql):
            if sql[cursor] == "'":
                if cursor + 1 < len(sql) and sql[cursor + 1] == "'":
                    body.append(sql[body_start:cursor] + "'")
                    cursor += 2
                    body_start = cursor
                    continue
                body.append(sql[body_start:cursor])
                literal_body = "".join(body)
                result.append(
                    rewrite_literal_body(literal_body).replace("'", "''")
                )
                result.append("'")
                index = cursor + 1
                break
            cursor += 1
        else:
            result.append(sql[body_start:])
            return "".join(result)
    return "".join(result)


def resolve_sequence_nextval_sql(
    source_name: str, config: dict | None
) -> str:
    """Resolve one SQL Server sequence name to its configured PostgreSQL nextval() call."""
    options = config.get("options", {}) if isinstance(config, dict) else {}
    mappings = config.get("mappings", {}) if isinstance(config, dict) else {}
    if not isinstance(options, dict) or not options.get("sequence_value"):
        raise ValueError(
            "No active PostgreSQL database mapping is configured for NEXT VALUE FOR."
        )
    target_template = options.get("target_template")
    if (
        not isinstance(target_template, str)
        or "{sequence_name}" not in target_template
    ):
        raise ValueError(
            "The NEXT VALUE FOR mapping requires a target_template containing "
            "{sequence_name}."
        )
    cleaned_source = re.sub(r"\s+", "", re.sub(r'[\[\]"]', "", source_name))
    source_key = cleaned_source.casefold()
    mapping = next(
        (
            value
            for name, value in mappings.items()
            if re.sub(r"\s+", "", re.sub(r'[\[\]"]', "", name)).casefold()
            == source_key
        ),
        None,
    )
    target_name = mapping.get("target") if isinstance(mapping, dict) else None
    if target_name is not None:
        if not isinstance(target_name, str) or not re.fullmatch(
            r"[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)*", target_name.strip()
        ):
            raise ValueError(
                f"No valid PostgreSQL sequence mapping is configured for {cleaned_source!r}."
            )
        resolved = target_name.strip()
    elif re.fullmatch(
        r"[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*){0,2}", cleaned_source
    ):
        # No explicit rename row exists in SEQUENCE mappings; derive the
        # lowercase PostgreSQL identifier directly from the validated name.
        resolved = cleaned_source.lower()
    else:
        raise ValueError(
            f"No valid PostgreSQL sequence mapping is configured for {cleaned_source!r}."
        )
    return target_template.replace("{sequence_name}", resolved)


def rewrite_next_value_for(sql: str, config: dict | None) -> str:
    """Rewrite configured T-SQL sequence references outside literals/comments."""
    sequence_pattern = re.compile(
        r"(?i)(?<![\w$@#])NEXT\s+VALUE\s+FOR\s+"
        r"(?P<sequence>(?:\[(?:[^\]]|\]\])+\]|"
        r'"(?:""|[^"])+"|[A-Za-z_][\w$]*)'
        r"(?:\s*\.\s*(?:\[(?:[^\]]|\]\])+\]|"
        r'"(?:""|[^"])+"|[A-Za-z_][\w$]*))*)'
    )

    def replace(match: re.Match[str]) -> str:
        return resolve_sequence_nextval_sql(match.group("sequence"), config)

    result = []
    index = 0
    state = "code"
    block_depth = 0
    while index < len(sql):
        char = sql[index]
        next_char = sql[index + 1] if index + 1 < len(sql) else ""
        if state == "code":
            if char == "'":
                state = "single"
                result.append(char)
                index += 1
                continue
            if char == '"':
                state = "double"
                result.append(char)
                index += 1
                continue
            if char == "[":
                state = "bracket"
                result.append(char)
                index += 1
                continue
            if char == "-" and next_char == "-":
                state = "line_comment"
                result.append("--")
                index += 2
                continue
            if char == "/" and next_char == "*":
                state = "block_comment"
                block_depth = 1
                result.append("/*")
                index += 2
                continue
            match = sequence_pattern.match(sql, index)
            if match:
                result.append(replace(match))
                index = match.end()
                continue
            result.append(char)
            index += 1
            continue

        result.append(char)
        if state == "single" and char == "'":
            if next_char == "'":
                result.append(next_char)
                index += 2
                continue
            state = "code"
        elif state == "double" and char == '"':
            if next_char == '"':
                result.append(next_char)
                index += 2
                continue
            state = "code"
        elif state == "bracket" and char == "]":
            if next_char == "]":
                result.append(next_char)
                index += 2
                continue
            state = "code"
        elif state == "line_comment" and char in "\r\n":
            state = "code"
        elif state == "block_comment":
            if char == "/" and next_char == "*":
                block_depth += 1
                result.append(next_char)
                index += 2
                continue
            if char == "*" and next_char == "/":
                block_depth -= 1
                result.append(next_char)
                index += 2
                if block_depth == 0:
                    state = "code"
                continue
        index += 1
    return "".join(result)


def split_sql_commas(value: str) -> list[str]:
    """Split a SQL list on commas outside strings and nested parentheses."""
    parts: list[str] = []
    start = 0
    depth = 0
    index = 0
    quote: str | None = None
    while index < len(value):
        char = value[index]
        if quote:
            if char == quote:
                if index + 1 < len(value) and value[index + 1] == quote:
                    index += 2
                    continue
                quote = None
        elif char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            parts.append(value[start:index].strip())
            start = index + 1
        index += 1
    tail = value[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def parse_sp_executesql_parameter_names(definition: str | None) -> list[str]:
    """Extract dynamic parameter names in declaration order without types."""
    return [item["name"] for item in parse_sp_executesql_parameters(definition)]


def parse_sp_executesql_parameters(definition: str | None) -> list[dict[str, object]]:
    """Extract declared dynamic SQL parameter names and OUTPUT modes."""
    if not definition:
        return []
    decoded = decode_tsql_string_literal(definition)
    if decoded is None:
        return []
    parameters = []
    for declaration in split_sql_commas(decoded):
        match = re.match(r"\s*@(?P<name>[A-Za-z_][\w$]*)\b", declaration)
        if match:
            parameters.append({
                "name": match.group("name"),
                "output": bool(re.search(r"\b(?:OUT|OUTPUT)\b", declaration, re.IGNORECASE)),
            })
    return parameters
