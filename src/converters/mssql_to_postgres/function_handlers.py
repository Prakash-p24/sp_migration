"""Semantic SQLGlot rewrites for mapped SQL Server built-in functions."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from typing import Any, NamedTuple

from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter


class FunctionHandlerError(ValueError):
    """A mapped function cannot be safely represented for this call shape."""


class _FunctionCall(NamedTuple):
    source_name: str
    arguments: list[Any]
    exp: Any
    sqlglot: Any
    options: dict[str, Any]
    datatype_mappings: dict[str, str]


def apply_mssql_function_handler(
    node,
    handlers: dict[str, str],
    aliases: dict[str, str],
    sqlglot,
    matched: set[str],
    handler_options: dict[str, dict[str, Any]] | None = None,
    datatype_mappings: dict[str, str] | None = None,
):
    """Rewrite a marked source-function call using its registered handler."""
    from sqlglot import exp

    if not isinstance(node, exp.Anonymous):
        return node
    source_name = aliases.get(str(node.this).upper())
    if source_name is None:
        return node

    handler_name = handlers.get(source_name)
    if not handler_name:
        return node
    matched.add(source_name)

    handler = _HANDLER_REGISTRY.get(handler_name.casefold())
    options = (handler_options or {}).get(source_name, {})
    if handler is None:
        raise FunctionHandlerError(
            f"Database mapping for {source_name} names unimplemented handler "
            f"{handler_name!r}."
        )
    if isinstance(handler, str):
        raise FunctionHandlerError(options.get("unsupported_reason") or handler)
    arguments = [
        argument.transform(
            lambda child: apply_mssql_function_handler(
                child,
                handlers,
                aliases,
                sqlglot,
                matched,
                handler_options,
                datatype_mappings,
            )
        )
        if isinstance(argument, exp.Expression)
        else argument
        for argument in node.expressions
    ]
    return handler(
        _FunctionCall(
            source_name,
            arguments,
            exp,
            sqlglot,
            options,
            datatype_mappings or {},
        )
    )


def _unit(value, options: dict[str, Any] | None = None) -> str:
    raw = getattr(value, "name", None) or getattr(value, "this", None) or str(value or "")
    raw = str(raw).strip().strip("'\"").lower()
    opts = options or {}
    raw_aliases = opts.get("datepart_aliases")
    if not isinstance(raw_aliases, dict) or not raw_aliases:
        raise FunctionHandlerError("datepart_aliases must be configured in handler metadata.")
    aliases = {str(k).lower(): str(v).lower() for k, v in raw_aliases.items()}
    raw_units = opts.get("datepart_units")
    if not isinstance(raw_units, (list, set, tuple)) or not raw_units:
        raise FunctionHandlerError("datepart_units must be configured in handler metadata.")
    units = {str(u).lower() for u in raw_units}
    if raw not in aliases and raw not in units:
        raise FunctionHandlerError(f"Unsupported SQL Server datepart {raw!r}.")
    return aliases.get(raw, raw)


def _parse(template: str, sqlglot):
    return sqlglot.parse_one(template, read="postgres")


def _substitute(template, replacements, exp):
    return template.transform(
        lambda item: replacements[item.name].copy()
        if isinstance(item, exp.Column) and item.name in replacements
        else item
    )


def _configured_function_name(call: _FunctionCall, option_name: str) -> str:
    function_name = call.options.get(option_name)
    if not isinstance(function_name, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_$]*", function_name
    ):
        raise FunctionHandlerError(
            f"{call.source_name} requires a valid {option_name!r} in handler metadata."
        )
    return function_name


def _dateadd(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 3:
        raise FunctionHandlerError("DATEADD requires datepart, number, and date arguments.")
    unit = _unit(args[0], call.options)
    collapsed = call.options.get("collapsed_units")
    if not isinstance(collapsed, dict):
        raise FunctionHandlerError("DATEADD requires collapsed_units in handler metadata.")
    collapsed_map = {str(k).lower(): str(v).lower() for k, v in collapsed.items()}
    unit = collapsed_map.get(unit, unit)
    intervals = call.options.get("interval_map")
    if not isinstance(intervals, dict):
        raise FunctionHandlerError("DATEADD requires interval_map in handler metadata.")
    interval_map = {str(k).lower(): str(v) for k, v in intervals.items()}
    interval = interval_map.get(unit, f"INTERVAL '1 {unit}'")
    return _substitute(
        _parse(f"CAST(__dt AS TIMESTAMP) + (__n * {interval})", sqlglot),
        {"__dt": args[2], "__n": args[1]},
        exp,
    )


def _switchoffset(call: _FunctionCall):
    """Return the clock time at the requested offset for a timestamptz value.

    PostgreSQL timestamptz stores an instant, not a per-value display offset.
    This matches the adjusted wall-clock component of SWITCHOFFSET and returns
    timestamp without time zone, as requested by this migration mapping.
    """
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError(
            "SWITCHOFFSET requires a datetimeoffset value and an offset in minutes."
        )
    return _substitute(
        _parse(
            "(__value AT TIME ZONE 'UTC') "
            "+ (__offset * INTERVAL '1 MINUTE')",
            sqlglot,
        ),
        {"__value": args[0], "__offset": args[1]},
        exp,
    )


def _todatetimeoffset(call: _FunctionCall):
    """Attach a minute offset to a timezone-free timestamp as an instant."""
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError(
            "TODATETIMEOFFSET requires a timestamp and an offset in minutes."
        )
    return _substitute(
        _parse(
            "__value AT TIME ZONE (__offset * INTERVAL '1 MINUTE')",
            sqlglot,
        ),
        {"__value": args[0], "__offset": args[1]},
        exp,
    )


def _datediff(call: _FunctionCall):
    name = call.source_name
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 3:
        raise FunctionHandlerError(f"{name} requires datepart, start, and end arguments.")
    unit = _unit(args[0], call.options)
    start, end = args[1], args[2]
    if unit in {"day", "doy", "dow"}:
        template = "CAST(__end AS DATE) - CAST(__start AS DATE)"
    elif unit == "year":
        template = "EXTRACT(YEAR FROM __end) - EXTRACT(YEAR FROM __start)"
    elif unit == "quarter":
        template = (
            "(EXTRACT(YEAR FROM __end)*4+EXTRACT(QUARTER FROM __end))"
            "-(EXTRACT(YEAR FROM __start)*4+EXTRACT(QUARTER FROM __start))"
        )
    elif unit == "month":
        template = (
            "(EXTRACT(YEAR FROM __end)*12+EXTRACT(MONTH FROM __end))"
            "-(EXTRACT(YEAR FROM __start)*12+EXTRACT(MONTH FROM __start))"
        )
    elif unit == "week":
        template = (
            "FLOOR((CAST(__end AS DATE)-DATE '1900-01-07')::numeric/7)"
            "-FLOOR((CAST(__start AS DATE)-DATE '1900-01-07')::numeric/7)"
        )
    else:
        raw_divisors = call.options.get("epoch_divisors")
        if not isinstance(raw_divisors, dict) or not raw_divisors:
            raise FunctionHandlerError("epoch_divisors must be configured in handler metadata.")
        divisors = {str(k).lower(): v for k, v in raw_divisors.items()}
        divisor = divisors.get(unit)
        if divisor is None:
            raise FunctionHandlerError(f"DATEDIFF does not support datepart {unit!r}.")
        template = (
            f"FLOOR(EXTRACT(EPOCH FROM "
            f"(DATE_TRUNC('{unit}', __end)-DATE_TRUNC('{unit}', __start)))"
            f"/{divisor})"
        )
    result = _substitute(
        _parse(template, sqlglot),
        {"__start": start, "__end": end},
        exp,
    )
    target_type = call.options.get("target_type")
    if not isinstance(target_type, str) or not target_type.strip():
        raise FunctionHandlerError(f"{name} requires target_type in handler metadata.")
    return exp.Cast(this=result, to=exp.DataType.build(target_type))


def _date_part_integer(default_unit: str):
    """Extract a date part as PostgreSQL INTEGER from a date/datetime expression."""

    def handler(call: _FunctionCall):
        args, exp = call.arguments, call.exp
        if len(args) != 1:
            raise FunctionHandlerError(
                f"{call.source_name} requires exactly one date argument."
            )
        unit = str(call.options.get("unit") or default_unit).upper()
        cast_type = str(call.options.get("cast_type") or "INTEGER")
        date_expr = exp.Cast(
            this=args[0].copy(),
            to=exp.DataType.build("DATE"),
        )
        extracted = exp.Extract(
            this=exp.Var(this=unit),
            expression=date_expr,
        )
        return exp.Cast(
            this=extracted,
            to=exp.DataType.build(cast_type),
        )

    return handler


def _datepart(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("DATEPART requires datepart and date arguments.")
    unit = _unit(args[0], call.options)
    if unit == "dow":
        raise FunctionHandlerError(
            "DATEPART weekday depends on SQL Server's session DATEFIRST setting; "
            "configure DATEFIRST semantics explicitly."
        )
    unit = {"doy": "DOY"}.get(unit, unit.upper())
    return exp.Extract(this=exp.Var(this=unit), expression=args[1].copy())


def _convert(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) not in {2, 3}:
        raise FunctionHandlerError(
            "CONVERT requires a target type, expression, and optional style."
        )

    source_type = args[0].sql(dialect="tsql")
    target_type, found_mapping = MSSQLDataTypeConverter(
        call.datatype_mappings
    ).convert_with_status(source_type)
    if not found_mapping and source_type.upper().endswith("(MAX)"):
        raise FunctionHandlerError(
            f"CONVERT target type {source_type!r} requires a PostgreSQL type mapping."
        )
    target = exp.DataType.build(target_type)

    if len(args) == 2:
        return exp.Cast(this=args[1].copy(), to=target)

    style = args[2]
    if not isinstance(style, exp.Literal) or style.is_string:
        raise FunctionHandlerError(
            "CONVERT style must be a supported integer literal."
        )
    style_formats = call.options.get("style_formats", {})
    if not isinstance(style_formats, dict):
        raise FunctionHandlerError(
            "CONVERT style_formats handler metadata must be a mapping."
        )
    format_string = style_formats.get(str(style.this))
    if not isinstance(format_string, str) or not format_string:
        raise FunctionHandlerError(
            f"CONVERT style {style.this!r} has no configured PostgreSQL format."
        )

    character_types = call.options.get("character_types", [])
    if not isinstance(character_types, list):
        raise FunctionHandlerError(
            "CONVERT character_types handler metadata must be a list."
        )
    target_base = target_type.split("(", 1)[0].strip().upper()
    if target_base not in {str(item).strip().upper() for item in character_types}:
        raise FunctionHandlerError(
            "CONVERT styles are configured only for character target types."
        )

    formatted = exp.Anonymous(
        this=_configured_function_name(call, "format_function"),
        expressions=[
            args[1].copy(),
            exp.Literal.string(format_string),
        ],
    )
    return exp.Cast(this=formatted, to=target)


def _datename(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("DATENAME requires datepart and date arguments.")
    unit = _unit(args[0], call.options)
    patterns = call.options.get("datepart_formats")
    if not isinstance(patterns, dict):
        raise FunctionHandlerError(
            "DATENAME datepart_formats handler metadata must be a mapping."
        )
    pattern = patterns.get(unit)
    if pattern is None:
        raise FunctionHandlerError(
            f"DATENAME datepart {unit!r} has no configured PostgreSQL format."
        )
    if not isinstance(pattern, str) or not pattern:
        raise FunctionHandlerError(
            f"DATENAME format for datepart {unit!r} must be a non-empty string."
        )
    formatted = exp.Anonymous(
        this=_configured_function_name(call, "format_function"),
        expressions=[args[1].copy(), exp.Literal.string(pattern)],
    )
    return formatted

def _format_pattern(call: _FunctionCall, format_key: str):
    """Resolve a seeded literal pattern or build one from a seeded template."""
    options = call.options
    args = call.arguments
    if len(args) == 3:
        culture_value = args[2]
        if not isinstance(culture_value, call.exp.Literal) or not culture_value.is_string:
            raise FunctionHandlerError("FORMAT culture must be a string literal.")
        culture = str(culture_value.this)
        patterns = options.get("culture_patterns", {})
        templates = options.get("culture_templates", {})
        patterns = next(
            (value for key, value in patterns.items()
             if str(key).casefold() == culture.casefold()),
            None,
        ) if isinstance(patterns, dict) else None
        templates = next(
            (value for key, value in templates.items()
             if str(key).casefold() == culture.casefold()),
            None,
        ) if isinstance(templates, dict) else None
        if not isinstance(patterns, dict) or not isinstance(templates, dict):
            raise FunctionHandlerError(
                f"FORMAT culture {culture!r} does not have complete PostgreSQL mappings."
            )
    else:
        patterns = options.get("format_patterns", {})
        templates = options.get("format_templates", {})
        if not isinstance(patterns, dict) or not isinstance(templates, dict):
            raise FunctionHandlerError("FORMAT mapping metadata must be dictionaries.")

    pattern = patterns.get(format_key)
    multiplier = 1
    if isinstance(pattern, dict):
        multiplier = pattern.get("multiplier", 1)
        pattern = pattern.get("pattern")
    if pattern is not None:
        if not isinstance(pattern, str) or not pattern:
            raise FunctionHandlerError(
                f"FORMAT string {format_key!r} has an invalid configured pattern."
            )
        return pattern, multiplier, None

    match = re.fullmatch(r"([A-Za-z])(\d*)", format_key)
    template = templates.get(match.group(1)) if match else None
    if not isinstance(template, dict):
        raise FunctionHandlerError(
            f"FORMAT string {format_key!r} has no configured mapping."
        )
    try:
        precision = int(match.group(2)) if match.group(2) else int(
            template.get("default_precision", 2)
        )
        max_precision = int(template.get("max_precision", 38))
    except (TypeError, ValueError) as exc:
        raise FunctionHandlerError(f"Invalid FORMAT precision in {format_key!r}.") from exc
    if not 0 <= precision <= max_precision:
        raise FunctionHandlerError(
            f"FORMAT precision {precision} exceeds the configured limit ({max_precision})."
        )

    integer = template.get("integer_pattern")
    prefix = template.get("prefix", "")
    suffix = template.get("suffix", "")
    decimal = template.get("decimal_token", "D")
    digit = template.get("fraction_digit", "0")
    exponent = template.get("exponent_token", "")
    if not isinstance(integer, str) or not integer:
        raise FunctionHandlerError(f"FORMAT template {match.group(1)!r} has no integer pattern.")
    if any(not isinstance(item, str) for item in (prefix, suffix, decimal, digit, exponent)):
        raise FunctionHandlerError(f"FORMAT template {match.group(1)!r} contains invalid fields.")
    if precision and (not decimal or digit not in {"0", "9"}):
        raise FunctionHandlerError(f"FORMAT template {match.group(1)!r} has invalid precision fields.")

    pattern = (
        prefix + integer
        + (decimal + digit * precision if precision else "")
        + exponent + suffix
    )
    return pattern, template.get("multiplier", 1), template


def _format(call: _FunctionCall):
    """Translate SQL Server FORMAT() to a configured PostgreSQL TO_CHAR()."""
    args = call.arguments
    if len(args) not in {2, 3}:
        raise FunctionHandlerError(
            "FORMAT requires a value, a literal format string, and optional culture."
        )
    format_value = args[1]
    if not isinstance(format_value, call.exp.Literal) or not format_value.is_string:
        raise FunctionHandlerError("FORMAT requires a literal format string.")
    format_key = str(format_value.this)
    if not format_key:
        raise FunctionHandlerError("FORMAT requires a non-empty format string.")

    pattern, multiplier, template = _format_pattern(call, format_key)
    if not isinstance(pattern, str) or not pattern:
        raise FunctionHandlerError(f"FORMAT string {format_key!r} has an invalid mapping.")
    if (
        isinstance(multiplier, bool)
        or not isinstance(multiplier, (int, float))
        or (isinstance(multiplier, float) and not math.isfinite(multiplier))
    ):
        raise FunctionHandlerError("FORMAT mapping multiplier must be a finite number.")

    value = args[0].copy()
    if multiplier != 1:
        value = call.exp.Mul(
            this=value,
            expression=call.exp.Literal.number(str(multiplier)),
        )
    formatted = call.exp.Anonymous(
        this=_configured_function_name(call, "format_function"),
        expressions=[value, call.exp.Literal.string(pattern)],
    )
    if template and template.get("lowercase_result"):
        return call.exp.Lower(this=formatted)
    return formatted



def _isnumeric(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 1:
        raise FunctionHandlerError("ISNUMERIC requires exactly one expression.")
    validation_function = _configured_function_name(call, "validation_function")
    input_type = call.options.get("input_type")
    if not isinstance(input_type, str) or not input_type.strip():
        raise FunctionHandlerError("ISNUMERIC requires input_type in handler metadata.")
    template = (
        f"CASE WHEN {validation_function}(CAST(__value AS TEXT), "
        f"'{input_type}') THEN 1 ELSE 0 END"
    )
    return _substitute(_parse(template, sqlglot), {"__value": args[0]}, exp)


def _charindex(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {2, 3}:
        raise FunctionHandlerError(
            "CHARINDEX requires search and source strings, optionally a start position."
        )
    needle, haystack = args[:2]
    if len(args) == 3:
        template = (
            "CASE WHEN __start IS NULL THEN NULL "
            "WHEN POSITION(__needle IN SUBSTRING(__haystack FROM GREATEST(__start, 1))) = 0 THEN 0 "
            "ELSE POSITION(__needle IN SUBSTRING(__haystack FROM GREATEST(__start, 1))) "
            "+ GREATEST(__start, 1) - 1 END"
        )
        return _substitute(
            _parse(template, sqlglot),
            {"__needle": needle, "__haystack": haystack, "__start": args[2]},
            exp,
        )
    return exp.Position(this=needle.copy(), expression=haystack.copy())


def _timefromparts(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 5:
        raise FunctionHandlerError(
            "TIMEFROMPARTS requires hour, minute, second, fractions, and precision arguments."
        )
    try:
        precision = int(getattr(args[4], "this", None))
    except (TypeError, ValueError):
        precision = -1
    if not 0 <= precision <= 6:
        raise FunctionHandlerError(
            "TIMEFROMPARTS requires a literal precision from 0 through 6."
        )
    fraction = args[3].copy()
    if precision < 6:
        fraction = exp.Mul(
            this=fraction,
            expression=exp.Literal.number(10 ** (6 - precision)),
        )
    return exp.Anonymous(
        this="MAKE_TIME",
        expressions=[item.copy() for item in args[:3]] + [fraction],
    )


def _eomonth(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {1, 2}:
        raise FunctionHandlerError("EOMONTH requires a date and optional month offset.")
    offset = args[1] if len(args) == 2 else exp.Literal.number(0)
    template = (
        "(DATE_TRUNC('month', CAST(__date AS DATE) + "
        "(__offset * INTERVAL '1 month')) + INTERVAL '1 month - 1 day')::date"
    )
    return _substitute(
        _parse(template, sqlglot),
        {"__date": args[0], "__offset": offset},
        exp,
    )


def _quotename(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {1, 2}:
        raise FunctionHandlerError(
            "QUOTENAME requires an identifier and optional quote character."
        )
    raw_delimiters = call.options.get("allowed_delimiters")
    if not isinstance(raw_delimiters, (list, set, tuple)) or not raw_delimiters:
        raise FunctionHandlerError("QUOTENAME requires allowed_delimiters in handler metadata.")
    allowed_delimiters = {str(item) for item in raw_delimiters}
    if len(args) == 2:
        delimiter = args[1]
        if not isinstance(delimiter, exp.Literal) or not delimiter.is_string:
            raise FunctionHandlerError(
                "QUOTENAME's delimiter must be a supported literal."
            )
        if delimiter.this not in allowed_delimiters:
            raise FunctionHandlerError(
                "Only SQL identifier double-quote or bracket delimiters are supported by QUOTENAME."
            )
    try:
        if "max_length" not in call.options:
            raise FunctionHandlerError("QUOTENAME requires max_length in handler metadata.")
        max_length = int(call.options["max_length"])
    except (TypeError, ValueError) as exc:
        raise FunctionHandlerError("QUOTENAME max_length must be a positive integer.") from exc
    if max_length <= 0:
        raise FunctionHandlerError("QUOTENAME max_length must be a positive integer.")
    template = (
        f"CASE WHEN CHAR_LENGTH(__identifier) > {max_length} THEN NULL "
        "ELSE QUOTE_IDENT(__identifier) END"
    )
    return _substitute(
        _parse(template, sqlglot),
        {"__identifier": args[0]},
        exp,
    )


def _string_split(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) not in {2, 3}:
        raise FunctionHandlerError(
            "STRING_SPLIT requires a string, separator, and optional ordinal flag."
        )
    if len(args) == 3:
        ordinal = getattr(args[2], "this", None)
        if ordinal not in {0, "0", 1, "1"}:
            raise FunctionHandlerError("STRING_SPLIT ordinal must be a literal 0 or 1.")
        if str(ordinal) == "1":
            raise FunctionHandlerError(
                "STRING_SPLIT ordinal output has no direct single-column PostgreSQL equivalent."
            )
    return exp.Anonymous(
        this="STRING_TO_TABLE",
        expressions=[args[0].copy(), args[1].copy()],
    )


def _stuff(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 4:
        raise FunctionHandlerError(
            "STUFF requires source, start, length, and replacement arguments."
        )
    template = (
        "CASE WHEN __start <= 0 OR __length < 0 OR __start > CHAR_LENGTH(__source) "
        "THEN NULL ELSE OVERLAY(__source PLACING __replacement FROM __start FOR __length) END"
    )
    return _substitute(
        _parse(template, sqlglot),
        {
            "__source": args[0],
            "__start": args[1],
            "__length": args[2],
            "__replacement": args[3],
        },
        exp,
    )


def _parse_json_path(path, exp, *, allow_append: bool = False):
    if not isinstance(path, exp.Literal) or not path.is_string:
        raise FunctionHandlerError(
            "JSON path must be a string literal for safe conversion."
        )
    raw = str(path.this).strip()
    append = False
    if raw.casefold().startswith("append "):
        if not allow_append:
            raise FunctionHandlerError(
                "The JSON path append modifier is only valid for JSON_MODIFY."
            )
        append = True
        raw = raw[len("append"):].lstrip()

    mode = "lax"
    for candidate in ("lax", "strict"):
        if (
            raw.casefold().startswith(candidate)
            and len(raw) > len(candidate)
            and raw[len(candidate)].isspace()
        ):
            mode = candidate
            raw = raw[len(candidate):].lstrip()
            break
    if not raw.startswith("$"):
        raise FunctionHandlerError(f"Unsupported SQL Server JSON path {raw!r}.")

    parts: list[str] = []
    index = 1
    while index < len(raw):
        if raw[index] == ".":
            index += 1
            if index < len(raw) and raw[index] == '"':
                try:
                    key, index = json.JSONDecoder().raw_decode(raw, index)
                except json.JSONDecodeError as exc:
                    raise FunctionHandlerError(
                        f"Unsupported SQL Server JSON path {raw!r}."
                    ) from exc
                if not isinstance(key, str):
                    raise FunctionHandlerError(
                        f"Unsupported SQL Server JSON path {raw!r}."
                    )
                parts.append(key)
                continue
            end = index
            while end < len(raw) and raw[end] not in ".[":
                end += 1
            if end == index:
                raise FunctionHandlerError(f"Unsupported SQL Server JSON path {raw!r}.")
            key = raw[index:end]
            if any(character.isspace() for character in key):
                raise FunctionHandlerError(f"Unsupported SQL Server JSON path {raw!r}.")
            parts.append(key)
            index = end
        elif raw[index] == "[":
            end = raw.find("]", index + 1)
            if end < 0 or not raw[index + 1:end].isdigit():
                raise FunctionHandlerError(f"Unsupported SQL Server JSON path {raw!r}.")
            parts.append(raw[index + 1:end])
            index = end + 1
        else:
            raise FunctionHandlerError(f"Unsupported SQL Server JSON path {raw!r}.")
    return parts, mode, append


def _json_path_expression(parts: list[str], exp, sqlglot):
    if not parts:
        return _parse("ARRAY[]::TEXT[]", sqlglot)
    return exp.Array(expressions=[exp.Literal.string(part) for part in parts])


def _jsonb_document(expression, exp):
    return exp.Cast(
        this=expression.copy(),
        to=exp.DataType.build("JSONB"),
    )


def _jsonb_value(expression, exp):
    if isinstance(expression, exp.Literal) and expression.is_string:
        return exp.Cast(
            this=expression.copy(),
            to=exp.DataType.build("TEXT"),
        )
    return expression


def _json_value(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError("JSON_VALUE requires JSON text and a path.")
    parts, mode, append = _parse_json_path(args[1], exp)
    if mode == "strict":
        raise FunctionHandlerError(
            "JSON_VALUE strict paths raise errors for missing or non-scalar values; "
            "the current PostgreSQL expression handler supports lax paths only."
        )
    if append:
        raise FunctionHandlerError("JSON_VALUE does not support append paths.")
    template = (
        "CASE WHEN JSONB_TYPEOF(__json #> __path) "
        "IN ('string', 'number', 'boolean') "
        "AND CHAR_LENGTH(__json #>> __path) <= 4000 "
        "THEN __json #>> __path ELSE NULL END"
    )
    path = _json_path_expression(parts, exp, sqlglot)
    return _substitute(
        _parse(template, sqlglot),
        {"__json": _jsonb_document(args[0], exp), "__path": path},
        exp,
    )


def _json_query(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {1, 2}:
        raise FunctionHandlerError(
            "JSON_QUERY requires JSON text and an optional path."
        )
    if len(args) == 1:
        parts, mode, append = [], "lax", False
    else:
        parts, mode, append = _parse_json_path(args[1], exp)
    if mode == "strict":
        raise FunctionHandlerError(
            "JSON_QUERY strict paths raise errors for missing or scalar values; "
            "the current PostgreSQL expression handler supports lax paths only."
        )
    if append:
        raise FunctionHandlerError("JSON_QUERY does not support append paths.")
    path = _json_path_expression(parts, exp, sqlglot)
    template = (
        "CASE WHEN JSONB_TYPEOF(__json #> __path) "
        "IN ('object', 'array') "
        "THEN __json #> __path ELSE NULL::JSONB END"
    )
    return _substitute(
        _parse(template, sqlglot),
        {"__json": _jsonb_document(args[0], exp), "__path": path},
        exp,
    )


def _json_modify(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 3:
        raise FunctionHandlerError(
            "JSON_MODIFY requires JSON text, a path, and a new value."
        )
    parts, mode, append = _parse_json_path(args[1], exp, allow_append=True)
    if mode == "strict":
        raise FunctionHandlerError(
            "JSON_MODIFY strict paths raise when a property is missing; "
            "the current PostgreSQL expression handler supports lax paths only."
        )
    path = _json_path_expression(parts, exp, sqlglot)
    if append:
        if not isinstance(args[2], (exp.Literal, exp.Boolean)):
            raise FunctionHandlerError(
                "JSON_MODIFY append requires a non-NULL literal value to preserve "
                "SQL Server NULL semantics."
            )
        template = (
            "JSONB_SET(__json, "
            "__path || ARRAY[JSONB_ARRAY_LENGTH(__json #> __path)::TEXT], "
            "TO_JSONB(__new_value), TRUE)"
        )
    elif not parts:
        raise FunctionHandlerError(
            "JSON_MODIFY does not support replacing the JSON document root."
        )
    elif isinstance(args[2], exp.Null):
        template = "__json #- __path"
    else:
        template = (
            "CASE WHEN __new_value IS NULL THEN __json #- __path "
            "ELSE JSONB_SET(__json, __path, TO_JSONB(__new_value), TRUE) END"
        )
    return _substitute(
        _parse(template, sqlglot),
        {
            "__json": _jsonb_document(args[0], exp),
            "__path": path,
            "__new_value": _jsonb_value(args[2], exp),
        },
        exp,
    )


def _hashbytes(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2 or not isinstance(args[0], exp.Literal) or not args[0].is_string:
        raise FunctionHandlerError(
            "HASHBYTES requires a literal algorithm name and input value."
        )
    binary_input = args[1]
    if not isinstance(binary_input, (exp.Cast, exp.Convert)):
        raise FunctionHandlerError(
            "HASHBYTES input must be explicitly converted to VARBINARY/BINARY; "
            "SQL Server text encoding is not inferable from the expression IR."
        )
    binary_type = (
        binary_input.args.get("to")
        if isinstance(binary_input, exp.Cast)
        else binary_input.args.get("this")
    )
    if "BINARY" not in str(binary_type).upper():
        raise FunctionHandlerError(
            "HASHBYTES input must be explicitly converted to VARBINARY/BINARY; "
            "SQL Server text encoding is not inferable from the expression IR."
        )
    binary_value = (
        binary_input.args.get("expression")
        if isinstance(binary_input, exp.Convert)
        else binary_input.args.get("this")
    )
    if not isinstance(binary_value, exp.Expression):
        raise FunctionHandlerError("HASHBYTES input has an unsupported conversion shape.")
    raw_algorithms = call.options.get("algorithms")
    if not isinstance(raw_algorithms, dict) or not raw_algorithms:
        raise FunctionHandlerError("HASHBYTES requires algorithms in handler metadata.")
    algorithms = {str(k).upper(): str(v) for k, v in raw_algorithms.items()}
    algorithm = algorithms.get(str(args[0].this).upper())
    if algorithm is None:
        raise FunctionHandlerError(
            f"Unsupported HASHBYTES algorithm {args[0].this!r}."
        )
    target_function = _configured_function_name(call, "target_function")
    return exp.Anonymous(
        this=target_function,
        expressions=[
            exp.Cast(this=binary_value.copy(), to=exp.DataType.build("BYTEA")),
            exp.Literal.string(algorithm),
        ],
    )


_Handler = Callable[[_FunctionCall], object]
_HANDLER_REGISTRY: dict[str, _Handler | str] = {
    "dateadd_handler": _dateadd,
    "switchoffset_handler": _switchoffset,
    "todatetimeoffset_handler": _todatetimeoffset,
    "datediff_handler": _datediff,
    "datediff_big_handler": _datediff,
    "datepart_handler": _datepart,
    "year_conversion": _date_part_integer("YEAR"),
    "month_conversion": _date_part_integer("MONTH"),
    "day_conversion": _date_part_integer("DAY"),
    "convert_handler": _convert,
    "datename_handler": _datename,
    "format_handler": _format,
    "isnumeric_handler": _isnumeric,
    "charindex_handler": _charindex,
    "timefromparts_handler": _timefromparts,
    "eomonth_handler": _eomonth,
    "quotename_handler": _quotename,
    "string_split_handler": _string_split,
    "stuff_handler": _stuff,
    "json_value_handler": _json_value,
    "json_query_handler": _json_query,
    "json_modify_handler": _json_modify,
    "hashbytes_handler": _hashbytes,
    "str_handler": (
        "STR formatting includes SQL Server width, rounding, overflow, and "
        "right-padding rules; no plain cast is equivalent."
    ),
    "isdate_handler": (
        "ISDATE depends on SQL Server language/dateformat and cannot be "
        "represented by a generic PostgreSQL cast."
    ),
    "try_convert_handler": (
        "TRY_CONVERT needs a safe-cast helper that catches PostgreSQL input "
        "errors and depends on target type semantics."
    ),
    "try_cast_handler": (
        "TRY_CAST needs a safe-cast helper that catches PostgreSQL input "
        "errors and depends on target type semantics."
    ),
    "patindex_handler": (
        "PATINDEX wildcard semantics require translating SQL Server patterns "
        "to PostgreSQL regular expressions."
    ),
    "openjson_handler": (
        "OPENJSON is a table-valued function with schema and type-conversion "
        "semantics not represented by this expression IR."
    ),
    "newsequentialid_handler": (
        "NEWSEQUENTIALID is restricted to SQL Server defaults and has no "
        "equivalent sequential PostgreSQL UUID generator."
    ),
}

REGISTERED_HANDLERS = frozenset(_HANDLER_REGISTRY)
IMPLEMENTED_HANDLERS = frozenset(
    name for name, handler in _HANDLER_REGISTRY.items() if callable(handler)
)
