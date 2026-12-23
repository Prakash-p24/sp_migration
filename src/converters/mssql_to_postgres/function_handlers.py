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


def identifier_quoting_function(options: dict[str, Any] | None) -> str:
    """Return the configured target function used to quote SQL identifiers."""
    target = (options or {}).get("identifier_quoting_function")
    if not isinstance(target, str) or not re.fullmatch(
        r"[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)*", target.strip()
    ):
        raise FunctionHandlerError(
            "identifier_quoting_function must be configured as a function name."
        )
    return target.strip()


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
    result = handler(
        _FunctionCall(
            source_name,
            arguments,
            exp,
            sqlglot,
            options,
            datatype_mappings or {},
        )
    )
    comments = result.meta.pop("leading_sql_comments", None)
    if comments:
        parent = node.parent
        while parent is not None:
            if isinstance(parent, (exp.Select, exp.Update, exp.Insert, exp.Delete, exp.Merge)):
                parent.add_comments(comments, prepend=True)
                break
            parent = parent.parent
    return result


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


def _error_number(call: _FunctionCall):
    """Translate ERROR_NUMBER using the SQLSTATE/code table loaded from metadata."""
    mappings = call.options.get("error_code_mappings")
    if not isinstance(mappings, list) or not mappings:
        raise FunctionHandlerError(
            "ERROR_NUMBER requires error_code_mappings in database handler metadata."
        )
    cases = []
    seen = set()
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        state = str(mapping.get("sqlstate", "")).upper()
        codes = mapping.get("mssql_codes", [])
        if not re.fullmatch(r"[0-9A-Z]{5}", state) or not isinstance(codes, list):
            continue
        # SQLSTATE can represent multiple SQL Server numbers. The source number
        # is not recoverable uniquely; choose the configured canonical number.
        code = next((item for item in codes if isinstance(item, int) and not isinstance(item, bool)), None)
        if code is None or state in seen:
            continue
        seen.add(state)
        cases.append(f"WHEN '{state}' THEN {code}")
    if not cases:
        raise FunctionHandlerError("No valid error_code_mappings were configured.")
    return _parse("CASE SQLSTATE " + " ".join(cases) + " ELSE NULL END", call.sqlglot)


def _error_message(call: _FunctionCall):
    return _parse("SQLERRM", call.sqlglot)


def _error_context(call: _FunctionCall):
    name = call.options.get("context_variable")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", name):
        raise FunctionHandlerError(
            f"{call.source_name} requires context_variable in handler metadata."
        )
    context = call.exp.Column(this=call.exp.to_identifier(name))
    extraction = call.options.get("extract")
    if extraction == "line_number":
        expression = _parse(
            "CAST(substring(__context FROM 'line ([0-9]+)') AS INTEGER)",
            call.sqlglot,
        )
        return _substitute(expression, {"__context": context}, call.exp)
    if extraction == "procedure_name":
        expression = _parse(
            "substring(__context FROM 'PL/pgSQL function ([^ ]+)')",
            call.sqlglot,
        )
        return _substitute(expression, {"__context": context}, call.exp)
    return context


def _unavailable_error_value(call: _FunctionCall):
    """SQL Server-only caught-error fields become typed NULL on PostgreSQL."""
    data_type = call.options.get("target_type", "integer")
    return call.exp.Cast(this=call.exp.Null(), to=call.exp.DataType.build(data_type))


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
    """Render both PostgreSQL timestamp interpretations for SWITCHOFFSET."""
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError(
            "SWITCHOFFSET requires a datetimeoffset value and an offset in minutes."
        )
    without_zone_template = call.options.get("timestamp_without_time_zone_template")
    with_zone_template = call.options.get("timestamp_with_time_zone_template")
    if not isinstance(without_zone_template, str) or not isinstance(with_zone_template, str):
        raise FunctionHandlerError(
            "SWITCHOFFSET requires timestamp templates in database handler metadata."
        )
    bindings = {"__value": args[0], "__offset": args[1]}
    active = _substitute(_parse(with_zone_template, sqlglot), bindings, exp)
    alternative = _substitute(_parse(without_zone_template, sqlglot), bindings, exp)
    # Keep the explanation next to the expression it describes. Hoisting both
    # interpretations to the SELECT made the active case look detached from
    # the generated expression and could leave confusing comments in procedures.
    active_comment = str(call.options.get("timestamp_with_time_zone_comment", "")).strip()
    alternative_comment = str(
        call.options.get("timestamp_without_time_zone_comment", "")
    ).strip()
    active.meta["switchoffset_comments"] = {
        "active": active_comment,
        "alternative": alternative_comment,
        "alternative_sql": alternative.sql(dialect="postgres"),
    }
    return active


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


def _float_style_expression(value, options: dict[str, Any], exp):
    """Build SQL Server-compatible significant-digit float formatting from metadata."""
    precision = options.get("significant_digits")
    notation = str(options.get("notation", "")).strip().upper()
    exponent_digits = options.get("exponent_digits", 3)
    if (
        isinstance(precision, bool)
        or not isinstance(precision, int)
        or not 1 <= precision <= 17
        or isinstance(exponent_digits, bool)
        or not isinstance(exponent_digits, int)
        or exponent_digits < 1
        or notation not in {"AUTO", "SCIENTIFIC"}
    ):
        raise FunctionHandlerError("FLOAT_STYLE metadata has invalid precision or notation.")

    mask = "FM9" + ("." + "0" * (precision - 1) if precision > 1 else "") + "EEEE"
    rendered = exp.Anonymous(
        this="UPPER",
        expressions=[
            exp.Anonymous(
                this="LTRIM",
                expressions=[
                    exp.Anonymous(
                        this="TO_CHAR",
                        expressions=[value.copy(), exp.Literal.string(mask)],
                    )
                ],
            )
        ],
    )
    exponent = exp.Anonymous(
        this="SPLIT_PART",
        expressions=[rendered.copy(), exp.Literal.string("E"), exp.Literal.number(2)],
    )
    mantissa = exp.Anonymous(
        this="SPLIT_PART",
        expressions=[rendered.copy(), exp.Literal.string("E"), exp.Literal.number(1)],
    )
    exponent_sign = exp.Anonymous(
        this="SUBSTRING",
        expressions=[exponent.copy(), exp.Literal.number(1), exp.Literal.number(1)],
    )
    exponent_value = exp.Anonymous(
        this="SUBSTRING",
        expressions=[exponent.copy(), exp.Literal.number(2)],
    )
    padded_exponent = exp.Anonymous(
        this="LPAD",
        expressions=[
            exponent_value,
            exp.Literal.number(exponent_digits),
            exp.Literal.string("0"),
        ],
    )
    exponent_suffix = exp.Concat(
        this=exp.Literal.string("E"),
        expression=exp.Concat(this=exponent_sign, expression=padded_exponent),
    )
    scientific_value = exp.Concat(this=mantissa, expression=exponent_suffix)
    if notation == "SCIENTIFIC":
        return scientific_value

    minimum = options.get("scientific_min_abs")
    maximum = options.get("scientific_max_abs")
    if (
        isinstance(minimum, bool)
        or not isinstance(minimum, (float, int))
        or isinstance(maximum, bool)
        or not isinstance(maximum, (float, int))
        or minimum <= 0
        or maximum <= minimum
    ):
        raise FunctionHandlerError(
            "FLOAT_STYLE AUTO metadata requires valid scientific_min_abs and "
            "scientific_max_abs values."
        )

    absolute = exp.Anonymous(this="ABS", expressions=[value.copy()])
    use_scientific = exp.Or(
        this=exp.GTE(this=absolute.copy(), expression=exp.Literal.number(maximum)),
        expression=exp.And(
            this=exp.GT(this=absolute.copy(), expression=exp.Literal.number(0)),
            expression=exp.LT(
                this=absolute.copy(), expression=exp.Literal.number(minimum)
            ),
        ),
    )
    decimal_places = exp.Cast(
        this=exp.Sub(
            this=exp.Literal.number(precision - 1),
            expression=exp.Anonymous(
                this="FLOOR",
                expressions=[
                    exp.Anonymous(
                        this="LOG",
                        expressions=[exp.Literal.number(10), absolute.copy()],
                    )
                ],
            ),
        ),
        to=exp.DataType.build("INTEGER", dialect="postgres"),
    )
    rounded = exp.Anonymous(
        this="ROUND",
        expressions=[
            exp.Cast(this=value.copy(), to=exp.DataType.build("NUMERIC")),
            decimal_places,
        ],
    )
    plain_value = exp.Cast(
        this=exp.Anonymous(this="TRIM_SCALE", expressions=[rounded]),
        to=exp.DataType.build("TEXT", dialect="postgres"),
    )
    plain_or_zero = exp.Case(
        ifs=[
            exp.If(
                this=exp.EQ(
                    this=absolute.copy(), expression=exp.Literal.number(0)
                ),
                true=exp.Literal.string("0"),
            )
        ],
        default=plain_value,
    )
    return exp.Case(
        ifs=[exp.If(this=use_scientific, true=scientific_value)],
        default=plain_or_zero,
    )


def _try_convert(call: _FunctionCall):
    """Use configured input validation before applying a mapped PostgreSQL cast."""
    args, exp = call.arguments, call.exp
    if len(args) not in {2, 3}:
        raise FunctionHandlerError(
            "TRY_CONVERT/TRY_CAST requires a target type and value, with an "
            "optional TRY_CONVERT style."
        )

    style = args[2] if len(args) == 3 else None

    options = call.options
    if isinstance(style, exp.Null) or (
        isinstance(style, exp.Literal)
        and style.is_string
        and style.this.upper() == "NULL"
    ):
        return exp.Null()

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

    # Preserve SQL Server aliases such as DATETIMEOFFSET for database mapping
    # lookup; SQLGlot's default dialect may canonicalize them to PG spellings.
    source_type = args[0].sql(dialect="tsql")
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

    # Procedure parameters and local variables carry their declared types. If
    # the source already has the target type, TRY_CONVERT is an identity
    # conversion and needs no validation or cast. Bare columns remain unknown
    # and follow the guarded conversion path below.
    variable_types = options.get("variable_types", {})
    source_type_for_value = None
    if isinstance(variable_types, dict):
        value_name = getattr(args[1], "name", "")
        source_type_for_value = variable_types.get(str(value_name).casefold())
    if source_type_for_value:
        mapped_source_type, source_type_mapped = MSSQLDataTypeConverter(
            call.datatype_mappings
        ).convert_with_status(source_type_for_value)
        if not source_type_mapped:
            mapped_source_type = source_type_for_value
        normalize_type = lambda value: re.sub(
            r"\s+", " ", str(value).strip().upper()
        )
        if normalize_type(mapped_source_type) == normalize_type(target_type):
            # A dynamic style can still be NULL at runtime, in which case
            # SQL Server TRY_CONVERT returns NULL; only optimize literal styles.
            if style is None or (
                isinstance(style, exp.Literal) and style.is_number
            ):
                return args[1].copy()

    target = exp.DataType.build(target_type, dialect="postgres")
    known_text_types = {
        "CHAR", "NCHAR", "VARCHAR", "NVARCHAR", "TEXT", "CHARACTER",
        "CHARACTER VARYING", "STRING",
    }
    source_base_type = (
        re.split(r"\s*\(", str(source_type_for_value).strip().upper(), maxsplit=1)[0]
        if source_type_for_value
        else None
    )
    is_text_literal = isinstance(args[1], exp.Literal) and args[1].is_string
    text_value = (
        args[1].copy()
        if source_base_type in known_text_types or is_text_literal
        else exp.Cast(
            this=args[1].copy(),
            to=exp.DataType.build("TEXT", dialect="postgres"),
        )
    )
    validation_value = text_value.copy()
    if input_type.strip().upper() != "TEXT":
        validation_value = exp.Cast(
            this=validation_value,
            to=exp.DataType.build(input_type, dialect="postgres"),
        )

    if style is not None:
        style_value = (
            str(style.this)
            if isinstance(style, exp.Literal) and style.is_number
            else None
        )
        style_rules = options.get("styles", {})
        target_family = target_type.upper().replace("WITHOUT TIME ZONE", "").strip()
        target_family = {
            "TIMESTAMP WITH TIME ZONE": "TIMESTAMPTZ",
            "TIMESTAMP WITH TIME ZONE ": "TIMESTAMPTZ",
        }.get(target_type.upper(), target_family)
        target_rules = (
            style_rules.get(target_family, {})
            if isinstance(style_rules, dict)
            else {}
        )
        rule = (
            target_rules.get(style_value)
            if isinstance(target_rules, dict) and style_value
            else None
        )
        target_base_type = re.split(r"\s*\(", target_family, maxsplit=1)[0]
        character_targets = {
            "CHAR", "NCHAR", "VARCHAR", "NVARCHAR", "TEXT", "CHARACTER",
            "CHARACTER VARYING", "STRING",
        }
        if target_base_type in character_targets:
            source_variable_types = options.get("source_variable_types", {})
            source_type_for_style = (
                source_variable_types.get(str(getattr(args[1], "name", "")).casefold())
                if isinstance(source_variable_types, dict)
                else None
            ) or source_type_for_value
            source_base = (
                re.split(r"\s*\(", str(source_type_for_style).strip().upper(), maxsplit=1)[0]
                if source_type_for_style
                else ""
            )
            source_families = {
                "DATE": "DATE_TIME", "TIME": "DATE_TIME", "DATETIME": "DATE_TIME",
                "DATETIME2": "DATE_TIME", "SMALLDATETIME": "DATE_TIME",
                "DATETIMEOFFSET": "DATE_TIME", "FLOAT": "FLOAT_REAL",
                "REAL": "FLOAT_REAL", "MONEY": "MONEY", "SMALLMONEY": "MONEY",
                "BINARY": "BINARY", "VARBINARY": "BINARY", "IMAGE": "BINARY",
            }
            source_family = source_families.get(source_base)
            source_style_rules = options.get("source_styles", {})
            family_rules = (
                source_style_rules.get(source_family, {})
                if isinstance(source_style_rules, dict) and source_family
                else {}
            )
            rule = (
                family_rules.get(style_value)
                if isinstance(family_rules, dict) and style_value
                else None
            )
            if not source_family:
                raise FunctionHandlerError(
                    f"{call.source_name} style {style_value!r} with character "
                    "target needs a known source type (date/time, float/real, "
                    "money, or binary)."
                )
        if isinstance(rule, dict):
            translator = str(rule.get("translator", "")).upper()
            if translator == "FLOAT_STYLE":
                predicate = exp.Boolean(this=True)
                converted = exp.Cast(
                    this=_float_style_expression(args[1], rule, exp), to=target
                )
            elif translator != "VALIDATED_CAST":
                raise FunctionHandlerError(
                    f"{call.source_name} style metadata has unsupported translator "
                    f"{translator!r}."
                )
            else:
                input_pattern = rule.get("input_pattern")
                validation_type = rule.get("validation_type")
                cast_type = rule.get("cast_type", target_type)
                if not isinstance(input_pattern, str) or not isinstance(validation_type, str):
                    raise FunctionHandlerError(
                        f"{call.source_name} VALIDATED_CAST metadata requires "
                        "input_pattern and validation_type strings."
                    )
                normalized_value = text_value.copy()
                normalization = rule.get("normalize")
                if normalization is not None:
                    if not isinstance(normalization, dict):
                        raise FunctionHandlerError(
                            f"{call.source_name} style normalize metadata must be an object."
                        )
                    normalize_pattern = normalization.get("pattern")
                    normalize_replacement = normalization.get("replacement")
                    if not isinstance(normalize_pattern, str) or not isinstance(
                        normalize_replacement, str
                    ):
                        raise FunctionHandlerError(
                            f"{call.source_name} style normalization requires pattern "
                            "and replacement strings."
                        )
                    normalized_value = exp.Anonymous(
                        this="REGEXP_REPLACE",
                        expressions=[
                            text_value.copy(),
                            exp.Literal.string(normalize_pattern),
                            exp.Literal.string(normalize_replacement),
                        ],
                    )
                predicate = exp.And(
                    this=exp.RegexpLike(
                        this=text_value.copy(),
                        expression=exp.Literal.string(input_pattern),
                    ),
                    expression=exp.Anonymous(
                        this=validation_function,
                        expressions=[
                            normalized_value.copy(),
                            exp.Literal.string(validation_type),
                        ],
                    ),
                )
                converted = exp.Cast(
                    this=normalized_value,
                    to=exp.DataType.build(str(cast_type), dialect="postgres"),
                )
                if re.sub(r"\s+", " ", str(cast_type).strip().upper()) != re.sub(
                    r"\s+", " ", target_type.strip().upper()
                ):
                    converted = exp.Cast(this=converted, to=target)
        elif not isinstance(rule, str):
            raise FunctionHandlerError(
                f"{call.source_name} style {style.sql()!r} for target "
                f"{target_type} has no configured PostgreSQL style mapping."
            )

        elif rule.startswith("DATE_FORMAT:") or rule.startswith("TIMESTAMP_FORMAT:"):
            # Other documented date styles use PostgreSQL format masks. These
            # parsers are format-aware; source-type-dependent output styles are
            # intentionally not guessed here (see seed metadata comments).
            parser, format_mask = rule.split(":", 1)
            parser_function = "TO_DATE" if parser == "DATE_FORMAT" else "TO_TIMESTAMP"
            parsed = exp.Anonymous(
                this=parser_function,
                expressions=[text_value.copy(), exp.Literal.string(format_mask)],
            )
            predicate = exp.RegexpLike(
                this=text_value.copy(),
                expression=exp.Literal.string(r"^.+$"),
            )
            converted = exp.Cast(this=parsed, to=target)
        elif rule.startswith("TO_CHAR:"):
            format_mask = rule.split(":", 1)[1]
            formatted = exp.Anonymous(
                this="TO_CHAR",
                expressions=[args[1].copy(), exp.Literal.string(format_mask)],
            )
            predicate = exp.Boolean(this=True)
            converted = exp.Cast(this=formatted, to=target)
        elif rule == "XML_DOCUMENT":
            predicate = exp.Anonymous(
                this="XML_IS_WELL_FORMED_DOCUMENT", expressions=[text_value.copy()]
            )
            converted = exp.Cast(
                this=text_value.copy(), to=exp.DataType.build("XML", dialect="postgres")
            )
        elif rule == "BYTEA_TEXT":
            predicate = exp.Boolean(this=True)
            converted = exp.Anonymous(
                this="CONVERT_TO",
                expressions=[text_value.copy(), exp.Literal.string("UTF8")],
            )
        elif rule == "BYTEA_TO_TEXT":
            predicate = exp.Boolean(this=True)
            converted = exp.Anonymous(
                this="CONVERT_FROM",
                expressions=[args[1].copy(), exp.Literal.string("SQL_ASCII")],
            )
        elif rule in {"BYTEA_TO_HEX_PREFIX", "BYTEA_TO_HEX"}:
            encoded = exp.Anonymous(
                this="ENCODE", expressions=[args[1].copy(), exp.Literal.string("hex")]
            )
            predicate = exp.Boolean(this=True)
            converted = (
                exp.Concat(
                    this=exp.Literal.string("0x"), expression=encoded
                )
                if rule == "BYTEA_TO_HEX_PREFIX"
                else encoded
            )
        elif rule in {"BYTEA_HEX_PREFIX", "BYTEA_HEX"}:
            prefix = rule == "BYTEA_HEX_PREFIX"
            pattern = r"^0x(?:[0-9A-Fa-f]{2})*$" if prefix else r"^(?:[0-9A-Fa-f]{2})*$"
            hex_value = (
                exp.Anonymous(
                    this="SUBSTRING",
                    expressions=[text_value.copy(), exp.Literal.number(3)],
                )
                if prefix
                else text_value.copy()
            )
            predicate = exp.RegexpLike(
                this=text_value.copy(), expression=exp.Literal.string(pattern)
            )
            converted = exp.Anonymous(
                this="DECODE",
                expressions=[hex_value, exp.Literal.string("hex")],
            )
        else:
            raise FunctionHandlerError(
                f"{call.source_name} style {style_value} maps to {rule}, which "
                "does not have a PostgreSQL equivalent in this converter."
            )
        if isinstance(predicate, exp.Boolean) and predicate.this is True:
            return converted
        return exp.Case(
            ifs=[
                exp.If(
                    this=predicate,
                    true=converted,
                )
            ],
            default=exp.Null(),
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
    culture = None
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

    custom_date_pattern = _translate_custom_date_format(
        format_key, options.get("date_format_tokens")
    )
    if custom_date_pattern is not None:
        return custom_date_pattern, 1, None

    match = re.fullmatch(r"([A-Za-z])(\d*)", format_key)
    template = templates.get(match.group(1)) if match else None
    if not isinstance(template, dict):
        custom_number_format = _translate_custom_number_format(
            format_key,
            options.get("custom_number_formats"),
            culture,
        )
        if custom_number_format is not None:
            return custom_number_format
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


def _translate_custom_number_format(format_key: str, format_options, culture):
    """Compile common .NET custom numeric masks using seeded culture settings."""
    if not isinstance(format_options, dict):
        return None

    default_options = format_options.get("default", {})
    culture_options = format_options.get("cultures", {})
    if not isinstance(default_options, dict) or not isinstance(culture_options, dict):
        raise FunctionHandlerError("FORMAT custom_number_formats metadata is invalid.")
    selected = default_options
    if culture is not None:
        selected = next(
            (
                value
                for key, value in culture_options.items()
                if str(key).casefold() == culture.casefold()
            ),
            None,
        )
        if not isinstance(selected, dict):
            raise FunctionHandlerError(
                f"FORMAT culture {culture!r} has no custom numeric settings."
            )

    if not re.search(r"[0#]", format_key):
        return None
    if re.search(r"[Ee][+-]?0+", format_key):
        raise FunctionHandlerError(
            f"FORMAT custom scientific mask {format_key!r} has no configured translation."
        )
    if ";" in format_key:
        raise FunctionHandlerError(
            "FORMAT custom numeric masks with separate positive, negative, or zero sections are unsupported."
        )

    max_integer_digits = format_options.get("max_integer_digits", 38)
    group_sizes = selected.get("group_sizes", [3])
    group_token = selected.get("group_token", "G")
    decimal_token = selected.get("decimal_token", "D")
    percent_symbol = selected.get("percent_symbol", "%")
    permille_symbol = selected.get("permille_symbol", "‰")
    if (
        not isinstance(max_integer_digits, int)
        or isinstance(max_integer_digits, bool)
        or max_integer_digits < 1
        or not isinstance(group_sizes, list)
        or not group_sizes
        or any(not isinstance(size, int) or size < 1 for size in group_sizes)
        or not isinstance(group_token, str)
        or not isinstance(decimal_token, str)
        or not isinstance(percent_symbol, str)
        or not isinstance(permille_symbol, str)
    ):
        raise FunctionHandlerError("FORMAT custom numeric settings are invalid.")

    integer_mask: list[str] = []
    fraction_mask: list[str] = []
    prefix_literal: list[str] = []
    suffix_literal: list[str] = []
    in_fraction = False
    saw_placeholder = False
    saw_grouping = False
    multiplier = 1.0
    percent_count = 0
    permille_count = 0
    index = 0

    def append_literal(text: str):
        destination = suffix_literal if saw_placeholder else prefix_literal
        destination.append(text)

    while index < len(format_key):
        char = format_key[index]
        if char in {"'", '"'}:
            quote = char
            index += 1
            literal = []
            while index < len(format_key):
                if format_key[index] == quote:
                    if index + 1 < len(format_key) and format_key[index + 1] == quote:
                        literal.append(quote)
                        index += 2
                        continue
                    break
                literal.append(format_key[index])
                index += 1
            if index >= len(format_key):
                raise FunctionHandlerError(
                    f"FORMAT string {format_key!r} has an unterminated literal."
                )
            append_literal("".join(literal))
            index += 1
            continue
        if char == "\\":
            if index + 1 >= len(format_key):
                raise FunctionHandlerError(
                    f"FORMAT string {format_key!r} ends with an incomplete escape."
                )
            append_literal(format_key[index + 1])
            index += 2
            continue
        if char in {"0", "#"}:
            if in_fraction:
                fraction_mask.append("0" if char == "0" else "9")
            else:
                integer_mask.append(char)
            saw_placeholder = True
            index += 1
            continue
        if char == ".":
            if in_fraction:
                raise FunctionHandlerError(
                    f"FORMAT string {format_key!r} contains more than one decimal point."
                )
            in_fraction = True
            index += 1
            continue
        if char == ",":
            if in_fraction:
                raise FunctionHandlerError(
                    f"FORMAT string {format_key!r} has a comma in its fractional section."
                )
            integer_mask.append(",")
            index += 1
            continue
        if char == "%":
            percent_count += 1
            append_literal(percent_symbol)
            index += 1
            continue
        if char == "‰":
            permille_count += 1
            append_literal(permille_symbol)
            index += 1
            continue
        if char == ";":
            raise FunctionHandlerError(
                "FORMAT custom numeric masks with separate positive, negative, or zero sections are unsupported."
            )
        # Non-specifier characters in a .NET custom numeric mask are literals.
        append_literal(char)
        index += 1

    if not saw_placeholder:
        return None
    if percent_count and permille_count:
        raise FunctionHandlerError(
            "FORMAT masks cannot combine percent and per-mille specifiers."
        )
    if percent_count:
        multiplier *= 100 ** percent_count
    if permille_count:
        multiplier *= 1000 ** permille_count

    scaling_commas = 0
    while integer_mask and integer_mask[-1] == ",":
        integer_mask.pop()
        scaling_commas += 1
    if scaling_commas:
        multiplier /= 1000 ** scaling_commas
    saw_grouping = "," in integer_mask
    integer_placeholders = [char for char in integer_mask if char in {"0", "#"}]
    if not integer_placeholders:
        raise FunctionHandlerError(
            f"FORMAT string {format_key!r} has no integer digit placeholder."
        )
    mandatory_digits = sum(char == "0" for char in integer_placeholders)
    if mandatory_digits > max_integer_digits:
        raise FunctionHandlerError(
            f"FORMAT string {format_key!r} exceeds the configured integer width."
        )

    integer_digits = ["9"] * max_integer_digits
    for position in range(1, mandatory_digits + 1):
        integer_digits[-position] = "0"
    if saw_grouping:
        chunks = []
        end = len(integer_digits)
        group_index = 0
        while end > 0:
            size = group_sizes[min(group_index, len(group_sizes) - 1)]
            start = max(0, end - size)
            chunks.append("".join(integer_digits[start:end]))
            end = start
            group_index += 1
        integer_pattern = group_token.join(reversed(chunks))
    else:
        integer_pattern = "".join(integer_digits)

    pattern = "FM" + integer_pattern
    if fraction_mask:
        pattern += decimal_token + "".join(fraction_mask)

    def quoted_literal(value: str) -> str:
        return '"' + value.replace('"', '""') + '"' if value else ""

    prefix = "".join(prefix_literal)
    suffix = "".join(suffix_literal)
    pattern = quoted_literal(prefix) + pattern + quoted_literal(suffix)
    result_template = {
        "character_translation": selected.get("character_translation")
    }
    if result_template["character_translation"] is None:
        result_template = None
    return pattern, multiplier, result_template


def _translate_custom_date_format(format_key: str, token_mappings) -> str | None:
    """Translate seeded .NET date tokens and preserve custom literal text."""
    if not isinstance(token_mappings, dict) or not token_mappings:
        return None

    output: list[str] = []
    literal: list[str] = []
    has_date_token = False

    def flush_literal():
        if not literal:
            return
        text = "".join(literal)
        # PostgreSQL format models copy punctuation directly; alphabetic text
        # must be quoted so it is not interpreted as another format directive.
        if any(char.isalpha() for char in text):
            output.append('"' + text.replace('"', '""') + '"')
        else:
            output.append(text)
        literal.clear()

    index = 0
    while index < len(format_key):
        char = format_key[index]
        if char == "\\":
            if index + 1 >= len(format_key):
                raise FunctionHandlerError(
                    f"FORMAT string {format_key!r} ends with an incomplete escape."
                )
            literal.append(format_key[index + 1])
            index += 2
            continue

        if char in {"'", '"'}:
            quote = char
            index += 1
            quoted = []
            while index < len(format_key):
                if format_key[index] == quote:
                    if index + 1 < len(format_key) and format_key[index + 1] == quote:
                        quoted.append(quote)
                        index += 2
                        continue
                    break
                quoted.append(format_key[index])
                index += 1
            if index >= len(format_key):
                raise FunctionHandlerError(
                    f"FORMAT string {format_key!r} has an unterminated literal."
                )
            literal.extend(quoted)
            index += 1
            continue

        if char.isalpha():
            end = index + 1
            while end < len(format_key) and format_key[end] == char:
                end += 1
            token = format_key[index:end]
            mapped = token_mappings.get(token)
            if mapped is None:
                if char not in "dDfFgGhHKmMstyz":
                    literal.extend(token)
                    index = end
                    continue
                if has_date_token:
                    raise FunctionHandlerError(
                        f"FORMAT token {token!r} in {format_key!r} has no configured mapping."
                    )
                return None
            if not isinstance(mapped, str) or not mapped:
                raise FunctionHandlerError(
                    f"FORMAT token {token!r} has an invalid configured mapping."
                )
            flush_literal()
            output.append(mapped)
            has_date_token = True
            index = end
            continue

        literal.append(char)
        index += 1

    flush_literal()
    return "".join(output) if has_date_token else None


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
    _validate_format_culture(call)

    value = args[0]
    text_options = call.options.get("text_format_options", {})
    if (
        isinstance(text_options, dict)
        and text_options.get("passthrough") is True
        and _is_text_format_value(value, call.exp, include_literal=True)
    ):
        return value.copy()
    if _is_boolean_format_value(value, call.exp, call.options):
        boolean_formats = call.options.get("boolean_formats", {})
        boolean_format = next(
            (
                mapping
                for key, mapping in boolean_formats.items()
                if str(key).casefold() == format_key.casefold()
            ),
            None,
        ) if isinstance(boolean_formats, dict) else None
        if not isinstance(boolean_format, dict):
            raise FunctionHandlerError(
                f"Boolean FORMAT string {format_key!r} has no configured mapping."
            )
        true_text = boolean_format.get("true")
        false_text = boolean_format.get("false")
        if not isinstance(true_text, str) or not isinstance(false_text, str):
            raise FunctionHandlerError("Boolean FORMAT mapping is invalid.")
        template = (
            "CASE WHEN __value IS NULL THEN NULL WHEN __value THEN __true "
            "ELSE __false END"
        )
        return _substitute(
            _parse(template, call.sqlglot),
            {
                "__value": value,
                "__true": call.exp.Literal.string(true_text),
                "__false": call.exp.Literal.string(false_text),
            },
            call.exp,
        )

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
    character_translation = template.get("character_translation") if template else None
    if character_translation is not None:
        if not isinstance(character_translation, dict):
            raise FunctionHandlerError(
                "FORMAT character_translation must be a mapping."
            )
        source_chars = character_translation.get("from")
        target_chars = character_translation.get("to")
        if (
            not isinstance(source_chars, str)
            or not isinstance(target_chars, str)
            or len(source_chars) != len(target_chars)
        ):
            raise FunctionHandlerError(
                "FORMAT character_translation requires equally sized from/to strings."
            )
        formatted = call.exp.Anonymous(
            this="TRANSLATE",
            expressions=[
                formatted,
                call.exp.Literal.string(source_chars),
                call.exp.Literal.string(target_chars),
            ],
        )
    if template and template.get("lowercase_result"):
        return call.exp.Lower(this=formatted)
    return formatted


def _is_boolean_format_value(value, exp, options) -> bool:
    if isinstance(value, exp.Boolean):
        return True
    if isinstance(value, exp.Cast) and isinstance(value.to, exp.DataType):
        return str(value.to.this).upper() in {"BOOL", "BOOLEAN"}
    variable_types = options.get("variable_types", {})
    if isinstance(value, exp.Column) and isinstance(variable_types, dict):
        source_type = variable_types.get(value.name.casefold(), "")
        return str(source_type).split("(", 1)[0].strip().upper() in {
            "BIT", "BOOL", "BOOLEAN"
        }
    return False


def _is_text_format_value(value, exp, *, include_literal=False) -> bool:
    if include_literal and isinstance(value, exp.Literal) and value.is_string:
        return True
    if not isinstance(value, exp.Cast) or not isinstance(value.to, exp.DataType):
        return False
    type_name = str(value.to.this).upper()
    return type_name in {"TEXT", "VARCHAR", "CHAR", "CHARACTER VARYING"}


def _validate_format_culture(call: _FunctionCall) -> None:
    if len(call.arguments) != 3:
        return
    culture_value = call.arguments[2]
    if not isinstance(culture_value, call.exp.Literal) or not culture_value.is_string:
        raise FunctionHandlerError("FORMAT culture must be a string literal.")
    culture = str(culture_value.this)
    options = call.options
    patterns = options.get("culture_patterns", {})
    templates = options.get("culture_templates", {})
    supported = (
        isinstance(patterns, dict)
        and isinstance(templates, dict)
        and any(str(key).casefold() == culture.casefold() for key in patterns)
        and any(str(key).casefold() == culture.casefold() for key in templates)
    )
    if not supported:
        raise FunctionHandlerError(
            f"FORMAT culture {culture!r} does not have complete PostgreSQL mappings."
        )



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
        f"ELSE {identifier_quoting_function(call.options)}(__identifier) END"
    )
    return _substitute(
        _parse(template, sqlglot),
        {"__identifier": args[0]},
        exp,
    )


def _string_escape(call: _FunctionCall):
    """Escape text as a JSON string fragment, matching STRING_ESCAPE(..., 'json')."""
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError(
            "STRING_ESCAPE requires text and an escape type."
        )
    escape_type = args[1]
    if (
        not isinstance(escape_type, exp.Literal)
        or not escape_type.is_string
        or str(escape_type.this).casefold() != "json"
    ):
        raise FunctionHandlerError(
            "STRING_ESCAPE supports only the literal 'json' escape type."
        )
    serialized = "CAST(TO_JSONB(__text) AS TEXT)"
    template = (
        f"CASE WHEN __text IS NULL THEN NULL ELSE SUBSTRING({serialized} "
        f"FROM 2 FOR CHAR_LENGTH({serialized}) - 2) END"
    )
    return _substitute(
        _parse(template, sqlglot),
        {"__text": args[0]},
        exp,
    )


def _xact_state(call: _FunctionCall):
    """Reject non-guard XACT_STATE() usages instead of silently approximating with 0.

    Pure CATCH rollback guards (IF XACT_STATE() = -1 / <> 0 ROLLBACK) are
    handled structurally at procedure-IR level before expression conversion.
    """
    if call.arguments:
        raise FunctionHandlerError("XACT_STATE does not accept arguments.")
    reason = call.options.get("unsupported_outside_guard_reason")
    if not isinstance(reason, str) or not reason.strip():
        reason = (
            "XACT_STATE() tri-state transaction status cannot be safely "
            "translated outside a pure CATCH rollback guard in PostgreSQL."
        )
    raise FunctionHandlerError(reason)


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


def _dynamic_json_path_expression(path, exp, sqlglot):
    """Convert a runtime SQL Server JSON path into PostgreSQL text[] components.

    This supports the common SQL/JSON path forms `$`, `$.property`,
    `$[index]`, and `$.[\"quoted.property\"]` (without the dot between
    array brackets), including JSON-escaped characters in quoted properties.
    """
    template = r"""ARRAY(
        SELECT COALESCE(
            path_match.parts[1],
            CASE
                WHEN path_match.parts[2] IS NOT NULL
                    THEN ((CHR(34) || path_match.parts[2] || CHR(34))::JSONB #>> ARRAY[]::TEXT[])
                ELSE path_match.parts[3]
            END
        )
        FROM REGEXP_MATCHES(
            SUBSTRING(
                REGEXP_REPLACE(__path::TEXT, '^(lax|strict)[[:space:]]+', '', 'i')
                FROM 2
            ),
            '(?:\.([A-Za-z_][A-Za-z0-9_]*)|\."((?:[^"\\]|\\.)*)"|\[([0-9]+)\])',
            'g'
        ) AS path_match(parts)
    )::TEXT[]"""
    return _substitute(
        _parse(template, sqlglot),
        {"__path": path.copy()},
        exp,
    )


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
    if isinstance(args[1], exp.Literal) and args[1].is_string:
        parts, mode, append = _parse_json_path(args[1], exp)
        path_text = "{" + ",".join(
            part.replace("\\", "\\\\").replace('"', '\\"')
            if re.fullmatch(r"[A-Za-z0-9_]+", part)
            else '"' + part.replace("\\", "\\\\").replace('"', '\\"') + '"'
            for part in parts
        ) + "}"
        path = exp.Literal.string(path_text)
    else:
        mode, append = "lax", False
        path = _dynamic_json_path_expression(args[1], exp, sqlglot)
    if mode == "strict":
        raise FunctionHandlerError(
            "JSON_VALUE strict paths raise errors for missing or non-scalar values; "
            "the current PostgreSQL expression handler supports lax paths only."
        )
    if append:
        raise FunctionHandlerError("JSON_VALUE does not support append paths.")
    template = "__json #>> __path"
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
        path = _json_path_expression(parts, exp, sqlglot)
    elif isinstance(args[1], exp.Literal) and args[1].is_string:
        parts, mode, append = _parse_json_path(args[1], exp)
        path = _json_path_expression(parts, exp, sqlglot)
    else:
        parts, mode, append = None, "lax", False
        path = _dynamic_json_path_expression(args[1], exp, sqlglot)
    if mode == "strict":
        raise FunctionHandlerError(
            "JSON_QUERY strict paths raise errors for missing or scalar values; "
            "the current PostgreSQL expression handler supports lax paths only."
        )
    if append:
        raise FunctionHandlerError("JSON_QUERY does not support append paths.")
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
    if isinstance(args[1], exp.Literal) and args[1].is_string:
        parts, mode, append = _parse_json_path(args[1], exp, allow_append=True)
        path = _json_path_expression(parts, exp, sqlglot)
    else:
        parts, mode, append = None, "lax", False
        path = _dynamic_json_path_expression(args[1], exp, sqlglot)
    if mode == "strict":
        raise FunctionHandlerError(
            "JSON_MODIFY strict paths raise when a property is missing; "
            "the current PostgreSQL expression handler supports lax paths only."
        )
    if append:
        template = (
            "CASE WHEN __new_value IS NULL THEN __json "
            "ELSE JSONB_SET(__json, "
            "__path || ARRAY[JSONB_ARRAY_LENGTH(__json #> __path)::TEXT], "
            "TO_JSONB(__new_value), TRUE) END"
        )
    elif parts == []:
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
    if not isinstance(binary_input, exp.Expression):
        raise FunctionHandlerError("HASHBYTES input has an unsupported conversion shape.")

    binary_value = binary_input
    if isinstance(binary_input, (exp.Cast, exp.Convert)):
        binary_type = (
            binary_input.args.get("to")
            if isinstance(binary_input, exp.Cast)
            else binary_input.args.get("this")
        )
        type_upper = str(binary_type).upper()
        if "BINARY" in type_upper or "BYTEA" in type_upper:
            unwrapped = (
                binary_input.args.get("expression")
                if isinstance(binary_input, exp.Convert)
                else binary_input.args.get("this")
            )
            if not isinstance(unwrapped, exp.Expression):
                raise FunctionHandlerError("HASHBYTES input has an unsupported conversion shape.")
            binary_value = unwrapped

    raw_algorithms = call.options.get("algorithms")
    if not isinstance(raw_algorithms, dict) or not raw_algorithms:
        raise FunctionHandlerError("HASHBYTES requires algorithms in handler metadata.")
    algorithms = {str(k).upper(): str(v) for k, v in raw_algorithms.items()}
    algorithm = algorithms.get(str(args[0].this).upper())
    if algorithm is None:
        raise FunctionHandlerError(
            f"Unsupported HASHBYTES algorithm {args[0].this!r}."
        )

    if isinstance(binary_value, exp.HexString):
        hex_digits = str(binary_value.this)
        if len(hex_digits) % 2:
            hex_digits = "0" + hex_digits
        bytea_expr = exp.Decode(
            this=exp.Literal.string(hex_digits),
            charset=exp.Literal.string("hex"),
        )
    else:
        cast_source = binary_value.copy()
        needs_text_cast = isinstance(binary_value, exp.Literal) and binary_value.is_number
        if isinstance(binary_value, exp.Column):
            source_types = call.options.get("source_variable_types", {})
            variable_types = call.options.get("variable_types", {})
            var_key = str(binary_value.name).casefold()
            declared_type = (
                source_types.get(var_key) if isinstance(source_types, dict) else None
            ) or (variable_types.get(var_key) if isinstance(variable_types, dict) else None)
            base_type = (
                re.split(r"\s*\(", str(declared_type).strip().upper(), maxsplit=1)[0]
                if declared_type
                else ""
            )
            if base_type and base_type not in {
                "BINARY", "VARBINARY", "IMAGE", "BYTEA",
                "CHAR", "NCHAR", "VARCHAR", "NVARCHAR", "TEXT", "NTEXT",
                "CHARACTER", "CHARACTER VARYING",
            }:
                needs_text_cast = True
        if needs_text_cast:
            cast_source = exp.Cast(this=cast_source, to=exp.DataType.build("TEXT"))
        bytea_expr = exp.Cast(this=cast_source, to=exp.DataType.build("BYTEA"))

    target_function = _configured_function_name(call, "target_function")
    return exp.Anonymous(
        this=target_function,
        expressions=[
            bytea_expr,
            exp.Literal.string(algorithm),
        ],
    )


def parse_table_catalog_parts(table_name: str) -> tuple[str, str | None, bool]:
    """Parse a 1-3 part T-SQL table reference into (table_lower, schema_lower, is_temp)."""
    parts = [
        (left or right).strip().strip('"').strip()
        for left, right in re.findall(r"\[([^\]]+)\]|([^\.\[\]]+)", table_name.strip())
        if (left or right).strip()
    ]
    if not parts or len(parts) > 3:
        raise FunctionHandlerError(
            f"Table reference must have 1 to 3 parts, got {table_name!r}."
        )
    schema_name = parts[-2] if len(parts) >= 2 and parts[-2] else None
    raw_table = parts[-1]
    is_temp = raw_table.startswith("#")
    table_lower = raw_table.lstrip("#").replace("'", "''").lower()
    if not table_lower:
        raise FunctionHandlerError(
            f"Table reference cannot be empty, got {table_name!r}."
        )
    schema_lower = schema_name.replace("'", "''").lower() if schema_name else None
    return table_lower, schema_lower, is_temp


def require_catalog_options(
    options: dict[str, Any],
    keys: tuple[str, ...],
    error_cls: type[Exception] = FunctionHandlerError,
) -> dict[str, str]:
    """Validate and extract string catalog metadata options from handler_options."""
    resolved: dict[str, str] = {}
    missing = []
    for key in keys:
        value = options.get(key)
        if not isinstance(value, str) or not value.strip():
            missing.append(key)
        else:
            resolved[key] = value.strip()
    if missing:
        raise error_cls(
            "Identity catalog metadata is missing handler_options: " + ", ".join(missing)
        )
    return resolved


def _require_catalog_list(
    options: dict[str, Any],
    key: str,
    error_cls: type[Exception] = FunctionHandlerError,
) -> list[str]:
    value = options.get(key)
    if not isinstance(value, (list, tuple)) or not value or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise error_cls(f"Identity catalog metadata requires non-empty list {key!r}.")
    return [item.strip() for item in value]


def _catalog_table_ref(schema: str, table: str, alias: str, exp):
    return exp.Table(
        this=exp.to_identifier(table),
        db=exp.to_identifier(schema),
        alias=exp.TableAlias(this=exp.to_identifier(alias)),
    )


def _join_depend_sequence(
    query,
    cfg: dict[str, str],
    options: dict[str, Any],
    exp,
    error_cls: type[Exception],
):
    catalog_schema = cfg["catalog_schema"]
    depend_cfg = require_catalog_options(
        options, ("depend_catalog", "regclass_type", "sequence_relkind"), error_cls
    )
    deptypes = _require_catalog_list(options, "identity_deptypes", error_cls)
    class_regclass = exp.Cast(
        this=exp.Literal.string(f"{catalog_schema}.{cfg['class_catalog']}"),
        to=exp.DataType.build(depend_cfg["regclass_type"], dialect="postgres"),
    )
    return (
        query.join(
            _catalog_table_ref(catalog_schema, depend_cfg["depend_catalog"], "dep", exp),
            on=exp.And(
                this=exp.And(
                    this=exp.And(
                        this=exp.EQ(
                            this=exp.column("refobjid", table="dep"),
                            expression=exp.column("oid", table="tbl"),
                        ),
                        expression=exp.EQ(
                            this=exp.column("refclassid", table="dep"),
                            expression=class_regclass.copy(),
                        ),
                    ),
                    expression=exp.EQ(
                        this=exp.column("classid", table="dep"),
                        expression=class_regclass.copy(),
                    ),
                ),
                expression=exp.In(
                    this=exp.column("deptype", table="dep"),
                    expressions=[exp.Literal.string(item) for item in deptypes],
                ),
            ),
        ).join(
            _catalog_table_ref(catalog_schema, cfg["class_catalog"], "seq", exp),
            on=exp.And(
                this=exp.EQ(
                    this=exp.column("oid", table="seq"),
                    expression=exp.column("objid", table="dep"),
                ),
                expression=exp.EQ(
                    this=exp.column("relkind", table="seq"),
                    expression=exp.Literal.string(depend_cfg["sequence_relkind"]),
                ),
            ),
        ),
        depend_cfg,
    )


def build_catalog_table_filter(
    table_name: str,
    options: dict[str, Any],
    exp,
    *,
    table_alias: str = "tbl",
    ns_alias: str = "tbl_ns",
    dep_alias: str = "dep",
    error_cls: type[Exception] = FunctionHandlerError,
):
    """Build SQLGlot WHERE predicate and ORDER BY terms for resolving a table in catalogs."""
    try:
        table_lower, schema_lower, is_temp = parse_table_catalog_parts(table_name)
    except FunctionHandlerError as exc:
        raise error_cls(str(exc)) from exc

    cfg = require_catalog_options(
        options,
        (
            "catalog_schema",
            "class_catalog",
            "namespace_catalog",
            "primary_identity_deptype",
            "temp_schema_pattern",
        ),
        error_cls,
    )
    relkinds = _require_catalog_list(options, "table_relkinds", error_cls)
    excluded_schemas = _require_catalog_list(options, "excluded_schemas", error_cls)

    relkind_pred = exp.In(
        this=exp.column("relkind", table=table_alias),
        expressions=[exp.Literal.string(item) for item in relkinds],
    )
    relname_pred = exp.EQ(
        this=exp.column("relname", table=table_alias),
        expression=exp.Literal.string(table_lower),
    )
    nsp_col = exp.column("nspname", table=ns_alias)
    order_exprs = []
    if is_temp:
        schema_pred = exp.Like(
            this=nsp_col, expression=exp.Literal.string(cfg["temp_schema_pattern"])
        )
    elif schema_lower:
        schema_pred = exp.EQ(this=nsp_col, expression=exp.Literal.string(schema_lower))
    else:
        schema_pred = exp.And(
            this=exp.Not(
                this=exp.In(
                    this=nsp_col,
                    expressions=[exp.Literal.string(item) for item in excluded_schemas],
                )
            ),
            expression=exp.Not(
                this=exp.Like(
                    this=nsp_col.copy(),
                    expression=exp.Literal.string(cfg["temp_schema_pattern"]),
                )
            ),
        )
        order_exprs.append(
            exp.Ordered(
                this=exp.Paren(
                    this=exp.EQ(this=nsp_col.copy(), expression=exp.CurrentSchema())
                ),
                desc=True,
            )
        )

    order_exprs.extend([
        exp.Ordered(
            this=exp.Paren(
                this=exp.EQ(
                    this=exp.column("deptype", table=dep_alias),
                    expression=exp.Literal.string(cfg["primary_identity_deptype"]),
                )
            ),
            desc=True,
        ),
        exp.column("refobjsubid", table=dep_alias),
    ])
    where_expr = exp.And(
        this=exp.And(this=relkind_pred, expression=relname_pred),
        expression=schema_pred,
    )
    return cfg, where_expr, order_exprs


def build_ident_current_query_ast(
    table_name: str,
    options: dict[str, Any],
    exp,
    *,
    cast_type: str | None = None,
    into_variable: str | None = None,
    error_cls: type[Exception] = FunctionHandlerError,
):
    """Build a SQLGlot AST for IDENT_CURRENT using DB-configured catalog names."""
    cfg, where_expr, order_exprs = build_catalog_table_filter(
        table_name, options, exp, error_cls=error_cls
    )
    seq_cfg = require_catalog_options(options, ("sequences_catalog",), error_cls)
    catalog_schema = cfg["catalog_schema"]

    last_val_col = exp.column("last_value", table="s")
    proj = (
        exp.Cast(
            this=last_val_col,
            to=exp.DataType.build(cast_type, dialect="postgres"),
        )
        if cast_type
        else last_val_col
    )
    query = exp.select(proj).from_(
        _catalog_table_ref(catalog_schema, cfg["class_catalog"], "tbl", exp)
    )
    if into_variable:
        query.set("into", exp.Into(this=exp.Table(this=exp.to_identifier(into_variable))))

    query = query.join(
        _catalog_table_ref(catalog_schema, cfg["namespace_catalog"], "tbl_ns", exp),
        on=exp.EQ(
            this=exp.column("oid", table="tbl_ns"),
            expression=exp.column("relnamespace", table="tbl"),
        ),
    )
    query, _ = _join_depend_sequence(query, cfg, options, exp, error_cls)
    return (
        query.join(
            _catalog_table_ref(catalog_schema, cfg["namespace_catalog"], "seq_ns", exp),
            on=exp.EQ(
                this=exp.column("oid", table="seq_ns"),
                expression=exp.column("relnamespace", table="seq"),
            ),
        )
        .join(
            _catalog_table_ref(catalog_schema, seq_cfg["sequences_catalog"], "s", exp),
            on=exp.And(
                this=exp.EQ(
                    this=exp.column("schemaname", table="s"),
                    expression=exp.column("nspname", table="seq_ns"),
                ),
                expression=exp.EQ(
                    this=exp.column("sequencename", table="s"),
                    expression=exp.column("relname", table="seq"),
                ),
            ),
        )
        .where(where_expr)
        .order_by(*order_exprs)
        .limit(1)
    )


def _guarded_expression_block(
    variable: str,
    expr_sql: str,
    sqlstate: str,
    indent_prefix: str = "",
) -> str:
    return "\n".join(
        indent_prefix + line
        for line in (
            "BEGIN",
            f"    {variable} := {expr_sql};",
            "EXCEPTION",
            f"    WHEN {sqlstate} THEN",
            f"        {variable} := NULL;",
            "END",
        )
    )


def render_identity_assignment(
    assignment: dict[str, Any],
    pad: str,
    exp,
    format_statement: Callable[[str, str], list[str]],
    error_cls: type[Exception],
) -> list[str]:
    """Render identity retrieval assignments using DB mapping metadata and SQLGlot ASTs."""
    kind = assignment.get("kind")
    variable = str(assignment.get("variable") or "").strip()
    options = assignment.get("options") or {}
    if not variable or not isinstance(options, dict):
        raise error_cls("Malformed identity assignment metadata in IR.")

    lines: list[str] = []
    comment_template = options.get("comment_template")
    if kind == "ident_current_null":
        sql = f"{variable} := NULL"
    elif kind == "ident_current_lookup":
        query = build_ident_current_query_ast(
            str(assignment.get("table") or ""),
            options,
            exp,
            into_variable=variable,
            error_cls=error_cls,
        )
        sql = query.sql(dialect="postgres")
        if isinstance(comment_template, str) and comment_template.strip():
            lines.append(
                pad
                + comment_template.format(
                    catalog_schema=options.get("catalog_schema", ""),
                    sequences_catalog=options.get("sequences_catalog", ""),
                ).strip()
            )
    elif kind == "ident_current_static":
        template = options.get("target_template")
        sequence_name = str(assignment.get("sequence_name") or "").strip()
        if not isinstance(template, str) or not sequence_name:
            raise error_cls(
                "IDENT_CURRENT mapping is missing 'target_template' or sequence."
            )
        sql = template.format(variable=variable, sequence_name=sequence_name)
    elif kind == "trigger_aware_identity":
        cfg = require_catalog_options(
            options, ("target_function", "uninitialized_sqlstate"), error_cls
        )
        table = assignment.get("table")
        sqlstate = cfg["uninitialized_sqlstate"]
        target_fn = cfg["target_function"]
        if table and options.get("trigger_catalog") and options.get("sequence_function"):
            cat, where_expr, order_exprs = build_catalog_table_filter(
                str(table), options, exp, error_cls=error_cls
            )
            trg_cfg = require_catalog_options(
                options,
                ("trigger_catalog", "trigger_disabled_flag", "sequence_function", "boolean_type"),
                error_cls,
            )
            mask = int(options.get("trigger_insert_mask", 4))
            catalog_schema = cat["catalog_schema"]
            trg_pred = exp.And(
                this=exp.And(
                    this=where_expr.copy(),
                    expression=exp.Not(this=exp.column("tgisinternal", table="trg")),
                ),
                expression=exp.And(
                    this=exp.NEQ(
                        this=exp.column("tgenabled", table="trg"),
                        expression=exp.Literal.string(trg_cfg["trigger_disabled_flag"]),
                    ),
                    expression=exp.NEQ(
                        this=exp.Paren(
                            this=exp.BitwiseAnd(
                                this=exp.column("tgtype", table="trg"),
                                expression=exp.Literal.number(mask),
                            )
                        ),
                        expression=exp.Literal.number(0),
                    ),
                ),
            )
            trg_query = exp.select(
                exp.Exists(
                    this=exp.select(exp.Literal.number(1))
                    .from_(_catalog_table_ref(catalog_schema, trg_cfg["trigger_catalog"], "trg", exp))
                    .join(
                        _catalog_table_ref(catalog_schema, cat["class_catalog"], "tbl", exp),
                        on=exp.EQ(
                            this=exp.column("oid", table="tbl"),
                            expression=exp.column("tgrelid", table="trg"),
                        ),
                    )
                    .join(
                        _catalog_table_ref(catalog_schema, cat["namespace_catalog"], "tbl_ns", exp),
                        on=exp.EQ(
                            this=exp.column("oid", table="tbl_ns"),
                            expression=exp.column("relnamespace", table="tbl"),
                        ),
                    )
                    .where(trg_pred)
                )
            )
            trg_query.set("into", exp.Into(this=exp.Table(this=exp.to_identifier("_has_insert_trigger"))))

            seq_base = (
                exp.select(
                    exp.Cast(
                        this=exp.column("oid", table="seq"),
                        to=exp.DataType.build(
                            str(options.get("regclass_type") or "REGCLASS"),
                            dialect="postgres",
                        ),
                    )
                )
                .from_(_catalog_table_ref(catalog_schema, cat["class_catalog"], "tbl", exp))
                .join(
                    _catalog_table_ref(catalog_schema, cat["namespace_catalog"], "tbl_ns", exp),
                    on=exp.EQ(
                        this=exp.column("oid", table="tbl_ns"),
                        expression=exp.column("relnamespace", table="tbl"),
                    ),
                )
            )
            seq_query, dep_cfg = _join_depend_sequence(seq_base, cat, options, exp, error_cls)
            seq_query = seq_query.where(where_expr.copy()).order_by(*order_exprs).limit(1)
            seq_query.set("into", exp.Into(this=exp.Table(this=exp.to_identifier("_ident_seq"))))

            guarded_lastval = _guarded_expression_block(
                variable, f"{target_fn}()", sqlstate, indent_prefix="        "
            )
            guarded_currval = _guarded_expression_block(
                variable, f"{trg_cfg['sequence_function']}(_ident_seq)", sqlstate, indent_prefix="            "
            )
            sql = (
                "DECLARE\n"
                f"    _has_insert_trigger {trg_cfg['boolean_type']} := FALSE;\n"
                f"    _ident_seq {dep_cfg['regclass_type']};\n"
                "BEGIN\n"
                f"    {trg_query.sql(dialect='postgres')};\n"
                "    IF _has_insert_trigger THEN\n"
                f"{guarded_lastval};\n"
                "    ELSE\n"
                f"        {seq_query.sql(dialect='postgres')};\n"
                "        IF _ident_seq IS NOT NULL THEN\n"
                f"{guarded_currval};\n"
                "        ELSE\n"
                f"            {variable} := NULL;\n"
                "        END IF;\n"
                "    END IF;\n"
                "END"
            )
        else:
            sql = _guarded_expression_block(variable, f"{target_fn}()", sqlstate)
        if isinstance(comment_template, str) and comment_template.strip():
            lines.append(
                pad
                + comment_template.format(
                    trigger_catalog=options.get("trigger_catalog", ""),
                    target_function=target_fn,
                    sequence_function=options.get("sequence_function", ""),
                ).strip()
            )
    elif kind == "guarded_fallback":
        cfg = require_catalog_options(
            options, ("target_function", "uninitialized_sqlstate"), error_cls
        )
        sql = _guarded_expression_block(
            variable, f"{cfg['target_function']}()", cfg["uninitialized_sqlstate"]
        )
        if isinstance(comment_template, str) and comment_template.strip():
            lines.append(
                pad
                + comment_template.format(
                    identity_name=assignment.get("identity_name") or "",
                    table=assignment.get("table") or "target table",
                    target_function=cfg["target_function"],
                ).strip()
            )
    elif kind == "direct_expression":
        expr_sql = str(assignment.get("expression") or "").strip()
        if not expr_sql:
            raise error_cls("Identity assignment is missing target expression.")
        sql = f"{variable} := {expr_sql}"
    else:
        raise error_cls(f"Unsupported identity assignment kind {kind!r}.")

    lines.extend(format_statement(sql, pad))
    return lines


def _ident_current(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 1:
        raise FunctionHandlerError("IDENT_CURRENT requires one table argument.")
    null_type = call.options.get("null_target_type")
    if not isinstance(null_type, str) or not null_type.strip():
        raise FunctionHandlerError(
            "IDENT_CURRENT requires 'null_target_type' in handler metadata."
        )
    if isinstance(args[0], exp.Null):
        return exp.Cast(
            this=exp.Null(),
            to=exp.DataType.build(null_type.strip(), dialect="postgres"),
        )
    if not isinstance(args[0], exp.Literal) or not args[0].is_string:
        raise FunctionHandlerError(
            "IDENT_CURRENT requires a string literal table name or NULL."
        )
    query = build_ident_current_query_ast(
        str(args[0].this),
        call.options,
        exp,
        cast_type=null_type.strip(),
        error_cls=FunctionHandlerError,
    )
    return exp.Subquery(this=query)


def _identity_value(call: _FunctionCall):
    target_function = _configured_function_name(call, "target_function")
    return call.exp.Anonymous(this=target_function, expressions=[])


_Handler = Callable[[_FunctionCall], object]
_HANDLER_REGISTRY: dict[str, _Handler | str] = {
    "error_number_handler": _error_number,
    "error_message_handler": _error_message,
    "error_context_handler": _error_context,
    "unavailable_error_value_handler": _unavailable_error_value,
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
    "string_escape_handler": _string_escape,
    "xact_state_handler": _xact_state,
    "string_split_handler": _string_split,
    "stuff_handler": _stuff,
    "json_value_handler": _json_value,
    "json_query_handler": _json_query,
    "json_modify_handler": _json_modify,
    "hashbytes_handler": _hashbytes,
    "ident_current_handler": _ident_current,
    "identity_handler": _identity_value,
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
