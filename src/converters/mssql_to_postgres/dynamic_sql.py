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
