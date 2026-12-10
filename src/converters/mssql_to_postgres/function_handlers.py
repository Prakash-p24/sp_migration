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


def _choose(call: _FunctionCall):
    """Render SQL Server CHOOSE as a configured PostgreSQL CASE expression."""
    args, exp = call.arguments, call.exp
    if len(args) < 2:
        raise FunctionHandlerError(
            "CHOOSE requires an index and at least one choice expression."
        )

    target_kind = str(call.options.get("target_kind", "")).strip().upper()
    if target_kind != "CASE":
        raise FunctionHandlerError(
            "CHOOSE requires target_kind='CASE' in handler metadata."
        )

    index_base = call.options.get("index_base")
    if isinstance(index_base, bool) or not isinstance(index_base, int):
        raise FunctionHandlerError(
            "CHOOSE requires an integer index_base in handler metadata."
        )

    index_type = call.options.get("index_type")
    if not isinstance(index_type, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_ ]*", index_type.strip()
    ):
        raise FunctionHandlerError(
            "CHOOSE requires a valid index_type in handler metadata."
        )

    out_of_range = str(call.options.get("out_of_range", "")).strip().upper()
    if out_of_range != "NULL":
        raise FunctionHandlerError(
            "CHOOSE currently requires out_of_range='NULL' in handler metadata."
        )

    index = exp.Cast(
        this=args[0].copy(),
        to=exp.DataType.build(index_type),
    )
    choices = [
        exp.If(
            this=exp.Literal.number(index_base + offset),
            true=choice.copy(),
        )
        for offset, choice in enumerate(args[1:])
    ]
    return exp.Case(this=index, ifs=choices, default=exp.Null())


def _try_convert(call: _FunctionCall):
    """Use configured input validation before applying a mapped PostgreSQL cast."""
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError(
            "TRY_CONVERT/TRY_CAST currently requires a target type and value; "
            "TRY_CONVERT style arguments need an explicit style mapping."
        )

    options = call.options
    validation_function = options.get("validation_function")
    if not isinstance(validation_function, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_$]*(?:\.[A-Za-z_][A-Za-z0-9_$]*)*",
        validation_function,
    ):
        raise FunctionHandlerError(
            f"{call.source_name} requires validation_function in handler metadata."
        )
    input_type = options.get("validation_input_type")
    if not isinstance(input_type, str) or not input_type.strip():
        raise FunctionHandlerError(
            f"{call.source_name} requires validation_input_type in handler metadata."
        )
    failure_value = str(options.get("failure_value", "")).strip().upper()
    if failure_value != "NULL":
        raise FunctionHandlerError(
            f"{call.source_name} currently requires failure_value='NULL' in handler metadata."
        )

    source_type = args[0].sql()
    datatype_converter = MSSQLDataTypeConverter(call.datatype_mappings)
    target_type, found_mapping = datatype_converter.convert_with_status(source_type)
    if not found_mapping:
        # SQLGlot can canonicalize source aliases before the handler runs.
        # Accept the AST type if it already matches a configured mapping target.
        normalized_type = " ".join(source_type.upper().split())
        configured_targets = {
            " ".join(str(target).upper().split())
            for target in call.datatype_mappings.values()
        }
        if normalized_type not in configured_targets:
            raise FunctionHandlerError(
                f"{call.source_name} target type {source_type!r} has no database type mapping."
            )
        target_type = source_type

    target = exp.DataType.build(target_type, dialect="postgres")
    validation_value = exp.Cast(
        this=args[1].copy(),
        to=exp.DataType.build(input_type, dialect="postgres"),
    )
    validation = exp.Anonymous(
        this=validation_function,
        expressions=[validation_value, exp.Literal.string(target_type)],
    )
    converted = exp.Cast(this=args[1].copy(), to=target)
    return exp.Case(
        ifs=[exp.If(this=validation, true=converted)],
        default=exp.Null(),
    )


def _try_cast(call: _FunctionCall):
    """Translate TRY_CAST with the same configured safe-cast policy as TRY_CONVERT."""
    args, exp = call.arguments, call.exp
    # Once the function name is markerized for handler dispatch, SQLGlot
    # parses `TRY_CAST(value AS type)` as one Alias-shaped argument.
    if len(args) == 1 and isinstance(args[0], exp.Alias):
        alias = args[0].args.get("alias")
        value = args[0].this
        if alias is None or value is None:
            raise FunctionHandlerError("TRY_CAST has an unsupported argument shape.")
        target_type = exp.DataType.build(alias.sql(), dialect="tsql")
        return _try_convert(
            call._replace(arguments=[target_type, value])
        )
    return _try_convert(call)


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


def _isjson(call: _FunctionCall):
    """Translate ISJSON while retaining SQL Server's default object/array rule."""
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {1, 2}:
        raise FunctionHandlerError("ISJSON requires one expression and an optional type constraint.")

    validation_function = _configured_function_name(call, "validation_function")
    input_type = str(call.options.get("input_type") or "").strip()
    json_type = str(call.options.get("json_type") or "").strip()
    if not input_type or not json_type:
        raise FunctionHandlerError(
            "ISJSON requires input_type and json_type in handler metadata."
        )

    accepted_types = call.options.get("default_types")
    if not isinstance(accepted_types, list) or not accepted_types:
        raise FunctionHandlerError("ISJSON requires default_types in handler metadata.")
    accepted_types = [str(item).strip().lower() for item in accepted_types]

    if len(args) == 2:
        constraint = args[1].sql(dialect="tsql").strip().strip("'\"").upper()
        constraint_types = {
            "VALUE": None,
            "ARRAY": ["array"],
            "OBJECT": ["object"],
            "SCALAR": ["string", "number", "boolean", "null"],
        }
        if constraint not in constraint_types:
            raise FunctionHandlerError(
                f"ISJSON type constraint {constraint!r} is unsupported."
            )
        accepted_types = constraint_types[constraint]

    validation = f"{validation_function}(CAST(__value AS TEXT), '{input_type}')"
    branches = ["WHEN __value IS NULL THEN NULL"]
    predicate_value = "TRUE"
    if accepted_types is not None:
        if not all(re.fullmatch(r"[a-z]+", item) for item in accepted_types):
            raise FunctionHandlerError("ISJSON accepted_types contains an invalid JSON type.")
        type_list = ", ".join("'" + item.replace("'", "''") + "'" for item in accepted_types)
        branches.append(f"WHEN NOT {validation} THEN 0")
        predicate_value = (
            f"JSONB_TYPEOF(CAST(__value AS {json_type})) IN ({type_list})"
        )
        branches.append(
            f"WHEN JSONB_TYPEOF(CAST(__value AS {json_type})) "
            f"IN ({type_list}) THEN 1"
        )
    else:
        branches.append(f"WHEN {validation} THEN 1")
    template = "CASE " + " ".join(branches) + " ELSE 0 END"
    converted = _substitute(_parse(template, sqlglot), {"__value": args[0]}, exp)
    predicate_template = (
        f"CASE WHEN __value IS NULL THEN NULL "
        f"WHEN {validation} THEN {predicate_value} ELSE FALSE END"
    )
    predicate = _substitute(
        _parse(predicate_template, sqlglot), {"__value": args[0]}, exp
    )
    converted.meta["mssql_isjson_predicate"] = predicate.sql(dialect="postgres")
    return converted


def _nchar(call: _FunctionCall):
    if len(call.arguments) != 1:
        raise FunctionHandlerError("NCHAR requires exactly one code-point argument.")
    return call.exp.Anonymous(this="CHR", expressions=[call.arguments[0].copy()])


def _space(call: _FunctionCall):
    if len(call.arguments) != 1:
        raise FunctionHandlerError("SPACE requires exactly one length argument.")
    template = "REPEAT(' ', __length)"
    return _substitute(
        _parse(template, call.sqlglot), {"__length": call.arguments[0]}, call.exp
    )


def _atn2(call: _FunctionCall):
    if len(call.arguments) != 2:
        raise FunctionHandlerError("ATN2 requires two numeric arguments.")
    return call.exp.Anonymous(
        this="ATAN2",
        expressions=[argument.copy() for argument in call.arguments],
    )


def _datetrunc(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError("DATETRUNC requires a datepart and a date expression.")
    aliases = call.options.get("datepart_aliases", {})
    if not isinstance(aliases, dict):
        raise FunctionHandlerError("DATETRUNC requires datepart_aliases in handler metadata.")
    raw_unit = str(getattr(args[0], "this", args[0])).strip("'\"[] ").lower()
    units = {str(key).lower(): str(value).lower() for key, value in aliases.items()}
    if raw_unit not in units:
        raise FunctionHandlerError(f"DATETRUNC datepart {raw_unit!r} is unsupported.")
    return exp.Anonymous(
        this="DATE_TRUNC",
        expressions=[exp.Literal.string(units[raw_unit]), args[1].copy()],
    )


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


def _patindex_regex(pattern: str) -> str:
    """Translate a literal SQL Server PATINDEX pattern to PostgreSQL regex.

    A leading `%` is omitted from the regex so REGEXP_INSTR reports the start
    of the matched pattern rather than position 1.
    """
    leading_wildcard = pattern.startswith("%")
    trailing_wildcard = pattern.endswith("%")
    body = pattern
    if leading_wildcard:
        body = body.lstrip("%")
    if trailing_wildcard:
        body = body.rstrip("%")

    translated = []
    index = 0
    while index < len(body):
        char = body[index]
        if char == "%":
            translated.append(".*")
            index += 1
            continue
        if char == "_":
            translated.append(".")
            index += 1
            continue
        if char == "[":
            end = body.find("]", index + 1)
            if end < 0:
                raise FunctionHandlerError(
                    "PATINDEX pattern contains an unterminated character class."
                )
            members = body[index + 1:end]
            if not members or not re.fullmatch(r"\^?[A-Za-z0-9 -]+", members):
                raise FunctionHandlerError(
                    f"PATINDEX character class [{members}] is not supported safely."
                )
            translated.append("[" + members + "]")
            index = end + 1
            continue
        if char == "]":
            raise FunctionHandlerError(
                "PATINDEX pattern contains a closing bracket without an opening bracket."
            )
        translated.append(re.escape(char))
        index += 1

    regex = "".join(translated)
    if not leading_wildcard:
        regex = "^" + regex
    if not trailing_wildcard:
        regex += "$"
    return regex


def _patindex(call: _FunctionCall):
    """Translate SQL Server PATINDEX using the configured PostgreSQL functions."""
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("PATINDEX requires a pattern and an expression.")

    result_type = call.options.get("result_type")
    if not isinstance(result_type, str) or not result_type.strip():
        raise FunctionHandlerError("PATINDEX requires result_type in handler metadata.")

    if isinstance(args[0], exp.Null):
        return exp.Cast(
            this=exp.Null(),
            to=exp.DataType.build(result_type, dialect="postgres"),
        )
    if not isinstance(args[0], exp.Literal) or not args[0].is_string:
        raise FunctionHandlerError(
            "PATINDEX requires a string-literal pattern so SQL Server wildcards "
            "can be translated safely."
        )

    pattern = str(args[0].this)
    if len(pattern) > 8000:
        raise FunctionHandlerError("PATINDEX patterns cannot exceed 8000 characters.")

    substring_function = _configured_function_name(call, "substring_function")
    regex_function = _configured_function_name(call, "regex_function")
    case_insensitive = call.options.get("case_insensitive", False)
    if not isinstance(case_insensitive, bool):
        raise FunctionHandlerError("PATINDEX case_insensitive must be a boolean.")
    regex_flags = call.options.get("regex_flags", "")
    if not isinstance(regex_flags, str):
        raise FunctionHandlerError("PATINDEX regex_flags must be a string.")
    if case_insensitive and "i" not in regex_flags:
        regex_flags += "i"

    leading = pattern.startswith("%")
    trailing = pattern.endswith("%")
    body = pattern.lstrip("%") if leading else pattern
    body = body.rstrip("%") if trailing else body
    is_simple_substring = (
        leading
        and trailing
        and not any(token in body for token in ("%", "_", "[", "]"))
    )
    expression = args[1].copy()

    if is_simple_substring:
        needle = exp.Literal.string(body)
        if case_insensitive:
            expression = exp.Lower(this=expression)
            needle = exp.Lower(this=needle)
        return exp.Anonymous(
            this=substring_function,
            expressions=[expression, needle],
        )

    regex = _patindex_regex(pattern)
    regex_args = [expression, exp.Literal.string(regex)]
    if regex_flags:
        # PostgreSQL REGEXP_INSTR positional arguments before flags are
        # start=1, occurrence=1, endoption=0.
        regex_args.extend([
            exp.Literal.number(1),
            exp.Literal.number(1),
            exp.Literal.number(0),
            exp.Literal.string(regex_flags),
        ])
    return exp.Anonymous(this=regex_function, expressions=regex_args)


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
    path_text = "{" + ",".join(
        part.replace("\\", "\\\\").replace('"', '\\"')
        if re.fullmatch(r"[A-Za-z0-9_]+", part)
        else '"' + part.replace("\\", "\\\\").replace('"', '\\"') + '"'
        for part in parts
    ) + "}"
    template = "__json #>> __path"
    path = exp.Literal.string(path_text)
    return _substitute(
        _parse(template, sqlglot),
        {
            "__json": (
                args[0]
                if getattr(args[0], "meta", {}).get("mssql_jsonb_cached")
                else _jsonb_document(args[0], exp)
            ),
            "__path": path,
        },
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
    "choose_handler": _choose,
    "year_conversion": _date_part_integer("YEAR"),
    "month_conversion": _date_part_integer("MONTH"),
    "day_conversion": _date_part_integer("DAY"),
    "convert_handler": _convert,
    "datename_handler": _datename,
    "format_handler": _format,
    "isnumeric_handler": _isnumeric,
    "isjson_handler": _isjson,
    "nchar_handler": _nchar,
    "space_handler": _space,
    "atn2_handler": _atn2,
    "datetrunc_handler": _datetrunc,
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
    "try_convert_handler": _try_convert,
    "try_cast_handler": _try_cast,
    "patindex_handler": _patindex,
    "newsequentialid_handler": (
        "NEWSEQUENTIALID is restricted to SQL Server defaults and has no "
        "equivalent sequential PostgreSQL UUID generator."
    ),
}

REGISTERED_HANDLERS = frozenset(_HANDLER_REGISTRY)
IMPLEMENTED_HANDLERS = frozenset(
    name for name, handler in _HANDLER_REGISTRY.items() if callable(handler)
)
