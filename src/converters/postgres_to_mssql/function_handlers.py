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
    numeric_rules = [
        rule for rule in numeric_rules
        if isinstance(rule, dict)
    ]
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
        index = 0
        currency_format = None
        scientific_format = None
        numeric_sections = None
        ordered_rules = sorted(
            numeric_rules,
            key=lambda item: (-len(str(item.get("source_token", ""))), -int(item.get("priority", 0))),
        )
        while index < len(fmt_str):
            if fmt_str[index] == '"':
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
                dotnet_parts.append("'" + "".join(literal).replace("'", "\\'") + "'")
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
                    if rule.get("transform_type") == "CURRENCY":
                        currency_format = rule.get("target_token")
                        index += len(source_token)
                        matched = True
                        break
                    if rule.get("transform_type") == "SCIENTIFIC":
                        scientific_format = rule.get("target_token")
                        index += len(source_token)
                        matched = True
                        break
                    if rule.get("transform_type") == "SECTIONS":
                        numeric_sections = rule.get("sections")
                        index += len(source_token)
                        matched = True
                        break
                    target_token = rule.get("target_token")
                    if not isinstance(target_token, str):
                        raise FunctionHandlerError("TO_CHAR numeric format mapping is invalid.")
                    dotnet_parts.append(target_token)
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
            dotnet_parts.append(fmt_str[index])
            index += 1
        dotnet_fmt = "".join(dotnet_parts)
        if currency_format is not None:
            precision = len(dotnet_fmt.rsplit(".", 1)[1]) if "." in dotnet_fmt else 0
            return exp.Anonymous(
                this="FORMAT",
                expressions=[args[0].copy(), exp.Literal.string(f"{currency_format}{precision}")],
            )
        if scientific_format is not None:
            precision = len(dotnet_fmt.rsplit(".", 1)[1]) if "." in dotnet_fmt else 0
            return exp.Anonymous(
                this="FORMAT",
                expressions=[args[0].copy(), exp.Literal.string(f"{scientific_format}{precision}")],
            )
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
        return exp.Anonymous(
            this="FORMAT",
            expressions=[args[0].copy(), exp.Literal.string(dotnet_fmt)],
        )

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
    if normalized in {"JSON", "JSONB"}:
        return exp.EQ(
            this=exp.Anonymous(this="ISJSON", expressions=[args[0].copy()]),
            expression=exp.Literal.number(1),
        )

    def try_cast_predicate(target_type: str):
        cast_expression = _substitute(
            _parse_tsql("TRY_CAST(__val AS " + target_type + ")", sqlglot),
            {"__val": args[0]},
            exp,
        )
        return exp.Is(
            this=cast_expression,
            expression=exp.Null(),
            negate=True,
        )

    mapped_type, found = call.datatype_converter.convert_with_status(normalized)
    if not found:
        raise FunctionHandlerError(
            f"PG_INPUT_IS_VALID type {target_type_name!r} has no configured T-SQL mapping."
        )
    return try_cast_predicate(mapped_type)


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
}

REGISTERED_HANDLERS = frozenset(_HANDLER_REGISTRY)
IMPLEMENTED_HANDLERS = frozenset(
    name for name, handler in _HANDLER_REGISTRY.items() if callable(handler)
)
