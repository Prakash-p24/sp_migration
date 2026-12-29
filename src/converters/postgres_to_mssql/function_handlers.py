"""Semantic SQLGlot AST rewrites for PostgreSQL built-in functions targeting MSSQL."""

from __future__ import annotations

import re
from typing import Any, Callable, NamedTuple

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter


class FunctionHandlerError(ValueError):
    """Raised when a PostgreSQL function call cannot be safely mapped to T-SQL."""

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.code = code


class _FunctionCall(NamedTuple):
    source_name: str
    arguments: list[Any]
    exp: Any
    sqlglot: Any
    options: dict[str, Any]
    datatype_converter: PostgreSQLDataTypeConverter
    variable_types: dict[str, str]
    function_result_types: dict[str, str]
    function_aliases: dict[str, str]


def _parse_tsql(template: str, sqlglot):
    return sqlglot.parse_one(template, read="tsql")


def _substitute(template, replacements: dict[str, Any], exp):
    return template.transform(
        lambda item: replacements[item.name].copy()
        if isinstance(item, exp.Column) and item.name in replacements
        else item
    )


def apply_postgres_function_handler(
    node,
    handlers: dict[str, str],
    aliases: dict[str, str],
    sqlglot,
    matched: set[str],
    handler_options: dict[str, dict[str, Any]] | None = None,
    datatype_converter: PostgreSQLDataTypeConverter | None = None,
    variable_types: dict[str, str] | None = None,
    function_result_types: dict[str, str] | None = None,
    function_aliases: dict[str, str] | None = None,
):
    """Rewrite a marked PostgreSQL function call using its registered MSSQL handler."""
    exp = sqlglot.exp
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
            f"No MSSQL function handler is registered for {source_name} ({handler_name!r})."
        )
    if isinstance(handler, str):
        raise FunctionHandlerError(options.get("unsupported_reason") or handler)

    converter = datatype_converter or PostgreSQLDataTypeConverter()
    arguments = [
        argument.transform(
            lambda child: apply_postgres_function_handler(
                child,
                handlers,
                aliases,
                sqlglot,
                matched,
                handler_options,
                converter,
                variable_types,
                function_result_types,
                function_aliases,
            )
        )
        if isinstance(argument, exp.Expression)
        else argument
        for argument in node.expressions
    ]
    return handler(
        _FunctionCall(
            source_name=source_name,
            arguments=arguments,
            exp=exp,
            sqlglot=sqlglot,
            options=options,
            datatype_converter=converter,
            variable_types=variable_types or {},
            function_result_types=function_result_types or {},
            function_aliases=aliases,
        )
    )


def _extract_literal_string(node, exp) -> str | None:
    if isinstance(node, exp.Literal) and node.is_string:
        return str(node.this)
    if isinstance(node, (exp.Var, exp.Identifier)):
        return str(node.this)
    if isinstance(node, exp.Column) and not node.table:
        return str(node.name)
    return None


def _date_trunc(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError("DATE_TRUNC requires unit and date/timestamp arguments.")
    raw_unit = _extract_literal_string(args[0], exp)
    if raw_unit is None:
        raise FunctionHandlerError("DATE_TRUNC requires a literal precision unit for T-SQL DATETRUNC.")
    unit_map = call.options.get("unit_map")
    if not isinstance(unit_map, dict):
        raise FunctionHandlerError("DATE_TRUNC requires unit_map in database handler metadata.")
    unit = unit_map.get(raw_unit.strip().lower())
    if unit is None:
        raise FunctionHandlerError(f"Unsupported PostgreSQL DATE_TRUNC unit {raw_unit!r} for T-SQL.")
    return _substitute(
        _parse_tsql(f"DATETRUNC({unit}, __dt)", sqlglot),
        {"__dt": args[1]},
        exp,
    )


def _date_part(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError(f"{call.source_name} requires field and source arguments.")
    raw_unit = _extract_literal_string(args[0], exp)
    if raw_unit is None:
        raise FunctionHandlerError(f"{call.source_name} requires a literal field name for T-SQL DATEPART.")
    unit_key = raw_unit.strip().lower()
    special_unit_map = call.options.get("special_unit_map", {})
    if not isinstance(special_unit_map, dict):
        raise FunctionHandlerError("DATE_PART special_unit_map must be an object in handler metadata.")
    special_template = special_unit_map.get(unit_key)
    if special_template:
        template_value = special_template
        if isinstance(special_template, dict):
            template_value = special_template.get("value")
            interval_expression = args[1]
            while isinstance(interval_expression, exp.Paren):
                interval_expression = interval_expression.this
            if isinstance(interval_expression, exp.Sub):
                template_value = special_template.get("subtraction", template_value)
        if not isinstance(template_value, str) or not template_value.strip():
            raise FunctionHandlerError(
                f"DATE_PART field {raw_unit!r} has no usable configured T-SQL template."
            )
        substitutions = {"__dt": args[1]}
        if isinstance(special_template, dict) and isinstance(interval_expression, exp.Sub):
            substitutions.update(
                {
                    "__start": interval_expression.expression,
                    "__end": interval_expression.this,
                }
            )
        return _substitute(
            _parse_tsql(template_value, sqlglot),
            substitutions,
            exp,
        )
    unit_map = call.options.get("unit_map")
    if not isinstance(unit_map, dict):
        raise FunctionHandlerError("DATE_PART requires unit_map in database handler metadata.")
    tsql_unit = unit_map.get(unit_key)
    if tsql_unit is None:
        raise FunctionHandlerError(f"Unsupported PostgreSQL date part {raw_unit!r} for T-SQL.")
    return _substitute(
        _parse_tsql(f"DATEPART({tsql_unit}, __dt)", sqlglot),
        {"__dt": args[1]},
        exp,
    )


def _make_date(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 3:
        raise FunctionHandlerError("MAKE_DATE requires year, month, and day arguments.")
    return exp.Anonymous(this="DATEFROMPARTS", expressions=[arg.copy() for arg in args])


def _make_time(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 3:
        raise FunctionHandlerError("MAKE_TIME requires hour, minute, and second arguments.")
    return _substitute(
        _parse_tsql("TIMEFROMPARTS(__h, __m, CAST(__s AS INT), 0, 0)", sqlglot),
        {"__h": args[0], "__m": args[1], "__s": args[2]},
        exp,
    )


def _make_timestamp(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 6:
        raise FunctionHandlerError(
            "MAKE_TIMESTAMP requires year, month, day, hour, minute, and second arguments."
        )
    return _substitute(
        _parse_tsql(
            "DATETIME2FROMPARTS(__y, __mo, __d, __h, __mi, CAST(__s AS INT), 0, 0)",
            sqlglot,
        ),
        {
            "__y": args[0],
            "__mo": args[1],
            "__d": args[2],
            "__h": args[3],
            "__mi": args[4],
            "__s": args[5],
        },
        exp,
    )


def _make_timestamptz(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {6, 7}:
        raise FunctionHandlerError(
            "MAKE_TIMESTAMPTZ requires year, month, day, hour, minute, second, and optional timezone."
        )
    return _substitute(
        _parse_tsql(
            "CAST(DATETIME2FROMPARTS(__y, __mo, __d, __h, __mi, CAST(__s AS INT), 0, 0) AS DATETIMEOFFSET)",
            sqlglot,
        ),
        {
            "__y": args[0],
            "__mo": args[1],
            "__d": args[2],
            "__h": args[3],
            "__mi": args[4],
            "__s": args[5],
        },
        exp,
    )


def _translate_pg_datetime_format_to_dotnet(
    pg_format: str, token_mappings: list[dict[str, Any]]
) -> str:
    mappings = [
        mapping
        for mapping in token_mappings
        if mapping["transform_type"].upper() in {"FORMAT", "UNSUPPORTED"}
    ]
    result = []
    index = 0
    while index < len(pg_format):
        if pg_format[index] == '"':
            literal = []
            index += 1
            while index < len(pg_format):
                if pg_format[index] == '"':
                    if index + 1 < len(pg_format) and pg_format[index + 1] == '"':
                        literal.append('"')
                        index += 2
                        continue
                    index += 1
                    break
                literal.append(pg_format[index])
                index += 1
            else:
                raise FunctionHandlerError("TO_CHAR format contains an unterminated quoted literal.")
            result.append("'" + "".join(literal).replace("'", "\\'") + "'")
            continue
        matched = False
        for mapping in sorted(
            mappings,
            key=lambda item: (-len(item["source_token"]), -item["priority"]),
        ):
            source_token = mapping["source_token"]
            if pg_format.startswith(source_token, index):
                if not mapping["is_active"]:
                    raise FunctionHandlerError(
                        f"TO_CHAR format token {source_token!r} has no active database mapping.",
                        code="FORMAT_SEMANTICS_UNRESOLVED",
                    )
                if mapping["transform_type"].upper() == "UNSUPPORTED":
                    raise FunctionHandlerError(
                        str(mapping.get("unsupported_reason") or f"TO_CHAR token {source_token!r} is unsupported."),
                        code="FORMAT_SEMANTICS_UNRESOLVED",
                    )
                result.append(mapping["target_token"])
                index += len(source_token)
                matched = True
                break
        if not matched:
            if pg_format[index].isalpha():
                raise FunctionHandlerError(
                    f"TO_CHAR format token at {pg_format[index:]!r} has no active database mapping.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            result.append(pg_format[index])
            index += 1
    return "".join(result)


def _has_unquoted_format_token(pattern: str, tokens: list[str]) -> bool:
    index = 0
    while index < len(pattern):
        if pattern[index] == '"':
            index += 1
            while index < len(pattern):
                if pattern[index] == '"':
                    if index + 1 < len(pattern) and pattern[index + 1] == '"':
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if any(token and pattern.startswith(token, index) for token in tokens):
            return True
        index += 1
    return False


def _quote_dotnet_numeric_literal(value: str) -> str:
    """Quote a literal for a .NET custom numeric format string."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _category_for_data_type(data_type: str, categories: Any) -> str | None:
    if not isinstance(categories, dict) or not categories:
        return None
    normalized = re.sub(r"\s+", " ", str(data_type or "").strip().upper())
    normalized = re.sub(r"\s*\([^)]*\)", "", normalized)
    for category, names in categories.items():
        if isinstance(names, (list, tuple, set)) and normalized in {
            str(name).strip().upper() for name in names
        }:
            return str(category).strip().casefold()
    return "other" if normalized else None


def _infer_to_char_input_type(call: _FunctionCall, node) -> tuple[str | None, str]:
    """Return (category, evidence status) without consulting column names."""
    exp = call.exp
    categories = call.options.get("type_category_mappings", {})
    if not isinstance(categories, dict):
        categories = {}

    # Explicit casts/converts override the type of their input expression.
    type_node = node.args.get("to") if isinstance(node, exp.Expression) else None
    if isinstance(type_node, exp.Expression):
        category = _category_for_data_type(type_node.sql(dialect="postgres"), categories)
        return category, "known"

    if isinstance(node, exp.Interval):
        return _category_for_data_type("INTERVAL", categories), "known"
    if isinstance(node, exp.Literal):
        return (
            _category_for_data_type("TEXT" if node.is_string else "NUMERIC", categories),
            "known",
        )

    variable_type_map = {
        str(name).strip().lstrip("@").casefold(): str(data_type)
        for name, data_type in call.variable_types.items()
    }
    parameter_name = None
    if isinstance(node, exp.Parameter):
        parameter_name = str(node.this or "").strip().lstrip("@").casefold()
    elif isinstance(node, exp.Column) and not node.table:
        parameter_name = node.name.casefold()
    if parameter_name in variable_type_map:
        return _category_for_data_type(variable_type_map[parameter_name], categories), "known"

    ast_type_categories = call.options.get("ast_type_categories", {})
    if isinstance(ast_type_categories, dict):
        ast_category = ast_type_categories.get(type(node).__name__)
        if isinstance(ast_category, str) and ast_category:
            return ast_category.casefold(), "known"

    if isinstance(node, exp.Anonymous):
        raw_function_name = str(node.this or "").strip().upper()
        function_name = call.function_aliases.get(raw_function_name, raw_function_name).removesuffix("()")
        result_type = call.function_result_types.get(function_name)
        if result_type:
            return _category_for_data_type(result_type, categories), "known"

    if isinstance(node, exp.Paren):
        return _infer_to_char_input_type(call, node.this)

    numeric_category = str(call.options.get("numeric_category", "numeric")).casefold()
    date_categories = call.options.get(
        "date_time_categories", ["date", "time", "timestamp", "datetime"]
    )
    date_categories = {
        str(category).casefold() for category in date_categories
    } if isinstance(date_categories, (list, tuple, set)) else set()
    if type(node).__name__ in {"Add", "Sub", "Mul", "Div", "Mod"}:
        left, left_status = _infer_to_char_input_type(call, node.this)
        right, right_status = _infer_to_char_input_type(call, node.expression)
        if left_status == "conflict" or right_status == "conflict":
            return None, "conflict"
        if left is None or right is None:
            return None, "unknown"
        if left == right == numeric_category:
            return numeric_category, "known"
        if type(node).__name__ == "Sub" and left in date_categories and right in date_categories:
            return "interval", "known"
        if type(node).__name__ in {"Add", "Sub"}:
            if left in date_categories and right == "interval":
                return left, "known"
            if type(node).__name__ == "Add" and right in date_categories and left == "interval":
                return right, "known"
        return None, "conflict"

    child_categories = []
    for child in node.iter_expressions() if isinstance(node, exp.Expression) else ():
        category, status = _infer_to_char_input_type(call, child)
        if status == "conflict":
            return None, "conflict"
        if category is not None:
            child_categories.append(category)
    if child_categories and len(set(child_categories)) == 1:
        return child_categories[0], "known"
    if len(set(child_categories)) > 1:
        return None, "conflict"
    return None, "unknown"


def _format_model_categories(pattern: str, options: dict[str, Any]) -> set[str]:
    """Tokenize a mask without interpreting it as a value type."""
    token_groups = []
    for option_name, default_category in (
        ("numeric_format_token_mappings", "numeric"),
        ("format_token_mappings", "date_time"),
    ):
        raw = options.get(option_name, [])
        if not isinstance(raw, list):
            continue
        token_groups.extend(
            (
                mapping.get("source_token"),
                mapping.get("priority", 0),
                mapping.get("category", default_category),
                mapping.get("format_role"),
                mapping.get("category_priority", 100),
                mapping.get("is_active") is not False,
                mapping.get("target_token"),
                mapping.get("transform_type"),
            )
            for mapping in raw
            if isinstance(mapping, dict)
            and isinstance(mapping.get("source_token"), str)
            and mapping.get("source_token")
        )

    category_scores: dict[str, int] = {}
    index = 0
    while index < len(pattern):
        if pattern[index] == '"':
            index += 1
            while index < len(pattern):
                if pattern[index] == '"':
                    if index + 1 < len(pattern) and pattern[index + 1] == '"':
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        matches = [item for item in token_groups if item[5] and pattern.startswith(item[0], index)]
        if not matches:
            index += 1
            continue
        longest = max(len(item[0]) for item in matches)
        for token, _, category, role, priority, _, target, transform_type in matches:
            if (
                len(token) == longest
                and isinstance(category, str)
                and category
                and role != "modifier"
                and (target or str(transform_type).upper() != "FORMAT")
            ):
                try:
                    score = int(priority)
                except (TypeError, ValueError):
                    score = 0
                category = category.casefold()
                category_scores[category] = max(category_scores.get(category, score), score)
        index += longest
    if not category_scores:
        return set()
    strongest = max(category_scores.values())
    return {
        category for category, score in category_scores.items()
        if score == strongest
    }


def _to_char(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError("TO_CHAR requires a value and a format pattern.")
    if isinstance(args[0], exp.Interval):
        raise FunctionHandlerError(
            "TO_CHAR interval formatting is unsupported because SQL Server has no interval value type; "
            "the interval fields and output pattern need an explicit conversion rule.",
            code="FORMAT_SEMANTICS_UNRESOLVED",
        )
    fmt_str = _extract_literal_string(args[1], exp)
    if fmt_str is None:
        raise FunctionHandlerError(
            "TO_CHAR requires a literal format pattern to apply database token mappings."
        )
    normalized = " ".join(fmt_str.strip().split())
    raw_mappings = call.options.get("format_token_mappings")
    if not isinstance(raw_mappings, list):
        raise FunctionHandlerError(
            "TO_CHAR requires format_token_mappings in database handler metadata."
        )
    token_mappings = []
    for mapping in raw_mappings:
        if not isinstance(mapping, dict):
            raise FunctionHandlerError("TO_CHAR format token mappings must be objects.")
        source_token = mapping.get("source_token")
        target_token = mapping.get("target_token")
        transform_type = mapping.get("transform_type")
        priority = mapping.get("priority")
        active = mapping.get("is_active")
        if (
            not isinstance(source_token, str)
            or not source_token
            or not isinstance(target_token, str)
            or not isinstance(transform_type, str)
            or transform_type.upper() not in {"DATENAME", "FORMAT", "UNSUPPORTED"}
            or not isinstance(priority, int)
            or not isinstance(active, bool)
        ):
            raise FunctionHandlerError("TO_CHAR has an invalid database format token mapping.")
        token_mappings.append(
            {
                "source_token": source_token,
                "target_token": target_token,
                "transform_type": transform_type.upper(),
                "priority": priority,
                "is_active": active,
                "unsupported_reason": mapping.get("unsupported_reason"),
            }
        )
    token_mappings.sort(key=lambda mapping: (-len(mapping["source_token"]), -mapping["priority"]))
    numeric_rules = call.options.get("numeric_format_token_mappings", [])
    if not isinstance(numeric_rules, list):
        raise FunctionHandlerError("TO_CHAR numeric format mappings must be a list.")
    if any(not isinstance(rule, dict) for rule in numeric_rules):
        raise FunctionHandlerError(
            "TO_CHAR numeric format mappings must be objects.",
            code="FORMAT_SEMANTICS_UNRESOLVED",
        )
    for rule in numeric_rules:
        if (
            not isinstance(rule.get("source_token"), str)
            or not rule["source_token"]
            or not isinstance(rule.get("target_token"), str)
            or not isinstance(rule.get("transform_type"), str)
            or not isinstance(rule.get("priority"), int)
            or not isinstance(rule.get("is_active"), bool)
        ):
            raise FunctionHandlerError(
                "TO_CHAR numeric format mapping is invalid.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )
    detector_tokens = call.options.get("numeric_format_detect_tokens", [])
    if not isinstance(detector_tokens, list) or not all(isinstance(item, str) for item in detector_tokens):
        raise FunctionHandlerError("TO_CHAR numeric format detection metadata is invalid.")
    model_categories = _format_model_categories(fmt_str, call.options)
    has_numeric_placeholders = bool(
        detector_tokens and _has_unquoted_format_token(fmt_str, detector_tokens)
    )
    if has_numeric_placeholders:
        model_categories.discard("date_time")
        model_categories.add(str(call.options.get("numeric_category", "numeric")).casefold())

    inferred_category, evidence_status = _infer_to_char_input_type(call, args[0])
    if evidence_status == "conflict":
        raise FunctionHandlerError(
            "TO_CHAR input expression contains conflicting type evidence.",
            code="FORMAT_SEMANTICS_UNRESOLVED",
        )
    datetime_categories = call.options.get(
        "date_time_categories", ["date", "time", "timestamp", "datetime"]
    )
    datetime_categories = {
        str(category).casefold() for category in datetime_categories
    } if isinstance(datetime_categories, (list, tuple, set)) else set()
    if inferred_category is None:
        if evidence_status == "known":
            raise FunctionHandlerError(
                "TO_CHAR input type is known but its category is missing from database metadata.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )
        if len(model_categories) == 1:
            selected_category = next(iter(model_categories))
        else:
            raise FunctionHandlerError(
                "TO_CHAR input type is unavailable and the format model does not identify one unambiguous type category.",
                code="TYPE_INFORMATION_MISSING",
            )
    else:
        selected_category = inferred_category
        compatible = (
            selected_category == str(call.options.get("numeric_category", "numeric")).casefold()
            and selected_category in model_categories
        ) or (selected_category in datetime_categories and bool(model_categories & {"date_time", *datetime_categories}))
        if selected_category == "interval":
            raise FunctionHandlerError(
                "TO_CHAR interval formatting needs an explicit interval conversion rule.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )
        if selected_category == "other" or not compatible:
            raise FunctionHandlerError(
                f"TO_CHAR input type category {selected_category!r} is not resolved by this format model.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )

    numeric_category = str(call.options.get("numeric_category", "numeric")).casefold()
    if selected_category == numeric_category:
        if not numeric_rules:
            raise FunctionHandlerError(
                "TO_CHAR numeric format mappings are not configured.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )
        dotnet_parts = []
        overflow_parts = []
        index = 0
        currency_format = None
        scientific_format = None
        numeric_sections = None
        fill_mode = False
        blank_zero = False
        integer_slots = 0
        output_width = 0
        in_fraction = False
        fraction_parts = []
        scale_pending = False
        scale_digits = 0
        scale_invalid = False
        ordinal_rule = None
        locale_sensitive = False
        sign_rule = None
        sign_marker = "__PG_NUMERIC_SIGN__"
        sign_brackets = False
        roman_rule = None
        scientific_compatible = True
        ordered_rules = sorted(
            numeric_rules,
            key=lambda item: (-len(str(item.get("source_token", ""))), -int(item.get("priority", 0))),
        )
        while index < len(fmt_str):
            if scientific_format is not None:
                raise FunctionHandlerError(
                    "TO_CHAR EEEE must be the final format token.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            if fmt_str[index] == '"':
                scientific_compatible = False
                literal = []
                index += 1
                while index < len(fmt_str):
                    if fmt_str[index] == '"':
                        if index + 1 < len(fmt_str) and fmt_str[index + 1] == '"':
                            literal.append('"')
                            index += 2
                            continue
                        index += 1
                        break
                    literal.append(fmt_str[index])
                    index += 1
                else:
                    raise FunctionHandlerError("TO_CHAR format contains an unterminated quoted literal.")
                literal_text = "".join(literal)
                dotnet_parts.append(
                    _quote_dotnet_numeric_literal(literal_text)
                )
                overflow_parts.append(literal_text)
                output_width += len(literal_text)
                continue
            matched = False
            for rule in ordered_rules:
                source_token = rule.get("source_token")
                if not isinstance(source_token, str) or not source_token:
                    continue
                if fmt_str.startswith(source_token, index):
                    if rule.get("is_active") is not True:
                        raise FunctionHandlerError(
                            f"TO_CHAR numeric token {source_token!r} has no active database mapping.",
                            code="FORMAT_SEMANTICS_UNRESOLVED",
                        )
                    if rule.get("transform_type") == "UNSUPPORTED":
                        raise FunctionHandlerError(
                            str(rule.get("unsupported_reason") or f"TO_CHAR numeric token {source_token!r} is unsupported."),
                            code="FORMAT_SEMANTICS_UNRESOLVED",
                        )
                    transform_type = str(rule.get("transform_type", "FORMAT")).upper()
                    semantic = str(rule.get("numeric_role", "")).casefold()
                    target_token = rule.get("target_token")
                    if scale_pending and not (
                        semantic in {"optional_digit", "required_digit", "ordinal_suffix", "ordinal"}
                        or target_token in {"#", "0"}
                    ):
                        scale_invalid = True
                    if (
                        semantic in {"fill_mode", "fill"}
                        or transform_type == "FILL_MODE"
                        or (transform_type == "FORMAT" and target_token == "")
                    ):
                        # FM may follow a quoted prefix (for example a currency
                        # symbol) while still preceding the numeric field.
                        # It cannot be repeated or introduced after numeric
                        # placeholders/separators have started.
                        if fill_mode or integer_slots or in_fraction or scale_pending:
                            raise FunctionHandlerError(
                                "TO_CHAR numeric fill mode must appear once at the start of the model.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        fill_mode = True
                        index += len(source_token)
                        matched = True
                        break
                    if semantic == "roman" or transform_type == "ROMAN":
                        scientific_compatible = False
                        if roman_rule is not None:
                            raise FunctionHandlerError(
                                "TO_CHAR numeric mask contains more than one Roman numeral token.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        roman_rule = rule
                        index += len(source_token)
                        matched = True
                        break
                    if semantic in {"blank_zero", "blank_if_zero"} or transform_type == "BLANK_ZERO":
                        scientific_compatible = False
                        blank_zero = True
                        index += len(source_token)
                        matched = True
                        break
                    if semantic in {"scale", "decimal_shift"} or transform_type == "SCALE":
                        scientific_compatible = False
                        if scale_pending:
                            raise FunctionHandlerError(
                                "TO_CHAR numeric mask contains more than one scale token.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        scale_pending = True
                        index += len(source_token)
                        matched = True
                        break
                    if semantic in {"ordinal_suffix", "ordinal"} or transform_type == "ORDINAL":
                        scientific_compatible = False
                        if ordinal_rule is not None:
                            raise FunctionHandlerError(
                                "TO_CHAR numeric mask contains more than one ordinal suffix.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        ordinal_rule = rule
                        index += len(source_token)
                        matched = True
                        break
                    if (
                        (semantic.startswith("sign") and semantic != "sign_brackets")
                        or transform_type in {"SIGN", "SIGN_BRACKETS"}
                    ):
                        scientific_compatible = False
                        if sign_rule is not None:
                            raise FunctionHandlerError(
                                "TO_CHAR numeric mask contains more than one sign token.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        sign_rule = rule
                        sign_brackets = transform_type == "SIGN_BRACKETS"
                        dotnet_parts.append(_quote_dotnet_numeric_literal(sign_marker))
                        output_width += 1
                        index += len(source_token)
                        matched = True
                        break
                    if semantic == "locale_currency" or transform_type == "LOCALE_CURRENCY":
                        scientific_compatible = False
                        culture = call.options.get("numeric_culture") or call.options.get("culture_context")
                        context_symbol = None
                        if isinstance(culture, dict):
                            context_symbol = culture.get("currency_symbol")
                            culture = culture.get("culture")
                        symbol = rule.get("literal") or context_symbol
                        symbols = call.options.get("currency_symbols", {})
                        if symbol is None and isinstance(symbols, dict) and isinstance(culture, str):
                            symbol = next(
                                (value for key, value in symbols.items() if str(key).casefold() == culture.casefold()),
                                None,
                            )
                        if not isinstance(culture, str) or not culture.strip() or not isinstance(symbol, str):
                            raise FunctionHandlerError(
                                "TO_CHAR L token needs a configured source culture and currency symbol.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        dotnet_parts.append(_quote_dotnet_numeric_literal(symbol))
                        overflow_parts.append(symbol)
                        output_width += len(symbol)
                        index += len(source_token)
                        matched = True
                        break
                    if semantic == "iso_currency" or transform_type == "ISO_CURRENCY":
                        scientific_compatible = False
                        culture = call.options.get("numeric_culture") or call.options.get("culture_context")
                        context_code = None
                        if isinstance(culture, dict):
                            context_code = culture.get("currency_code")
                            culture = culture.get("culture")
                        code = rule.get("literal") or context_code
                        codes = call.options.get("currency_codes", {})
                        if code is None and isinstance(codes, dict) and isinstance(culture, str):
                            code = next(
                                (value for key, value in codes.items() if str(key).casefold() == culture.casefold()),
                                None,
                            )
                        if not isinstance(code, str) or not code:
                            raise FunctionHandlerError(
                                "TO_CHAR C token needs a configured ISO currency code.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        dotnet_parts.append(_quote_dotnet_numeric_literal(code))
                        overflow_parts.append(code)
                        output_width += len(code)
                        index += len(source_token)
                        matched = True
                        break
                    if transform_type == "CURRENCY":
                        scientific_compatible = False
                        if currency_format is not None:
                            raise FunctionHandlerError(
                                "TO_CHAR numeric mask contains more than one currency token.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        currency_format = rule.get("target_token")
                        index += len(source_token)
                        matched = True
                        break
                    if transform_type == "SCIENTIFIC":
                        if scientific_format is not None:
                            raise FunctionHandlerError(
                                "TO_CHAR numeric mask contains more than one exponent token.",
                                code="FORMAT_SEMANTICS_UNRESOLVED",
                            )
                        scientific_format = rule.get("target_token")
                        index += len(source_token)
                        matched = True
                        break
                    if transform_type == "SECTIONS":
                        scientific_compatible = False
                        numeric_sections = rule.get("sections")
                        index += len(source_token)
                        matched = True
                        break
                    target_token = rule.get("target_token")
                    if not isinstance(target_token, str):
                        raise FunctionHandlerError("TO_CHAR numeric format mapping is invalid.")
                    dotnet_parts.append(target_token)
                    if semantic in {"optional_digit", "required_digit"}:
                        output_width += 1
                        overflow_parts.append("#")
                        if not in_fraction:
                            integer_slots += 1
                        if scale_pending:
                            scale_digits += 1
                        if in_fraction:
                            fraction_parts.append(target_token)
                    elif target_token in {"#", "0"}:
                        # Compatibility with existing database configurations
                        # that predate numeric_role metadata.
                        output_width += 1
                        overflow_parts.append("#")
                        if not in_fraction:
                            integer_slots += 1
                        if scale_pending:
                            scale_digits += 1
                        if in_fraction:
                            fraction_parts.append(target_token)
                    elif semantic in {"decimal_separator", "group_separator"}:
                        locale_sensitive = True
                        if semantic != "decimal_separator":
                            scientific_compatible = False
                        output_width += 1
                        overflow_parts.append(target_token)
                        if semantic == "decimal_separator" or target_token == ".":
                            in_fraction = True
                    elif target_token == ".":
                        output_width += 1
                        overflow_parts.append(target_token)
                        in_fraction = True
                    else:
                        scientific_compatible = False
                        output_width += len(source_token)
                        overflow_parts.append(target_token)
                    index += len(source_token)
                    matched = True
                    break
            if matched:
                continue
            if fmt_str[index].isalpha():
                raise FunctionHandlerError(
                    f"TO_CHAR numeric token at {fmt_str[index:]!r} has no active database mapping.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            char = fmt_str[index]
            if scale_pending:
                scale_invalid = True
            if char != ".":
                scientific_compatible = False
            if char == ".":
                # PostgreSQL's literal radix mark is a literal, unlike D,
                # which follows lc_numeric. Quote it so FORMAT culture cannot
                # silently change the output character.
                dotnet_parts.append("'.'")
                in_fraction = True
            elif char == ",":
                dotnet_parts.append("','")
            else:
                dotnet_parts.append(char)
            overflow_parts.append(char)
            output_width += 1
            index += 1
        dotnet_fmt = "".join(dotnet_parts)
        if not fill_mode and sign_rule is None and numeric_sections is None:
            # PostgreSQL reserves one output column for an implicit sign.
            output_width += 1
        if scale_pending and not scale_digits:
            raise FunctionHandlerError(
                "TO_CHAR V token must be followed by at least one digit placeholder.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )
        if scale_invalid:
            raise FunctionHandlerError(
                "TO_CHAR V cannot be combined with separators or non-digit patterns.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )
        if roman_rule is not None:
            roman_token = str(roman_rule.get("source_token", ""))
            fill_tokens = [
                str(rule.get("source_token"))
                for rule in numeric_rules
                if isinstance(rule, dict)
                and (
                    str(rule.get("numeric_role", "")).casefold() == "fill_mode"
                    or str(rule.get("transform_type", "")).upper() == "FILL_MODE"
                    or (
                        str(rule.get("transform_type", "")).upper() == "FORMAT"
                        and rule.get("target_token") == ""
                    )
                )
            ]
            fill_prefix = "(?:" + "|".join(re.escape(item) for item in fill_tokens) + ")?" if fill_tokens else ""
            if not roman_token or not re.fullmatch(fill_prefix + re.escape(roman_token), fmt_str):
                raise FunctionHandlerError(
                    "TO_CHAR RN/rn cannot be combined with other numeric format patterns.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            place_maps = call.options.get("roman_digit_mappings")
            if not isinstance(place_maps, list) or not place_maps:
                raise FunctionHandlerError(
                    "TO_CHAR RN/rn requires roman_digit_mappings metadata.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            value = args[0].copy()
            rounded = exp.Anonymous(
                this="ROUND",
                expressions=[value.copy(), exp.Literal.number(0)],
            )
            parts = []
            width = 0
            for place in place_maps:
                if (
                    not isinstance(place, dict)
                    or not isinstance(place.get("divisor"), int)
                    or not isinstance(place.get("digits"), list)
                    or len(place["digits"]) != 10
                    or not all(isinstance(item, str) for item in place["digits"])
                ):
                    raise FunctionHandlerError(
                        "TO_CHAR roman_digit_mappings metadata is invalid.",
                        code="FORMAT_SEMANTICS_UNRESOLVED",
                    )
                digits = place["digits"]
                if str(roman_rule.get("case", "upper")).casefold() == "lower":
                    digits = [item.lower() for item in digits]
                width += max(len(item) for item in digits)
                digit_value = exp.Mod(
                    this=exp.Anonymous(
                        this="FLOOR",
                        expressions=[
                            exp.Div(
                                this=rounded.copy(),
                                expression=exp.Literal.number(place["divisor"]),
                            )
                        ],
                    ),
                    expression=exp.Literal.number(10),
                )
                parts.append(
                    exp.Case(
                        ifs=[
                            exp.If(
                                this=exp.EQ(
                                    this=digit_value.copy(),
                                    expression=exp.Literal.number(digit),
                                ),
                                true=exp.Literal.string(text),
                            )
                            for digit, text in enumerate(digits)
                        ],
                        default=exp.Literal.string(""),
                    )
                )
            maximum = call.options.get("roman_max")
            invalid = call.options.get("roman_invalid_result")
            if not isinstance(maximum, int) or not isinstance(invalid, str):
                raise FunctionHandlerError(
                    "TO_CHAR Roman numeral range metadata is invalid.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            roman = exp.Case(
                ifs=[
                    exp.If(this=exp.Is(this=value.copy(), expression=exp.Null()), true=exp.Null()),
                    exp.If(
                        this=exp.Or(
                            this=exp.LT(this=rounded.copy(), expression=exp.Literal.number(1)),
                            expression=exp.GT(
                                this=rounded.copy(), expression=exp.Literal.number(maximum)
                            ),
                        ),
                        true=exp.Literal.string(invalid),
                    ),
                ],
                default=exp.Anonymous(this="CONCAT", expressions=parts),
            )
            if not fill_mode:
                roman = exp.Anonymous(
                    this="RIGHT",
                    expressions=[
                        exp.Add(
                            this=exp.Anonymous(
                                this="REPLICATE",
                                expressions=[
                                    exp.Literal.string(" "),
                                    exp.Literal.number(width),
                                ],
                            ),
                            expression=roman,
                        ),
                        exp.Literal.number(width),
                    ],
                )
            return roman
        numeric_value = args[0].copy()
        if scale_digits:
            numeric_value = exp.Mul(
                this=numeric_value,
                expression=exp.Literal.number(str(10 ** scale_digits)),
            )
        if currency_format is not None:
            precision = len(dotnet_fmt.rsplit(".", 1)[1]) if "." in dotnet_fmt else 0
            culture = call.options.get("numeric_culture") or call.options.get("culture_context")
            if isinstance(culture, dict):
                culture = culture.get("culture")
            if call.options.get("require_numeric_culture") and not (
                isinstance(culture, str) and culture.strip()
            ):
                raise FunctionHandlerError(
                    "TO_CHAR locale currency token requires configured numeric_culture context.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            currency_args = [
                args[0].copy(),
                exp.Literal.string(f"{currency_format}{precision}"),
            ]
            if isinstance(culture, str) and culture.strip():
                currency_args.append(exp.Literal.string(culture.strip()))
            result = exp.Anonymous(
                this="FORMAT",
                expressions=currency_args,
            )
            return result
        if scientific_format is not None:
            if not scientific_compatible:
                raise FunctionHandlerError(
                    "TO_CHAR EEEE can only be combined with digit and decimal-point patterns.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            fraction = "".join(fraction_parts)
            scientific_template = call.options.get("scientific_format_template")
            if not isinstance(scientific_template, str) or not all(
                marker in scientific_template for marker in ("{fraction}", "{exponent}")
            ):
                raise FunctionHandlerError(
                    "TO_CHAR EEEE requires scientific_format_template metadata.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            exponent_pattern = str(scientific_format)
            scientific_pattern = scientific_template.format(
                fraction=("." + fraction if fraction else ""),
                exponent=exponent_pattern,
            )
            culture = call.options.get("numeric_culture") or call.options.get("culture_context")
            if isinstance(culture, dict):
                culture = culture.get("culture")
            scientific_args = [args[0].copy(), exp.Literal.string(scientific_pattern)]
            if isinstance(culture, str) and culture.strip():
                scientific_args.append(exp.Literal.string(culture.strip()))
            result = exp.Anonymous(
                this="FORMAT",
                expressions=scientific_args,
            )
            if call.options.get("require_exact_scientific_exponent"):
                raise FunctionHandlerError(
                    "TO_CHAR EEEE exponent width is not proven equivalent to the configured FORMAT target.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            return result
        if numeric_sections is not None:
            if not isinstance(numeric_sections, dict) or not all(
                isinstance(numeric_sections.get(key), str)
                for key in ("positive", "negative", "zero")
            ):
                raise FunctionHandlerError("TO_CHAR numeric section metadata is invalid.")
            dotnet_fmt = ";".join(
                numeric_sections[key].format(pattern=dotnet_fmt)
                for key in ("positive", "negative", "zero")
            )
        culture = call.options.get("numeric_culture") or call.options.get("culture_context")
        if isinstance(culture, dict):
            culture = culture.get("culture")
        if (
            locale_sensitive
            and call.options.get("require_numeric_culture")
            and not (isinstance(culture, str) and culture.strip())
        ):
            raise FunctionHandlerError(
                "TO_CHAR D/G tokens require configured numeric_culture context.",
                code="FORMAT_SEMANTICS_UNRESOLVED",
            )
        format_args = [numeric_value.copy(), exp.Literal.string(dotnet_fmt)]
        if isinstance(culture, str) and culture.strip():
            format_args.append(exp.Literal.string(culture.strip()))
        if sign_rule is not None:
            format_args[0] = exp.Anonymous(this="ABS", expressions=[numeric_value.copy()])
        formatted = exp.Anonymous(
            this="FORMAT",
            expressions=format_args,
        )
        if integer_slots and integer_slots < 38:
            overflow_limit = exp.Literal.number(str(10 ** integer_slots))
            overflow_test = exp.GTE(
                this=exp.Anonymous(
                    this="ROUND",
                    expressions=[
                        exp.Anonymous(this="ABS", expressions=[numeric_value.copy()]),
                        exp.Literal.number(len(fraction_parts)),
                    ],
                ),
                expression=overflow_limit,
            )
            formatted = exp.Case(
                ifs=[
                    exp.If(
                        this=overflow_test,
                        true=exp.Literal.string("".join(overflow_parts)),
                    )
                ],
                default=formatted,
            )
        if not fill_mode and output_width:
            padded = exp.Anonymous(
                this="RIGHT",
                expressions=[
                    exp.Add(
                        this=exp.Anonymous(
                            this="REPLICATE",
                            expressions=[
                                exp.Literal.string(" "),
                                exp.Literal.number(output_width),
                            ],
                        ),
                        expression=formatted,
                    ),
                    exp.Literal.number(output_width),
                ],
            )
            formatted = padded
        if sign_rule is not None:
            sign_values = sign_rule.get("sign_values", {})
            if not isinstance(sign_values, dict) or not all(
                isinstance(sign_values.get(key), str)
                for key in ("positive", "negative")
            ):
                raise FunctionHandlerError(
                    "TO_CHAR sign token requires positive and negative sign_values metadata.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            sign_text = exp.Case(
                ifs=[
                    *(
                        [
                            exp.If(
                                this=exp.EQ(
                                    this=args[0].copy(),
                                    expression=exp.Literal.number(0),
                                ),
                                true=exp.Literal.string(
                                    str(sign_values.get("zero", sign_values["positive"]))
                                ),
                            )
                        ]
                        if "zero" in sign_values
                        else []
                    ),
                    exp.If(
                        this=exp.LT(
                            this=args[0].copy(), expression=exp.Literal.number(0)
                        ),
                        true=exp.Literal.string(sign_values["negative"]),
                    )
                ],
                default=exp.Literal.string(sign_values["positive"]),
            )
            formatted = exp.Anonymous(
                this="REPLACE",
                expressions=[
                    formatted,
                    exp.Literal.string(sign_marker),
                    sign_text,
                ],
            )
            if sign_brackets:
                formatted = exp.Case(
                    ifs=[
                        exp.If(
                            this=exp.LT(
                                this=args[0].copy(), expression=exp.Literal.number(0)
                            ),
                            true=exp.Anonymous(
                                this="CONCAT",
                                expressions=[
                                    exp.Literal.string("<"),
                                    formatted,
                                    exp.Literal.string(">"),
                                ],
                            ),
                        )
                    ],
                    default=formatted,
                )
        if ordinal_rule is not None:
            ordinal_value = exp.Anonymous(
                this="FLOOR",
                expressions=[
                    exp.Anonymous(this="ABS", expressions=[args[0].copy()])
                ],
            )
            mod_hundred = exp.Mod(
                this=ordinal_value.copy(), expression=exp.Literal.number(100)
            )
            mod_ten = exp.Mod(
                this=ordinal_value.copy(), expression=exp.Literal.number(10)
            )
            suffixes = ordinal_rule.get("suffixes")
            if not isinstance(suffixes, dict) or not all(
                isinstance(suffixes.get(key), str)
                for key in ("one", "two", "few", "other")
            ):
                raise FunctionHandlerError(
                    "TO_CHAR ordinal token requires configured suffixes metadata.",
                    code="FORMAT_SEMANTICS_UNRESOLVED",
                )
            suffix = exp.Case(
                ifs=[
                    exp.If(
                        this=exp.In(
                            this=mod_hundred.copy(),
                            expressions=[
                                exp.Literal.number(11),
                                exp.Literal.number(12),
                                exp.Literal.number(13),
                            ],
                        ),
                        true=exp.Literal.string(suffixes["other"]),
                    ),
                    *[
                        exp.If(
                            this=exp.EQ(
                                this=mod_ten.copy(),
                                expression=exp.Literal.number(digit),
                            ),
                            true=exp.Literal.string(suffixes[name]),
                        )
                        for digit, name in ((1, "one"), (2, "two"), (3, "few"))
                    ],
                ],
                default=exp.Literal.string(suffixes["other"]),
            )
            ordinal_valid = exp.And(
                this=exp.GTE(
                    this=args[0].copy(), expression=exp.Literal.number(0)
                ),
                expression=exp.EQ(
                    this=args[0].copy(),
                    expression=exp.Anonymous(
                        this="FLOOR", expressions=[args[0].copy()]
                    ),
                ),
            )
            formatted = exp.Case(
                ifs=[
                    exp.If(
                        this=exp.Is(this=args[0].copy(), expression=exp.Null()),
                        true=exp.Null(),
                    ),
                    exp.If(
                        this=exp.Not(this=ordinal_valid), true=formatted
                    ),
                ],
                default=exp.Anonymous(
                    this="CONCAT", expressions=[formatted, suffix]
                ),
            )
        if blank_zero:
            formatted = exp.Case(
                ifs=[
                    exp.If(
                        this=exp.EQ(
                            this=args[0].copy(), expression=exp.Literal.number(0)
                        ),
                        true=exp.Literal.string(""),
                    )
                ],
                default=formatted,
            )
        return formatted

    if not any(mapping["is_active"] for mapping in token_mappings):
        raise FunctionHandlerError("TO_CHAR has no active database format token mappings.")

    datename_mapping = next(
        (
            mapping
            for mapping in token_mappings
            if mapping["is_active"]
            and mapping["transform_type"] == "DATENAME"
            and mapping["source_token"] == normalized
        ),
        None,
    )
    if datename_mapping is not None:
        return exp.Anonymous(
            this="DATENAME",
            expressions=[exp.Var(this=datename_mapping["target_token"]), args[0].copy()],
        )
    dotnet_fmt = _translate_pg_datetime_format_to_dotnet(fmt_str, token_mappings)
    return exp.Anonymous(
        this="FORMAT",
        expressions=[args[0].copy(), exp.Literal.string(dotnet_fmt)],
    )


def _to_date_or_timestamp(target_type: str) -> Callable[[_FunctionCall], Any]:
    def handler(call: _FunctionCall):
        args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
        if len(args) not in {1, 2}:
            raise FunctionHandlerError(
                f"{call.source_name} requires a text value and optional format string."
            )
        if len(args) == 2:
            style_map = call.options.get("style_map")
            if not isinstance(style_map, dict):
                raise FunctionHandlerError(
                    f"{call.source_name} requires style_map in database handler metadata."
                )
            fmt_str = _extract_literal_string(args[1], exp)
            if fmt_str is not None:
                style = style_map.get(" ".join(fmt_str.strip().split()).upper())
                if style is not None:
                    return _substitute(
                        _parse_tsql(f"CONVERT({target_type}, __val, {style})", sqlglot),
                        {"__val": args[0]},
                        exp,
                    )
        return _substitute(
            _parse_tsql(f"CAST(__val AS {target_type})", sqlglot),
            {"__val": args[0]},
            exp,
        )

    return handler


def _strpos(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("STRPOS/POSITION requires string and substring arguments.")
    # PostgreSQL STRPOS(haystack, needle) -> T-SQL CHARINDEX(needle, haystack)
    return exp.Anonymous(this="CHARINDEX", expressions=[args[1].copy(), args[0].copy()])


def _substr(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) == 2:
        return exp.Anonymous(
            this="SUBSTRING",
            expressions=[args[0].copy(), args[1].copy(), exp.Literal.number(2147483647)],
        )
    if len(args) == 3:
        return exp.Anonymous(
            this="SUBSTRING",
            expressions=[args[0].copy(), args[1].copy(), args[2].copy()],
        )
    raise FunctionHandlerError(f"{call.source_name} requires 2 or 3 arguments.")


def _length(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 1:
        raise FunctionHandlerError(f"{call.source_name} requires 1 argument.")
    return exp.Anonymous(this="LEN", expressions=[args[0].copy()])


def _octet_length(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 1:
        raise FunctionHandlerError("OCTET_LENGTH requires 1 argument.")
    return exp.Anonymous(this="DATALENGTH", expressions=[args[0].copy()])


def _btrim(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) == 1:
        return exp.Anonymous(this="TRIM", expressions=[args[0].copy()])
    if len(args) == 2:
        return _substitute(
            _parse_tsql("TRIM(__chars FROM __text)", sqlglot),
            {"__chars": args[1], "__text": args[0]},
            exp,
        )
    raise FunctionHandlerError("BTRIM requires 1 or 2 arguments.")


def _lpad(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {2, 3}:
        raise FunctionHandlerError("LPAD requires string, length, and optional fill arguments.")
    fill = args[2] if len(args) == 3 else exp.Literal.string(" ")
    template = (
        "CASE WHEN LEN(CAST(__s AS NVARCHAR(MAX))) >= __len "
        "THEN LEFT(CAST(__s AS NVARCHAR(MAX)), __len) "
        "ELSE RIGHT(REPLICATE(__fill, __len) + CAST(__s AS NVARCHAR(MAX)), __len) END"
    )
    return _substitute(
        _parse_tsql(template, sqlglot),
        {"__s": args[0], "__len": args[1], "__fill": fill},
        exp,
    )


def _rpad(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {2, 3}:
        raise FunctionHandlerError("RPAD requires string, length, and optional fill arguments.")
    fill = args[2] if len(args) == 3 else exp.Literal.string(" ")
    template = "LEFT(CAST(__s AS NVARCHAR(MAX)) + REPLICATE(__fill, __len), __len)"
    return _substitute(
        _parse_tsql(template, sqlglot),
        {"__s": args[0], "__len": args[1], "__fill": fill},
        exp,
    )


def _repeat(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("REPEAT requires string and count arguments.")
    return exp.Anonymous(this="REPLICATE", expressions=[args[0].copy(), args[1].copy()])


def _overlay(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) not in {3, 4}:
        raise FunctionHandlerError("OVERLAY requires source, replacement, start, and optional length.")
    length = args[3] if len(args) == 4 else exp.Anonymous(this="LEN", expressions=[args[1].copy()])
    return exp.Anonymous(
        this="STUFF",
        expressions=[args[0].copy(), args[2].copy(), length.copy(), args[1].copy()],
    )


def _split_part(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 3:
        raise FunctionHandlerError("SPLIT_PART requires string, delimiter, and index arguments.")
    return _substitute(
        _parse_tsql(
            "(SELECT value FROM STRING_SPLIT(__s, __delim, 1) WHERE ordinal = __idx)",
            sqlglot,
        ),
        {"__s": args[0], "__delim": args[1], "__idx": args[2]},
        exp,
    )


def _string_to_split(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) not in {2, 3}:
        raise FunctionHandlerError(f"{call.source_name} requires string and delimiter arguments.")
    return exp.Anonymous(this="STRING_SPLIT", expressions=[args[0].copy(), args[1].copy()])


def _chr(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 1:
        raise FunctionHandlerError("CHR requires 1 integer argument.")
    if isinstance(args[0], exp.Literal) and not args[0].is_string:
        try:
            if int(args[0].this) > 255:
                return exp.Anonymous(this="NCHAR", expressions=[args[0].copy()])
        except (TypeError, ValueError):
            pass
    return exp.Anonymous(this="CHAR", expressions=[args[0].copy()])


def _ceil(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 1:
        raise FunctionHandlerError("CEIL requires 1 numeric argument.")
    return exp.Anonymous(this="CEILING", expressions=[args[0].copy()])


def _trunc(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) == 1:
        return exp.Anonymous(
            this="ROUND",
            expressions=[args[0].copy(), exp.Literal.number(0), exp.Literal.number(1)],
        )
    if len(args) == 2:
        return exp.Anonymous(
            this="ROUND",
            expressions=[args[0].copy(), args[1].copy(), exp.Literal.number(1)],
        )
    raise FunctionHandlerError("TRUNC requires 1 or 2 arguments.")


def _mod(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("MOD requires 2 arguments.")
    return exp.Paren(this=exp.Mod(this=args[0].copy(), expression=args[1].copy()))


def _ln(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 1:
        raise FunctionHandlerError("LN requires 1 argument.")
    return exp.Anonymous(this="LOG", expressions=[args[0].copy()])


def _log(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) == 1:
        return exp.Anonymous(this="LOG10", expressions=[args[0].copy()])
    if len(args) == 2:
        # PostgreSQL LOG(base, x) -> T-SQL LOG(x, base)
        return exp.Anonymous(this="LOG", expressions=[args[1].copy(), args[0].copy()])
    raise FunctionHandlerError("LOG requires 1 or 2 arguments.")


def _atan2(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("ATAN2 requires 2 arguments.")
    return exp.Anonymous(this="ATN2", expressions=[args[0].copy(), args[1].copy()])


def _random(call: _FunctionCall):
    if call.arguments:
        raise FunctionHandlerError("RANDOM does not accept arguments.")
    return call.exp.Anonymous(this="RAND", expressions=[])


def _gen_random_uuid(call: _FunctionCall):
    if call.arguments:
        raise FunctionHandlerError(f"{call.source_name} does not accept arguments.")
    return call.exp.Anonymous(this="NEWID", expressions=[])


def _md5(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 1:
        raise FunctionHandlerError("MD5 requires 1 argument.")
    return _substitute(
        _parse_tsql(
            "LOWER(CONVERT(VARCHAR(32), HASHBYTES('MD5', CAST(__val AS VARCHAR(MAX))), 2))",
            sqlglot,
        ),
        {"__val": args[0]},
        exp,
    )


def _digest(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 2:
        raise FunctionHandlerError("DIGEST requires data and algorithm arguments.")
    alg_map = {
        "md5": "MD5",
        "sha1": "SHA1",
        "sha": "SHA1",
        "sha256": "SHA2_256",
        "sha512": "SHA2_512",
    }
    alg = _extract_literal_string(args[1], exp)
    if alg is None or alg.strip().lower() not in alg_map:
        raise FunctionHandlerError(f"Unsupported DIGEST algorithm {alg!r} for T-SQL HASHBYTES.")
    return exp.Anonymous(
        this="HASHBYTES",
        expressions=[exp.Literal.string(alg_map[alg.strip().lower()]), args[0].copy()],
    )


def _pg_input_is_valid(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 2:
        raise FunctionHandlerError("PG_INPUT_IS_VALID requires input and type name arguments.")
    target_type_name = _extract_literal_string(args[1], exp)
    if target_type_name is None:
        raise FunctionHandlerError("PG_INPUT_IS_VALID requires a literal type name.")
    normalized = target_type_name.strip().upper()
    options = call.options
    json_types = {
        str(item).strip().upper()
        for item in options.get("json_types", ["JSON", "JSONB"])
        if item
    }
    if normalized in json_types:
        json_template = options.get("json_validation_template")
        if not isinstance(json_template, str) or "{value}" not in json_template:
            raise FunctionHandlerError(
                "PG_INPUT_IS_VALID has no configured json_validation_template."
            )
        return _substitute(
            _parse_tsql(json_template.format(value="__val"), sqlglot),
            {"__val": args[0]},
            exp,
        )

    mapped_type, found = call.datatype_converter.convert_with_status(normalized)
    if not found:
        raise FunctionHandlerError(
            f"PG_INPUT_IS_VALID type {target_type_name!r} has no configured T-SQL mapping."
        )

    template = options.get("validation_template")
    if not isinstance(template, str) or not template.strip():
        raise FunctionHandlerError(
            "PG_INPUT_IS_VALID has no configured validation_template."
        )
    if "{type}" not in template or "{value}" not in template:
        raise FunctionHandlerError(
            "PG_INPUT_IS_VALID validation_template must contain {type} and {value}."
        )
    template_sql = template.format(type=mapped_type, value="__val")
    parsed = _parse_tsql(template_sql, sqlglot)
    base_type_name = mapped_type.split("(", 1)[0].strip()
    for dt_node in parsed.find_all(exp.DataType):
        dt_node.set("this", exp.DataType.Type.USERDEFINED)
        dt_node.set("kind", base_type_name)
    return _substitute(
        parsed,
        {"__val": args[0]},
        exp,
    )


def _build_json_path_from_args(path_args: list[Any], exp) -> str:
    parts = ["$"]
    for item in path_args:
        raw = _extract_literal_string(item, exp)
        if raw is None:
            if isinstance(item, exp.Literal) and not item.is_string:
                parts.append(f"[{item.this}]")
                continue
            raise FunctionHandlerError("Dynamic JSON path segments are not supported in T-SQL JSON path literals.")
        if raw.isdigit():
            parts.append(f"[{raw}]")
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", raw):
            parts.append(f".{raw}")
        else:
            escaped = raw.replace('"', '\\"')
            parts.append(f'."{escaped}"')
    return "".join(parts)


def _json_extract_path(function_name: str) -> Callable[[_FunctionCall], Any]:
    def handler(call: _FunctionCall):
        args, exp = call.arguments, call.exp
        if not args:
            raise FunctionHandlerError(f"{call.source_name} requires a JSON document argument.")
        json_path = _build_json_path_from_args(args[1:], exp)
        return exp.Anonymous(
            this=function_name,
            expressions=[args[0].copy(), exp.Literal.string(json_path)],
        )

    return handler


def _jsonb_set(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) not in {3, 4}:
        raise FunctionHandlerError("JSONB_SET requires target, path, and new value arguments.")
    path_expr = args[1]
    if isinstance(path_expr, exp.Array):
        json_path = _build_json_path_from_args(path_expr.expressions, exp)
    else:
        raw = _extract_literal_string(path_expr, exp)
        if raw is None:
            raise FunctionHandlerError("JSONB_SET requires a literal path array for T-SQL JSON_MODIFY.")
        stripped = raw.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            segments = [part.strip().strip('"') for part in stripped[1:-1].split(",") if part.strip()]
            json_path = "$" + "".join(
                f"[{seg}]" if seg.isdigit() else f".{seg}" for seg in segments
            )
        elif stripped.startswith("$"):
            json_path = stripped
        else:
            raise FunctionHandlerError(f"Unsupported JSONB_SET path {raw!r}.")
    return exp.Anonymous(
        this="JSON_MODIFY",
        expressions=[args[0].copy(), exp.Literal.string(json_path), args[2].copy()],
    )


def _jsonb_array_length(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 1:
        raise FunctionHandlerError(f"{call.source_name} requires 1 JSON array argument.")
    return _substitute(
        _parse_tsql("(SELECT COUNT(*) FROM OPENJSON(__doc))", sqlglot),
        {"__doc": args[0]},
        exp,
    )


def _jsonb_build_object(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) % 2 != 0:
        raise FunctionHandlerError(f"{call.source_name} requires key/value pairs.")
    pairs = []
    for index in range(0, len(args), 2):
        key = _extract_literal_string(args[index], exp)
        if key is None or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", key):
            raise FunctionHandlerError(
                f"{call.source_name} requires simple literal keys for T-SQL FOR JSON PATH."
            )
        pairs.append((key, args[index + 1].copy()))
    if not pairs:
        return exp.Literal.string("{}")
    projections = [
        exp.alias_(value, exp.to_identifier(key))
        for key, value in pairs
    ]
    select_expr = exp.Select(expressions=projections)
    # Render as (SELECT val AS key FOR JSON PATH, WITHOUT_ARRAY_WRAPPER)
    inner_sql = select_expr.sql(dialect="tsql")
    return _parse_tsql(f"({inner_sql} FOR JSON PATH, WITHOUT_ARRAY_WRAPPER)", sqlglot)


def _quote_ident(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) != 1:
        raise FunctionHandlerError("QUOTE_IDENT requires 1 argument.")
    return exp.Anonymous(this="QUOTENAME", expressions=[args[0].copy()])


def _quote_literal(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 1:
        raise FunctionHandlerError("QUOTE_LITERAL requires 1 argument.")
    return _substitute(
        _parse_tsql(
            "('''' + REPLACE(CAST(__val AS NVARCHAR(MAX)), '''', '''''') + '''')",
            sqlglot,
        ),
        {"__val": args[0]},
        exp,
    )


def _pg_format(call: _FunctionCall):
    """Translate PostgreSQL FORMAT('... %I ... %L ... %s ...', arg1, ...) to T-SQL concatenation."""
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if not args:
        raise FunctionHandlerError("FORMAT requires at least a format string argument.")
    fmt = _extract_literal_string(args[0], exp)
    if fmt is None:
        raise FunctionHandlerError("PostgreSQL FORMAT requires a literal format string for T-SQL translation.")

    specifiers = list(re.finditer(r"%(?:%|([ILs]))", fmt))
    positional_args = args[1:]
    arg_index = 0
    parts: list[Any] = []
    last = 0
    for match in specifiers:
        if match.start() > last:
            parts.append(exp.Literal.string(fmt[last:match.start()].replace("%%", "%")))
        spec = match.group(1)
        if spec is None:
            parts.append(exp.Literal.string("%"))
        else:
            if arg_index >= len(positional_args):
                raise FunctionHandlerError("PostgreSQL FORMAT has fewer arguments than format placeholders.")
            arg = positional_args[arg_index].copy()
            arg_index += 1
            if spec == "I":
                parts.append(exp.Anonymous(this="QUOTENAME", expressions=[arg]))
            elif spec == "L":
                parts.append(
                    _substitute(
                        _parse_tsql(
                            "COALESCE('''' + REPLACE(CAST(__v AS NVARCHAR(MAX)), '''', '''''') + '''', 'NULL')",
                            sqlglot,
                        ),
                        {"__v": arg},
                        exp,
                    )
                )
            else:
                parts.append(
                    _substitute(
                        _parse_tsql("COALESCE(CAST(__v AS NVARCHAR(MAX)), '')", sqlglot),
                        {"__v": arg},
                        exp,
                    )
                )
        last = match.end()
    if last < len(fmt):
        parts.append(exp.Literal.string(fmt[last:]))
    if not parts:
        return exp.Literal.string("")
    if len(parts) == 1:
        return parts[0]
    return exp.Anonymous(this="CONCAT", expressions=parts)


def _current_setting(call: _FunctionCall):
    args, exp = call.arguments, call.exp
    if len(args) not in {1, 2}:
        raise FunctionHandlerError("CURRENT_SETTING requires setting name and optional missing_ok.")
    return exp.Anonymous(this="SESSION_CONTEXT", expressions=[args[0].copy()])


def _nextval(call: _FunctionCall):
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if len(args) != 1:
        raise FunctionHandlerError("NEXTVAL requires a sequence name argument.")
    seq_name = _extract_literal_string(args[0], exp)
    if seq_name is None:
        raise FunctionHandlerError("NEXTVAL requires a literal sequence name for T-SQL NEXT VALUE FOR.")
    clean = seq_name.strip().strip('"')
    parts = [part.strip().strip('"') for part in clean.split(".") if part.strip()]
    quoted = ".".join("[" + p.replace("]", "]]") + "]" for p in parts)
    return _parse_tsql(f"NEXT VALUE FOR {quoted}", sqlglot)


def _configured_option_str(call: _FunctionCall, key: str) -> str:
    value = call.options.get(key)
    if not isinstance(value, str) or not value:
        raise FunctionHandlerError(
            f"{call.source_name} requires {key!r} in database handler metadata."
        )
    return value


def _regex_to_patindex(regex: str, options: dict[str, Any], *, case_insensitive: bool) -> str:
    """Translate a PostgreSQL regex literal into a T-SQL PATINDEX pattern using metadata."""
    wildcard = options.get("wildcard_token")
    single_char = options.get("single_char_token")
    regex_any_many = options.get("regex_any_many")
    regex_any_single = options.get("regex_any_single")
    start_anchor = options.get("start_anchor")
    end_anchor = options.get("end_anchor")
    escape_prefix = options.get("escape_prefix")
    char_class_pattern = options.get("char_class_pattern")
    shorthand_classes = options.get("shorthand_classes")
    unsupported_tokens = options.get("unsupported_regex_tokens")
    max_length = options.get("max_pattern_length")

    required_strs = (
        ("wildcard_token", wildcard),
        ("single_char_token", single_char),
        ("regex_any_many", regex_any_many),
        ("regex_any_single", regex_any_single),
        ("start_anchor", start_anchor),
        ("end_anchor", end_anchor),
        ("escape_prefix", escape_prefix),
        ("char_class_pattern", char_class_pattern),
    )
    for opt_name, opt_val in required_strs:
        if not isinstance(opt_val, str) or not opt_val:
            raise FunctionHandlerError(
                f"REGEXP_INSTR requires {opt_name!r} in database handler metadata."
            )
    if not isinstance(shorthand_classes, dict):
        raise FunctionHandlerError(
            "REGEXP_INSTR requires shorthand_classes in database handler metadata."
        )
    if not isinstance(unsupported_tokens, (list, tuple, set)):
        raise FunctionHandlerError(
            "REGEXP_INSTR requires unsupported_regex_tokens in database handler metadata."
        )
    if not isinstance(max_length, int) or max_length <= 0:
        raise FunctionHandlerError(
            "REGEXP_INSTR requires a positive integer max_pattern_length in metadata."
        )

    # PATINDEX has no repetition operator. Expand exact bounded repetitions
    # (for example, `\\d{4}`) into repeated character classes before the
    # regular token translation below. Ranges such as {2,5} are rejected
    # because LIKE/PATINDEX cannot represent their alternatives exactly.
    max_exact_repeat = options.get("max_exact_repeat_count", 0)

    def expand_exact_repetitions(value: str) -> str:
        if not isinstance(max_exact_repeat, int) or max_exact_repeat < 1:
            if re.search(r"\{\d+\}", value):
                raise FunctionHandlerError(
                    "Exact regex repetitions require max_exact_repeat_count metadata."
                )
            return value

        out: list[str] = []
        index = 0
        in_class = False
        while index < len(value):
            char = value[index]
            if char == escape_prefix and index + 1 < len(value):
                out.append(value[index:index + 2])
                index += 2
                continue
            if char == "[":
                in_class = True
            elif char == "]":
                in_class = False
            if char == "{" and not in_class:
                match = re.match(r"\{(\d+)\}", value[index:])
                if not match or not out:
                    raise FunctionHandlerError(
                        "Only exact numeric regex repetitions can be translated to PATINDEX."
                    )
                count = int(match.group(1))
                if count < 1 or count > max_exact_repeat:
                    raise FunctionHandlerError(
                        f"Regex repetition count must be between 1 and {max_exact_repeat}."
                    )
                atom = out.pop()
                if atom == "]":
                    atom = "]"
                    while out:
                        atom = out.pop() + atom
                        if atom.startswith("["):
                            break
                    if not atom.startswith("["):
                        raise FunctionHandlerError("Regex repetition has an invalid character class.")
                elif atom and atom[-1] == escape_prefix:
                    raise FunctionHandlerError("Regex repetition has an incomplete escaped atom.")
                elif len(atom) == 1 and atom.isalnum() and out and out[-1] == escape_prefix:
                    atom = out.pop() + atom
                out.extend([atom] * count)
                index += len(match.group(0))
                continue
            out.append(char)
            index += 1
        return "".join(out)

    regex = expand_exact_repetitions(regex)

    unsupported_set = {str(tok) for tok in unsupported_tokens}
    has_start_anchor = regex.startswith(start_anchor)
    body = regex[len(start_anchor):] if has_start_anchor else regex

    # An unescaped trailing end_anchor means no trailing wildcard.
    has_end_anchor = False
    if body.endswith(end_anchor):
        slash_count = 0
        pos = len(body) - len(end_anchor) - 1
        while pos >= 0 and body[pos] == escape_prefix:
            slash_count += 1
            pos -= 1
        if slash_count % 2 == 0:
            has_end_anchor = True
            body = body[:-len(end_anchor)]

    translated: list[str] = []
    if not has_start_anchor:
        translated.append(wildcard)

    index = 0
    while index < len(body):
        if body.startswith(regex_any_many, index):
            translated.append(wildcard)
            index += len(regex_any_many)
            continue
        if body.startswith(regex_any_single, index):
            translated.append(single_char)
            index += len(regex_any_single)
            continue

        char = body[index]
        if char == escape_prefix:
            if index + 1 >= len(body):
                raise FunctionHandlerError("REGEXP_INSTR pattern ends with a trailing escape character.")
            escaped = body[index + 1]
            if escaped in shorthand_classes:
                translated.append(str(shorthand_classes[escaped]))
            elif escaped in {wildcard, single_char, "["}:
                translated.append(f"[{escaped}]")
            elif escaped.isalnum():
                raise FunctionHandlerError(
                    f"REGEXP_INSTR regex shorthand {escape_prefix}{escaped} has no safe PATINDEX equivalent."
                )
            else:
                translated.append(escaped.lower() if case_insensitive else escaped)
            index += 2
            continue

        if char == "[":
            end = body.find("]", index + 1)
            if end < 0:
                raise FunctionHandlerError("REGEXP_INSTR pattern contains an unterminated character class.")
            members = body[index + 1:end]
            if not members or not re.fullmatch(char_class_pattern, members):
                raise FunctionHandlerError(
                    f"REGEXP_INSTR character class [{members}] cannot be safely translated to PATINDEX."
                )
            translated.append("[" + (members.lower() if case_insensitive else members) + "]")
            index = end + 1
            continue

        if char == "]":
            raise FunctionHandlerError(
                "REGEXP_INSTR pattern contains a closing bracket without an opening bracket."
            )

        if char in unsupported_set or char in {start_anchor, end_anchor}:
            raise FunctionHandlerError(
                f"REGEXP_INSTR regex token {char!r} has no direct T-SQL PATINDEX equivalent."
            )

        if char in {wildcard, single_char}:
            translated.append(f"[{char}]")
        else:
            translated.append(char.lower() if case_insensitive else char)
        index += 1

    if not has_end_anchor:
        translated.append(wildcard)

    result = "".join(translated)
    if len(result) > max_length:
        raise FunctionHandlerError(
            f"Translated PATINDEX pattern exceeds maximum length of {max_length} characters."
        )
    return result


def _regexp_instr(call: _FunctionCall):
    """Translate PostgreSQL REGEXP_INSTR into T-SQL PATINDEX using database metadata."""
    args, exp, sqlglot = call.arguments, call.exp, call.sqlglot
    if not 2 <= len(args) <= 7:
        raise FunctionHandlerError(
            "REGEXP_INSTR requires source expression, regex pattern, and optional matching arguments."
        )

    target_function = call.options.get("target_function")
    if not isinstance(target_function, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_$]*", target_function.strip()
    ):
        raise FunctionHandlerError(
            "REGEXP_INSTR requires a valid target_function in database handler metadata."
        )
    target_function = target_function.strip()

    defaults = call.options.get("supported_defaults")
    supported_flags = call.options.get("supported_flags")
    null_result_type = call.options.get("null_result_type")
    if (
        not isinstance(defaults, dict)
        or not isinstance(supported_flags, (list, tuple, set))
        or not isinstance(null_result_type, str)
        or not null_result_type.strip()
    ):
        raise FunctionHandlerError(
            "REGEXP_INSTR requires supported_defaults, supported_flags, and null_result_type in metadata."
        )

    def _expect_int_default(arg, key: str):
        expected = defaults.get(key)
        if not isinstance(arg, exp.Literal) or arg.is_string:
            raise FunctionHandlerError(
                f"REGEXP_INSTR {key} argument must be literal {expected!r} for T-SQL {target_function}."
            )
        try:
            actual = int(str(arg.this))
        except (TypeError, ValueError) as exc:
            raise FunctionHandlerError(
                f"REGEXP_INSTR {key} argument must be literal {expected!r} for T-SQL {target_function}."
            ) from exc
        if actual != expected:
            raise FunctionHandlerError(
                f"REGEXP_INSTR {key}={actual} is not supported by T-SQL {target_function} (requires {expected})."
            )

    if len(args) >= 3:
        _expect_int_default(args[2], "start")
    if len(args) >= 4:
        _expect_int_default(args[3], "occurrence")
    if len(args) >= 5:
        _expect_int_default(args[4], "endoption")
    flags_value = ""
    if len(args) >= 6:
        raw_flags = _extract_literal_string(args[5], exp)
        if raw_flags is None:
            raise FunctionHandlerError(
                f"REGEXP_INSTR flags must be a string literal for T-SQL {target_function}."
            )
        allowed_flag_chars = {str(item) for item in supported_flags}
        if any(ch not in allowed_flag_chars for ch in raw_flags):
            raise FunctionHandlerError(
                f"REGEXP_INSTR flags {raw_flags!r} are not supported by T-SQL {target_function}."
            )
        flags_value = raw_flags
    if len(args) == 7:
        _expect_int_default(args[6], "subexpr")

    if isinstance(args[1], exp.Null):
        dt = exp.DataType.build(null_result_type.strip(), dialect="tsql")
        base_type = null_result_type.strip().split("(", 1)[0].strip()
        dt.set("this", exp.DataType.Type.USERDEFINED)
        dt.set("kind", base_type)
        return exp.Cast(this=exp.Null(), to=dt)

    if not isinstance(args[1], exp.Literal) or not args[1].is_string:
        raise FunctionHandlerError(
            f"REGEXP_INSTR requires a string-literal pattern so regex syntax can be translated safely to {target_function}."
        )

    ci_flag = str(call.options.get("case_insensitive_flag") or "")
    case_insensitive = bool(ci_flag and ci_flag in flags_value)
    patindex_pattern = _regex_to_patindex(
        str(args[1].this),
        call.options,
        case_insensitive=case_insensitive,
    )
    pattern_literal = exp.Literal.string(patindex_pattern)
    if case_insensitive:
        ci_template = _configured_option_str(call, "case_insensitive_template")
        rendered = ci_template.format(
            target_function=target_function,
            pattern="__pat",
            value="__val",
        )
        return _substitute(
            _parse_tsql(rendered, sqlglot),
            {"__pat": pattern_literal, "__val": args[0]},
            exp,
        )

    return exp.Anonymous(
        this=target_function,
        expressions=[pattern_literal, args[0].copy()],
    )


_HANDLER_REGISTRY: dict[str, Callable[[_FunctionCall], Any] | str] = {
    "date_trunc_handler": _date_trunc,
    "date_part_handler": _date_part,
    "extract_handler": _date_part,
    "make_date_handler": _make_date,
    "make_time_handler": _make_time,
    "make_timestamp_handler": _make_timestamp,
    "make_timestamptz_handler": _make_timestamptz,
    "to_char_handler": _to_char,
    "to_date_handler": _to_date_or_timestamp("DATE"),
    "to_timestamp_handler": _to_date_or_timestamp("DATETIME2"),
    "strpos_handler": _strpos,
    "position_handler": _strpos,
    "substr_handler": _substr,
    "substring_handler": _substr,
    "length_handler": _length,
    "octet_length_handler": _octet_length,
    "btrim_handler": _btrim,
    "lpad_handler": _lpad,
    "rpad_handler": _rpad,
    "repeat_handler": _repeat,
    "overlay_handler": _overlay,
    "split_part_handler": _split_part,
    "string_to_array_handler": _string_to_split,
    "string_to_table_handler": _string_to_split,
    "chr_handler": _chr,
    "ceil_handler": _ceil,
    "trunc_handler": _trunc,
    "mod_handler": _mod,
    "ln_handler": _ln,
    "log_handler": _log,
    "atan2_handler": _atan2,
    "random_handler": _random,
    "gen_random_uuid_handler": _gen_random_uuid,
    "md5_handler": _md5,
    "digest_handler": _digest,
    "pg_input_is_valid_handler": _pg_input_is_valid,
    "json_extract_path_text_handler": _json_extract_path("JSON_VALUE"),
    "json_extract_path_handler": _json_extract_path("JSON_QUERY"),
    "jsonb_set_handler": _jsonb_set,
    "jsonb_array_length_handler": _jsonb_array_length,
    "jsonb_build_object_handler": _jsonb_build_object,
    "quote_ident_handler": _quote_ident,
    "quote_literal_handler": _quote_literal,
    "pg_format_handler": _pg_format,
    "current_setting_handler": _current_setting,
    "nextval_handler": _nextval,
    "regexp_instr_handler": _regexp_instr,
}

REGISTERED_HANDLERS = frozenset(_HANDLER_REGISTRY)
IMPLEMENTED_HANDLERS = frozenset(
    name for name, handler in _HANDLER_REGISTRY.items() if callable(handler)
)
