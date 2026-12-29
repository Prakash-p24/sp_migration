import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, Tuple

# Ensure project root is in sys.path when executed directly as a script
project_root = Path(__file__).resolve().parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from dotenv import load_dotenv
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from src.database.connection import SessionLocal
from src.database.models import (
    ConversionCategory,
    ConversionMapping,
    RdbmsDialect,
)

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")

# =========================================================
# DIALECTS
# =========================================================

DIALECTS = [
    ("Microsoft SQL Server", "MSSQL", True),
    ("PostgreSQL", "POSTGRES", True),
    ("MySQL", "MYSQL", True),
]

# =========================================================
# CATEGORIES (58 Distinct Categories Covering Levels 1-4)
# =========================================================

CATEGORIES = [
    ('DATA_TYPE', 'Data type conversion rules'),
    ('FUNCTION', 'Built-in function conversion rules'),
    ('FUNCTION_REVERSE', 'PostgreSQL function dispatch rules for MSSQL conversion'),
    ('SYNTAX', 'SQL syntax transformation rules'),
    ('SYSTEM_VARIABLE', 'System variable conversion rules'),
    ('BATCH', 'Batch processing conversion rules'),
    ('OUTPUT', 'Output and messaging conversion rules'),
    ('EXPRESSION', 'SQL expression conversion rules'),
    ('CONSTRAINT', 'Constraint conversion rules'),
    ('INDEX', 'Index conversion rules'),
    ('DDL', 'DDL transformation rules'),
    ('PROCEDURE', 'Stored procedure conversion'),
    ('IDENTITY_COLUMN', 'Source table identity-column metadata'),
    ('CONTROL_FLOW', 'Control flow conversion'),
    ('CURSOR', 'Cursor conversion'),
    ('DYNAMIC_SQL', 'Dynamic SQL conversion'),
    ('TRANSACTION', 'Transaction conversion'),
    ('ERROR_HANDLING', 'Error and exception conversion'),
    ('TRIGGER', 'Trigger conversion'),
    ('TEMP_TABLE', 'Temporary table conversion'),
    ('CTE', 'Recursive CTE conversion'),
    ('WINDOW', 'Window function conversion'),
    ('SECURITY', 'Security and permission conversion'),
    ('SEQUENCE', 'Sequence conversion'),
    ('LOCKING', 'Locking and isolation conversion'),
    ('QUERY_HINT', 'Query hint conversion'),
    ('BULK', 'Bulk data conversion'),
    ('PERCENTILE', 'Statistical function conversion'),
    ('XML', 'XML conversion'),
    ('JSON', 'Advanced JSON conversion'),
    ('CROSS_DATABASE', 'Cross database conversion'),
    ('PROCEDURE_RESULT', 'Procedure result handling'),
    ('TABLE_VALUED', 'Table valued expression conversion'),
    ('DDL_ADVANCED', 'Advanced DDL conversion'),
    ('SPECIAL', 'SQL Server special construct conversion'),
    ('AGGREGATE', 'Aggregate functions and aggregate semantic differences'),
    ('OPERATOR', 'Operators and operator semantic differences'),
    ('DATA_TYPE_ADVANCED', 'Advanced and SQL Server-specific data types'),
    ('COLLATION', 'Collation and case/accent sensitivity'),
    ('DATE_TIME', 'Date and time constructs and semantic rewrites'),
    ('IDENTIFIER', 'Object and identifier resolution'),
    ('SCHEMA', 'Schema-level operations'),
    ('TABLE', 'Table and table-definition operations'),
    ('VIEW', 'View operations and definition semantics'),
    ('FUNCTION_CONVERSION', 'Functions requiring specialized conversion handlers'),
    ('PRIVILEGE', 'Privileges, grants, and ownership'),
    ('EXTENSION', 'PostgreSQL extension requirements'),
    ('COMPATIBILITY', 'Version and compatibility-level considerations'),
    ('SEQUENCE_ADVANCED', 'Sequence and identity behavior'),
    ('PERFORMANCE', 'Performance features and query plan differences'),
    ('DATA_MIGRATION', 'Data migration and validation tasks'),
    ('ASSEMBLY', 'CLR assembly and SQL Server CLR features'),
    ('FULL_TEXT', 'Full-text search features'),
    ('SPATIAL', 'Spatial types and operations'),
    ('SYNONYM', 'Synonym resolution and replacement'),
    ('AGENT_JOB', 'SQL Server Agent jobs and schedules'),
    ('SERVICE', 'Service Broker and messaging services'),
    ('REPLICATION', 'Replication and change-data capture features'),
]


def _format_handler_options():
    """Configure SQL Server FORMAT() to PostgreSQL TO_CHAR() mappings."""

    # PostgreSQL numeric format patterns.
    grouped_integer_pattern = (
        "FM" + "99" + "G999" * 12
    )
    plain_integer_pattern = "FM" + "9" * 38

    templates = {
        # Currency: L uses the PostgreSQL monetary locale.
        "C": {
            "prefix": "L",
            "integer_pattern": grouped_integer_pattern,
            "default_precision": 2,
            "max_precision": 99,
        },

        # Scientific notation.
        "E": {
            "integer_pattern": "FM9",
            "default_precision": 6,
            "max_precision": 99,
            "exponent_token": "EEEE",
        },

        # Fixed-point number without grouping separators.
        "F": {
            "integer_pattern": plain_integer_pattern,
            "default_precision": 2,
            "max_precision": 99,
        },

        # Number with grouping separators.
        "N": {
            "integer_pattern": grouped_integer_pattern,
            "default_precision": 2,
            "max_precision": 99,
        },

        # Percentage: multiply by 100 and append %.
        "P": {
            "integer_pattern": grouped_integer_pattern,
            "default_precision": 2,
            "max_precision": 99,
            "multiplier": 100,
            "suffix": '"%"',
        },
    }

    # .NET supports lowercase aliases for numeric standard formats.
    for key, value in list(templates.items()):
        templates[key.lower()] = dict(value)

    # Scientific notation uses lowercase e for lowercase format input.
    templates["e"]["lowercase_result"] = True

    # Common date/time standard formats.
    # TMMonth depends on PostgreSQL lc_time.
    patterns = {
        "d": "FMMM/FMDD/YYYY",
        "D": "TMDay, TMMonth FMDD, YYYY",
        "M": "TMMonth FMDD",
        "m": "TMMonth FMDD",
        "s": 'YYYY-MM-DD"T"HH24:MI:SS',
        "t": "FMHH12:MI AM",
        "T": "FMHH12:MI:SS AM",
        "Y": "TMMonth YYYY",
        "y": "TMMonth YYYY",

        # Common custom date formats.
        "yyyy-MM": "YYYY-MM",
        "yyyy-MM-dd": "YYYY-MM-DD",
        "yyyy-MM-dd HH:mm:ss": "YYYY-MM-DD HH24:MI:SS",
    }

    # Dynamic .NET custom date/time tokens. The handler combines these tokens
    # with literal separators, so common combinations need no exact pattern row.
    date_format_tokens = {
        "d": "FMDD",
        "dd": "DD",
        "ddd": "Dy",
        "dddd": "FMDay",
        "M": "FMMM",
        "MM": "MM",
        "MMM": "Mon",
        "MMMM": "FMMonth",
        "y": "FMYYYY",
        "yy": "YY",
        "yyy": "YYYY",
        "yyyy": "YYYY",
        "h": "FMHH12",
        "hh": "HH12",
        "H": "FMHH24",
        "HH": "HH24",
        "m": "FMMI",
        "mm": "MI",
        "s": "FMSS",
        "ss": "SS",
        "tt": "AM",
        "fff": "MS",
        "ffffff": "US",
        "z": "TZH",
        "zz": "TZH",
        "zzz": "TZH:TZM",
        "K": "OF",
    }

    western_grouped_pattern = grouped_integer_pattern.replace("G", ",")
    indian_grouped_pattern = "FM99" + ",99" * 17 + ",999"

    en_us_templates = {key: dict(value) for key, value in templates.items()}
    en_us_templates["C"].update({
        "prefix": '"$"',
        "integer_pattern": western_grouped_pattern,
        "decimal_token": ".",
    })
    en_us_templates["N"].update({
        "integer_pattern": western_grouped_pattern,
        "decimal_token": ".",
    })
    en_us_templates["P"].update({
        "integer_pattern": western_grouped_pattern,
        "decimal_token": ".",
    })
    for key in ("C", "N", "P"):
        en_us_templates[key.lower()] = dict(en_us_templates[key])

    en_in_templates = {key: dict(value) for key, value in templates.items()}
    for key in ("C", "N", "P"):
        en_in_templates[key].update({
            "integer_pattern": indian_grouped_pattern,
            "decimal_token": ".",
        })
    en_in_templates["C"]["prefix"] = '"\u20b9"'
    for key in ("C", "N", "P"):
        en_in_templates[key.lower()] = dict(en_in_templates[key])

    de_de_templates = {key: dict(value) for key, value in templates.items()}
    for key in ("C", "N", "P"):
        de_de_templates[key].update({
            "integer_pattern": western_grouped_pattern,
            "decimal_token": ".",
            "character_translation": {"from": ".,", "to": ",."},
        })
    de_de_templates["C"].update({"prefix": "", "suffix": '" \u20ac"'})
    for key in ("C", "N", "P"):
        de_de_templates[key.lower()] = dict(de_de_templates[key])

    en_in_patterns = dict(patterns)
    en_in_patterns.update({
        "d": "DD/MM/YYYY",
        "D": "FMDay, FMDD FMMonth YYYY",
        "t": "FMHH24:MI",
        "T": "FMHH24:MI:SS",
    })
    de_de_patterns = dict(patterns)
    de_de_patterns.update({
        "d": "DD.MM.YYYY",
        "D": "FMDay, FMDD. FMMonth YYYY",
        "t": "FMHH24:MI",
        "T": "FMHH24:MI:SS",
    })

    custom_number_formats = {
        "max_integer_digits": 38,
        "default": {
            "group_sizes": [3],
            "group_token": "G",
            "decimal_token": "D",
            "percent_symbol": "%",
            "permille_symbol": "\u2030",
        },
        "cultures": {
            "en-US": {
                "group_sizes": [3],
                "group_token": ",",
                "decimal_token": ".",
                "percent_symbol": "%",
                "permille_symbol": "\u2030",
            },
            "en-IN": {
                "group_sizes": [3, 2],
                "group_token": ",",
                "decimal_token": ".",
                "percent_symbol": "%",
                "permille_symbol": "\u2030",
            },
            "de-DE": {
                "group_sizes": [3],
                "group_token": ",",
                "decimal_token": ".",
                "percent_symbol": "%",
                "permille_symbol": "\u2030",
                "character_translation": {"from": ".,", "to": ",."},
            },
        },
    }

    return {
        "format_function": "TO_CHAR",
        "format_patterns": patterns,
        "format_templates": templates,
        "date_format_tokens": date_format_tokens,
        "custom_number_formats": custom_number_formats,
        "boolean_formats": {
            "G": {"true": "True", "false": "False"},
        },
        "text_format_options": {"passthrough": True},

        "culture_patterns": {
            "en-US": dict(patterns),
            "en-IN": en_in_patterns,
            "de-DE": de_de_patterns,
        },

        "culture_templates": {
            "en-US": en_us_templates,
            "en-IN": en_in_templates,
            "de-DE": de_de_templates,
        },
    }

# =========================================================
# MAPPINGS (Deduplicated, Enhanced, and Optimized)
# Format:
# (category, source, target, match_type, handler_name, priority, metadata)
# Total unique rules are reported by the seeder at runtime.
# =========================================================

# Reverse-only precedence for PostgreSQL -> MSSQL type choices. These values
# are stored in mapping metadata and are ignored by MSSQL -> PostgreSQL lookup.
_REVERSE_DATA_TYPE_PRIORITIES = {
    "DECIMAL": 80,
    "NUMERIC": 100,
    "SMALLINT": 80,
    "TINYINT": 100,
    "NVARCHAR": 100,
    "VARCHAR": 80,
    "NCHAR": 80,
    "CHAR": 100,
    "DATETIME2": 70,
    "DATETIME": 80,
    "SMALLDATETIME": 90,
    "NVARCHAR(MAX)": 60,
    "VARCHAR(MAX)": 70,
    "TEXT": 80,
    "NTEXT": 90,
    "SQL_VARIANT": 100,
    "VARBINARY(MAX)": 60,
    "VARBINARY": 70,
    "BINARY": 80,
    "IMAGE": 90,
    "TIMESTAMP": 100,
}

MAPPINGS = [
    ('DATE_TIME', 'AT TIME ZONE', 'AT TIME ZONE', 'CONTEXT', None, 50, {
        'reverse_supported': True,
        'source_pattern': 'AT TIME ZONE',
        'target_functions': {
            'FIXED_OFFSET': 'TODATETIMEOFFSET',
            'NAMED_ZONE': 'AT TIME ZONE',
        },
        'transformations': [
            {
                'transformation_type': 'ATTACH_FIXED_OFFSET',
                'zone_expression_type': 'INTERVAL',
                'supported_data_types': ['TIMESTAMP', 'TIMESTAMP WITHOUT TIME ZONE'],
                'target_function': 'TODATETIMEOFFSET',
                'mssql_template': 'TODATETIMEOFFSET(__value, __offset_minutes)',
                'interval_unit_multipliers': {'MINUTE': 1, 'HOUR': 60},
            },
            {
                'transformation_type': 'CONVERT_NAMED_ZONE',
                'zone_expression_type': 'NAMED_ZONE',
                'supported_data_types': ['TIMESTAMP', 'TIMESTAMP WITHOUT TIME ZONE'],
                'target_function': 'AT TIME ZONE',
            },
        ],
        'active': True,
    }),
    ('DATA_TYPE', 'INT', 'INTEGER', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'BIGINT', 'BIGINT', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'SMALLINT', 'SMALLINT', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'DATE', 'DATE', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'TIME', 'TIME', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'DECIMAL', 'NUMERIC', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'NUMERIC', 'NUMERIC', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'TINYINT', 'SMALLINT', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'BIT', 'BOOLEAN', 'EXACT', None, 100, {
        'default_value_mappings': {'0': 'FALSE', '1': 'TRUE'},
    }),
    ('DATA_TYPE', 'CHAR', 'CHAR', 'PATTERN', None, 100, {}),
    ('DATA_TYPE', 'VARCHAR', 'VARCHAR', 'PATTERN', None, 100, {}),
    ('DATA_TYPE', 'NVARCHAR', 'VARCHAR', 'PATTERN', None, 100, {}),
    ('DATA_TYPE', 'NCHAR', 'CHAR', 'PATTERN', None, 100, {}),
    ('DATA_TYPE', 'NTEXT', 'TEXT', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'DATETIME', 'TIMESTAMP', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'DATETIME2', 'TIMESTAMP', 'PATTERN', None, 100, {}),
    ('DATA_TYPE', 'SMALLDATETIME', 'TIMESTAMP', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'DATETIMEOFFSET', 'TIMESTAMP WITH TIME ZONE', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'UNIQUEIDENTIFIER', 'UUID', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'MONEY', 'NUMERIC(19,4)', 'EXACT', None, 100, {
        'reverse_supported': False,
    }),
    ('DATA_TYPE', 'SMALLMONEY', 'NUMERIC(10,4)', 'EXACT', None, 100, {
        'reverse_supported': False,
    }),
    ('DATA_TYPE', 'FLOAT', 'DOUBLE PRECISION', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'REAL', 'REAL', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'TEXT', 'TEXT', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'CURSOR VARYING', 'REFCURSOR', 'EXACT', None, 100, {
        'cursor_output': True,
    }),
    ('DATA_TYPE', 'SYSNAME', 'VARCHAR(128)', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'BINARY', 'BYTEA', 'PATTERN', None, 100, {}),
    ('DATA_TYPE', 'VARBINARY', 'BYTEA', 'PATTERN', None, 100, {}),
    ('DATA_TYPE', 'IMAGE', 'BYTEA', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'SQL_VARIANT', 'TEXT', 'EXACT', 'sql_variant_handler', 80, {'note': 'Fallback conversion; verify data type semantics'}),
    ('FUNCTION', 'GETDATE()', 'clock_timestamp()', 'EXACT', None, 100, {
        'semantic_difference': 'CLOCK_TIMESTAMP returns the wall clock time at each call, matching SQL Server GETDATE() behavior more closely than PostgreSQL CURRENT_TIMESTAMP.',
    }),
    ('FUNCTION', 'CURRENT_TIMESTAMP', 'clock_timestamp()', 'EXACT', None, 100, {
        'semantic_difference': 'SQL Server evaluates CURRENT_TIMESTAMP from the system clock; CLOCK_TIMESTAMP is the closer PostgreSQL wall-clock equivalent.',
    }),
    ('FUNCTION', 'LOWER()', 'LOWER()', 'EXACT', None, 100, {}),
    ('FUNCTION', 'GETUTCDATE()', "timezone('UTC', CURRENT_TIMESTAMP)", 'EXACT', None, 100, {'direct_target': True}),
    ('FUNCTION', 'SWITCHOFFSET()', 'adjusted wall-clock timestamp', 'PATTERN', 'switchoffset_handler', 90, {}),
    ('FUNCTION', 'TODATETIMEOFFSET()', 'timestamp AT TIME ZONE offset', 'PATTERN', 'todatetimeoffset_handler', 90, {}),
    ('FUNCTION', 'ISNULL()', 'COALESCE()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'LEN()', 'LENGTH()', 'PATTERN', 'len_handler', 90, {'note': 'SQL Server LEN ignores trailing spaces'}),
    ('FUNCTION', 'NEWID()', 'gen_random_uuid()', 'EXACT', None, 100, {}),
    ('FUNCTION', 'SUSER_NAME()', 'CURRENT_USER', 'EXACT', None, 100, {}),
    ('FUNCTION', 'SYSDATETIME()', 'clock_timestamp()', 'EXACT', None, 100, {'direct_target': True}),
    ('FUNCTION', 'SYSUTCDATETIME()', "timezone('UTC', clock_timestamp())", 'EXACT', None, 100, {'direct_target': True}),
    ('FUNCTION', 'ISJSON()', 'JSON validity check', 'PATTERN', 'isjson_handler', 90, {
        'handler_options': {
            'validation_function': 'pg_input_is_valid',
            'input_type': 'JSONB',
            'json_type': 'JSONB',
            'default_types': ['object', 'array'],
        },
    }),
    ('FUNCTION', 'NCHAR()', 'CHR()', 'PATTERN', 'nchar_handler', 90, {}),
    ('FUNCTION', 'SPACE()', 'REPEAT()', 'PATTERN', 'space_handler', 90, {}),
    ('FUNCTION', 'ATN2()', 'ATAN2()', 'PATTERN', 'atn2_handler', 90, {}),
    ('FUNCTION', 'DATETRUNC()', 'DATE_TRUNC()', 'PATTERN', 'datetrunc_handler', 90, {
        'handler_options': {
            'datepart_aliases': {
                'year': 'year', 'quarter': 'quarter', 'month': 'month',
                'dayofyear': 'day', 'day': 'day', 'week': 'week',
                'iso_week': 'week', 'hour': 'hour', 'minute': 'minute',
                'second': 'second', 'millisecond': 'milliseconds',
                'microsecond': 'microseconds',
            },
        },
    }),
    ('FUNCTION', 'CHAR()', 'CHR()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'CEILING()', 'CEIL()', 'EXACT', None, 100, {}),
    ('FUNCTION', 'REPLICATE()', 'REPEAT()', 'PATTERN', 'replicate_handler', 90, {'note': 'Negative repeat counts differ between SQL Server and PostgreSQL'}),
    ('FUNCTION', 'SQUARE()', 'POWER(value, 2)', 'PATTERN', 'square_handler', 90, {}),
    ('FUNCTION', 'LOG()', 'LN()', 'PATTERN', 'log_handler', 90, {'note': 'SQL Server LOG defaults to natural logarithm'}),
    ('FUNCTION', 'LOG10()', 'LOG(10, value)', 'PATTERN', 'log10_handler', 90, {}),
    ('FUNCTION', 'CHARINDEX()', 'POSITION()', 'PATTERN', 'charindex_handler', 90, {'note': 'Arguments must be reordered'}),
    ('FUNCTION', 'FORMAT()', 'TO_CHAR()', 'PATTERN', 'format_handler', 80, {
        'handler_options': _format_handler_options(),
    }),
    ('FUNCTION', 'STR()', 'CAST(value AS TEXT)', 'PATTERN', 'str_handler', 80, {
        'handler_options': {
            'unsupported_reason': 'STR formatting includes SQL Server width, rounding, overflow, and right-padding rules; no plain cast is equivalent.',
        },
    }),
    ('SYNTAX', 'TOP', 'LIMIT', 'PATTERN', 'top_handler', 90, {'note': 'Structural query transformation'}),
    ('SYNTAX', 'SYSTEM_TIME', 'PERIOD_FILTER', 'PATTERN', None, 90, {
        'handler_options': {
            'period_start_column': 'valid_from',
            'period_end_column': 'valid_to',
            'predicate_template': (
                '{alias}.{start_column} <= {timestamp} AND '
                '{alias}.{end_column} > {timestamp}'
            ),
            'table_template': (
                '{comment}\n'
                '(SELECT * FROM {table} AS {alias} WHERE {predicate}) AS {alias}'
            ),
            'comment_template': (
                '/*\n'
                ' * PostgreSQL has no built-in FOR SYSTEM_TIME AS OF clause.\n'
                ' * This period-column filter selects the row version valid at\n'
                ' * the requested timestamp. Historical versions must be\n'
                ' * available in this table.\n'
                ' */'
            ),
        },
    }),
    ('SYNTAX', 'OUTPUT INSERTED', 'RETURNING', 'PATTERN', 'output_inserted_handler', 90, {}),
    ('SYNTAX', 'OUTPUT DELETED', 'RETURNING', 'PATTERN', 'output_deleted_handler', 90, {}),
    ('SYNTAX', 'WITH (NOLOCK)', '', 'PATTERN', 'nolock_handler', 90, {'note': 'Remove SQL Server locking hint'}),
    ('SYNTAX', 'WITH (UPDLOCK)', 'FOR UPDATE', 'PATTERN', 'updlock_handler', 80, {}),
    ('SYNTAX', 'WITH (ROWLOCK)', '', 'PATTERN', 'rowlock_handler', 80, {'note': 'Remove or review SQL Server row locking hint'}),
    ('SYNTAX', 'CROSS APPLY', 'CROSS JOIN LATERAL', 'EXACT', None, 100, {}),
    ('SYNTAX', 'OUTER APPLY', 'LEFT JOIN LATERAL', 'EXACT', None, 100, {}),
    ('SYNTAX', 'ALTER VIEW', 'CREATE OR REPLACE VIEW', 'PATTERN', 'alter_view_handler', 90, {}),
    ('SYNTAX', '[identifier]', '"identifier"', 'PATTERN', 'identifier_handler', 90, {}),
    ('SYSTEM_VARIABLE', '@@IDENTITY', 'LASTVAL()', 'EXACT', 'identity_handler', 80, {
        'requires_review': True,
        'semantic_difference': (
            'SQL Server @@IDENTITY returns the last identity generated across all scopes '
            'in the session (including triggers); PostgreSQL checks pg_trigger on the '
            'inserted table to use LASTVAL() when INSERT triggers exist or CURRVAL() on '
            'the table identity sequence otherwise.'
        ),
        'handler_options': {
            'identity_assignment': True,
            'identity_mapping_category': 'IDENTITY_COLUMN',
            'identity_scope': 'session_global_trigger_aware',
            'dynamic_strategy': 'trigger_aware_lastval',
            'target_function': 'LASTVAL',
            'sequence_function': 'CURRVAL',
            'catalog_schema': 'pg_catalog',
            'class_catalog': 'pg_class',
            'namespace_catalog': 'pg_namespace',
            'depend_catalog': 'pg_depend',
            'trigger_catalog': 'pg_trigger',
            'table_relkinds': ['r', 'p'],
            'sequence_relkind': 'S',
            'identity_deptypes': ['i', 'a'],
            'primary_identity_deptype': 'i',
            'excluded_schemas': ['pg_catalog', 'information_schema'],
            'temp_schema_pattern': 'pg_temp%',
            'trigger_disabled_flag': 'D',
            'trigger_insert_mask': 4,
            'boolean_type': 'BOOLEAN',
            'regclass_type': 'REGCLASS',
            'uninitialized_sqlstate': 'object_not_in_prerequisite_state',
            'comment_template': (
                '-- @@IDENTITY checks {trigger_catalog} on the inserted table: uses {target_function}() '
                'when an INSERT trigger exists (to capture trigger-generated identities), '
                'or {sequence_function}() on the table identity sequence otherwise.'
            ),
        },
    }),
    ('SYSTEM_VARIABLE', 'SCOPE_IDENTITY()', 'LASTVAL()', 'EXACT', 'identity_handler', 90, {
        'requires_review': False,
        'handler_options': {
            'identity_assignment': True,
            'identity_mapping_category': 'IDENTITY_COLUMN',
            'identity_scope': 'statement_returning',
            'dynamic_strategy': 'returning_first',
            'target_function': 'LASTVAL',
            'fallback_target': 'LASTVAL()',
            'uninitialized_sqlstate': 'object_not_in_prerequisite_state',
            'comment_template': (
                '-- {identity_name} fallback to {target_function}(): no IDENTITY_COLUMN '
                'metadata for {table}; {target_function}() is session-scoped if triggers '
                'increment other sequences.'
            ),
        },
    }),
    ('IDENTITY_COLUMN', 'dbo.IdentityItems', 'ItemID', 'EXACT', None, 100, {
        'sequence_name': 'dbo.identityitems_itemid_seq',
    }),
    ('IDENTITY_COLUMN', 'dbo.ParentOrders', 'ParentID', 'EXACT', None, 100, {
        'sequence_name': 'dbo.parentorders_parentid_seq',
    }),
    ('IDENTITY_COLUMN', 'dbo.ChildItems', 'ChildID', 'EXACT', None, 100, {
        'sequence_name': 'dbo.childitems_childid_seq',
    }),
    ('IDENTITY_COLUMN', 'dbo.ImportLogs', 'LogID', 'EXACT', None, 100, {
        'sequence_name': 'dbo.importlogs_logid_seq',
    }),
    ('IDENTITY_COLUMN', 'dbo.JobTickets', 'TicketID', 'EXACT', None, 100, {
        'sequence_name': 'dbo.jobtickets_ticketid_seq',
    }),
    ('SEQUENCE', 'dbo.SeqTagID', 'dbo.seqtagid', 'EXACT', None, 100, {}),
    ('SYSTEM_VARIABLE', '@@ROWCOUNT', 'GET DIAGNOSTICS', 'EXACT', None, 90, {
        'requires_handler_actions': True,
        'handler_options': {
            'actions': [
                {
                    'type': 'declare_variable',
                    'name': '_rowcount',
                    'data_type': 'BIGINT',
                },
                {
                    'type': 'replace_source_value',
                    'target_variable': '_rowcount',
                },
                {
                    'type': 'capture_diagnostics',
                    'target_variable': '_rowcount',
                    'diagnostics_item': 'ROW_COUNT',
                    'timing': 'before_read',
                    'statement_template': (
                        'GET DIAGNOSTICS {target_variable} = {diagnostics_item}'
                    ),
                },
            ],
        },
    }),
    ('SYSTEM_VARIABLE', '@@VERSION', 'VERSION()', 'EXACT', None, 100, {}),
    ('SYSTEM_VARIABLE', '@@SPID', 'pg_backend_pid()', 'EXACT', None, 100, {}),
    ('BATCH', 'GO', '', 'EXACT', 'go_handler', 100, {'note': 'SQL Server batch separator; split batches'}),
    ('OUTPUT', 'PRINT', 'RAISE NOTICE', 'PATTERN', 'print_handler', 90, {
        'reverse_supported': True,
        'handler_options': {
            'argument_template': "COALESCE(CAST({value} AS NVARCHAR(MAX)), N'<NULL>')",
            'literal_template': "N'{value}'",
            'escaped_percent_literal': "N'%'",
            'concat_function': 'CONCAT',
            'semantic_warning': {
                'code': 'POSTGRES_RAISE_SEMANTIC_DIFFERENCE',
                'message_template': (
                    'PostgreSQL RAISE {level} was mapped to T-SQL {target}; '
                    'message severity and client behavior differ.'
                ),
            },
        },
    }),
    ('ERROR_HANDLING', 'SELECT INTO STRICT', 'SELECT INTO STRICT', 'PATTERN', 'select_into_strict_handler', 100, {
        'reverse_supported': True,
        'handler_options': {
            'strict_row_count_template': (
                ';\nIF {row_count_expression} <> {expected_count} '
                'THROW {error_number}, \'{message}\', {state}'
            ),
            'row_count_expression': '@@ROWCOUNT',
            'expected_count': 1,
            'error_number': 50000,
            'state': 1,
            'message': 'SELECT INTO STRICT expected exactly one row.',
        },
    }),
    ('DATA_TYPE', 'VARCHAR(MAX)', 'TEXT', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'NVARCHAR(MAX)', 'TEXT', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'VARBINARY(MAX)', 'BYTEA', 'EXACT', None, 100, {}),
    ('DATA_TYPE', 'TIMESTAMP', 'BYTEA', 'EXACT', 'rowversion_handler', 90, {'note': 'MSSQL TIMESTAMP is rowversion, not date/time'}),
    ('DATA_TYPE', 'XML', 'XML', 'EXACT', 'xml_handler', 90, {}),
    ('DATA_TYPE', 'GEOGRAPHY', 'GEOGRAPHY', 'EXACT', 'spatial_type_handler', 80, {}),
    ('DATA_TYPE', 'GEOMETRY', 'GEOMETRY', 'EXACT', 'spatial_type_handler', 80, {}),
    ('FUNCTION', 'COUNT()', 'COUNT()', 'PATTERN', None, 100, {'direct_target': True}),
    ('FUNCTION', 'SUM()', 'SUM()', 'PATTERN', None, 100, {'direct_target': True}),
    ('FUNCTION', 'AVG()', 'AVG()', 'PATTERN', None, 100, {'direct_target': True}),
    ('FUNCTION', 'MIN()', 'MIN()', 'PATTERN', None, 100, {'direct_target': True}),
    ('FUNCTION', 'MAX()', 'MAX()', 'PATTERN', None, 100, {'direct_target': True}),
    ('FUNCTION', 'DATEADD()', 'date + interval', 'PATTERN', 'dateadd_handler', 90, {
        'handler_options': {
            'datepart_aliases': {
                'yy': 'year', 'yyyy': 'year', 'yr': 'year', 'qq': 'quarter', 'q': 'quarter',
                'mm': 'month', 'm': 'month', 'dy': 'day', 'y': 'day', 'dd': 'day', 'd': 'day',
                'wk': 'week', 'ww': 'week', 'hh': 'hour', 'mi': 'minute', 'n': 'minute',
                'ss': 'second', 's': 'second', 'ms': 'millisecond', 'mcs': 'microsecond',
                'doy': 'doy', 'dw': 'dow', 'weekday': 'dow',
            },
            'datepart_units': ['year', 'quarter', 'month', 'day', 'week', 'hour', 'minute', 'second', 'millisecond', 'microsecond', 'doy', 'dow'],
            'collapsed_units': {'doy': 'day', 'dow': 'day'},
            'interval_map': {
                'quarter': "INTERVAL '3 months'",
                'week': "INTERVAL '7 days'",
                'millisecond': "INTERVAL '1 millisecond'",
                'microsecond': "INTERVAL '1 microsecond'",
            },
        },
    }),
    ('FUNCTION', 'DATEDIFF()', 'date/time difference', 'PATTERN', 'datediff_handler', 90, {
        'handler_options': {
            'datepart_aliases': {
                'yy': 'year', 'yyyy': 'year', 'yr': 'year', 'qq': 'quarter', 'q': 'quarter',
                'mm': 'month', 'm': 'month', 'dy': 'day', 'y': 'day', 'dd': 'day', 'd': 'day',
                'wk': 'week', 'ww': 'week', 'hh': 'hour', 'mi': 'minute', 'n': 'minute',
                'ss': 'second', 's': 'second', 'ms': 'millisecond', 'mcs': 'microsecond',
                'doy': 'doy', 'dw': 'dow', 'weekday': 'dow',
            },
            'datepart_units': ['year', 'quarter', 'month', 'day', 'week', 'hour', 'minute', 'second', 'millisecond', 'microsecond', 'doy', 'dow'],
            'epoch_divisors': {
                'hour': 3600,
                'minute': 60,
                'second': 1,
                'millisecond': 0.001,
                'microsecond': 0.000001,
            },
            'target_type': 'INTEGER',
        },
    }),
    ('FUNCTION', 'DATEDIFF_BIG()', 'date/time difference', 'PATTERN', 'datediff_big_handler', 90, {
        'handler_options': {
            'datepart_aliases': {
                'yy': 'year', 'yyyy': 'year', 'yr': 'year', 'qq': 'quarter', 'q': 'quarter',
                'mm': 'month', 'm': 'month', 'dy': 'day', 'y': 'day', 'dd': 'day', 'd': 'day',
                'wk': 'week', 'ww': 'week', 'hh': 'hour', 'mi': 'minute', 'n': 'minute',
                'ss': 'second', 's': 'second', 'ms': 'millisecond', 'mcs': 'microsecond',
                'doy': 'doy', 'dw': 'dow', 'weekday': 'dow',
            },
            'datepart_units': ['year', 'quarter', 'month', 'day', 'week', 'hour', 'minute', 'second', 'millisecond', 'microsecond', 'doy', 'dow'],
            'epoch_divisors': {
                'hour': 3600,
                'minute': 60,
                'second': 1,
                'millisecond': 0.001,
                'microsecond': 0.000001,
            },
            'target_type': 'BIGINT',
        },
    }),
    ('FUNCTION', 'DATEPART()', 'EXTRACT()', 'PATTERN', 'datepart_handler', 90, {
        'handler_options': {
            'datepart_aliases': {
                'yy': 'year', 'yyyy': 'year', 'yr': 'year',
                'qq': 'quarter', 'q': 'quarter',
                'mm': 'month', 'm': 'month',
                'dy': 'day', 'y': 'day', 'dd': 'day', 'd': 'day',
                'wk': 'week', 'ww': 'week',
                'hh': 'hour', 'mi': 'minute', 'n': 'minute',
                'ss': 'second', 's': 'second', 'ms': 'millisecond',
                'mcs': 'microsecond', 'doy': 'doy', 'dw': 'dow',
                'weekday': 'dow',
            },
            'datepart_units': ['year', 'quarter', 'month', 'day', 'week', 'hour', 'minute', 'second', 'millisecond', 'microsecond', 'doy', 'dow'],
        },
    }),
    ('FUNCTION', 'DATENAME()', 'TO_CHAR()', 'PATTERN', 'datename_handler', 90, {
        'handler_options': {
            'datepart_aliases': {
                'yy': 'year', 'yyyy': 'year', 'yr': 'year', 'qq': 'quarter', 'q': 'quarter',
                'mm': 'month', 'm': 'month', 'dy': 'day', 'y': 'day', 'dd': 'day', 'd': 'day',
                'wk': 'week', 'ww': 'week', 'hh': 'hour', 'mi': 'minute', 'n': 'minute',
                'ss': 'second', 's': 'second', 'ms': 'millisecond', 'mcs': 'microsecond',
                'doy': 'doy', 'dw': 'dow', 'weekday': 'dow',
            },
            'datepart_units': ['year', 'quarter', 'month', 'day', 'week', 'hour', 'minute', 'second', 'millisecond', 'microsecond', 'doy', 'dow'],
            'format_function': 'TO_CHAR',
            'datepart_formats': {
                'year': 'YYYY',
                'quarter': 'Q',
                'month': 'FMMonth',
                'day': 'FMDD',
                'doy': 'DDD',
                'dow': 'FMDay',
                'hour': 'HH24',
                'minute': 'MI',
                'second': 'SS',
            },
        },
    }),
    ('FUNCTION', 'EOMONTH()', 'month end date expression', 'PATTERN', 'eomonth_handler', 90, {}),
    ('FUNCTION', 'DATEFROMPARTS()', 'MAKE_DATE()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'TIMEFROMPARTS()', 'MAKE_TIME()', 'PATTERN', 'timefromparts_handler', 90, {}),
    ('FUNCTION', 'ISDATE()', 'date validation', 'PATTERN', 'isdate_handler', 80, {
        'handler_options': {
            'unsupported_reason': 'ISDATE depends on SQL Server language/dateformat and cannot be represented by a generic PostgreSQL cast.',
        },
    }),
    ('FUNCTION', 'ISNUMERIC()', 'numeric input validation', 'PATTERN', 'isnumeric_handler', 90, {
        'handler_options': {
            'validation_function': 'pg_input_is_valid',
            'input_type': 'NUMERIC',
        },
    }),
    ('FUNCTION', 'TRY_CONVERT()', 'safe cast', 'PATTERN', 'try_convert_handler', 90, {
        'handler_options': {
            'validation_function': 'pg_input_is_valid',
            'validation_input_type': 'TEXT',
            'failure_value': 'NULL',
            'styles': {
                # These target-type mappings are usable without source-column
                # metadata. Hijri calendar styles and XML DTD styles are listed
                # explicitly so the handler can report their semantic gap.
                'DATE': {
                    '0': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI AM',
                    '1': 'DATE_FORMAT:MM/DD/YY',
                    '2': 'DATE_FORMAT:YY.MM.DD',
                    '3': 'DATE_FORMAT:DD/MM/YY',
                    '4': 'DATE_FORMAT:DD.MM.YY',
                    '5': 'DATE_FORMAT:DD-MM-YY',
                    '6': 'DATE_FORMAT:DD Mon YY',
                    '7': 'DATE_FORMAT:Mon DD, YY',
                    '8': 'TIMESTAMP_FORMAT:HH24:MI:SS',
                    '9': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI:SS:MS AM',
                    '10': 'DATE_FORMAT:MM-DD-YY',
                    '11': 'DATE_FORMAT:YY/MM/DD',
                    '12': 'DATE_FORMAT:YYMMDD',
                    '13': 'TIMESTAMP_FORMAT:DD Mon YYYY HH24:MI:SS:MS',
                    '14': 'TIMESTAMP_FORMAT:HH24:MI:SS:MS',
                    '20': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS',
                    '21': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS.MS',
                    '22': 'TIMESTAMP_FORMAT:MM/DD/YY HH12:MI:SS AM',
                    '23': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{4}-\d{2}-\d{2}$',
                        'validation_type': 'DATE',
                        'cast_type': 'DATE',
                    },
                    '24': 'TIMESTAMP_FORMAT:HH24:MI:SS',
                    '25': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS.MS',
                    '100': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI AM',
                    '101': 'DATE_FORMAT:MM/DD/YYYY',
                    '102': 'DATE_FORMAT:YYYY.MM.DD',
                    '103': 'DATE_FORMAT:DD/MM/YYYY',
                    '104': 'DATE_FORMAT:DD.MM.YYYY',
                    '105': 'DATE_FORMAT:DD-MM-YYYY',
                    '106': 'DATE_FORMAT:DD Mon YYYY',
                    '107': 'DATE_FORMAT:Mon DD, YYYY',
                    '108': 'TIMESTAMP_FORMAT:HH24:MI:SS',
                    '109': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI:SS:MS AM',
                    '110': 'DATE_FORMAT:MM-DD-YYYY',
                    '111': 'DATE_FORMAT:YYYY/MM/DD',
                    '112': 'DATE_FORMAT:YYYYMMDD',
                    '113': 'TIMESTAMP_FORMAT:DD Mon YYYY HH24:MI:SS:MS',
                    '114': 'TIMESTAMP_FORMAT:HH24:MI:SS:MS',
                    '120': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS',
                    '121': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS.MS',
                    '126': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?$',
                        'validation_type': 'TIMESTAMP',
                        'cast_type': 'TIMESTAMP',
                    },
                    '127': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|[+-]\d{2}:\d{2})$',
                        'validation_type': 'TIMESTAMP WITH TIME ZONE',
                        'cast_type': 'TIMESTAMP WITH TIME ZONE',
                        'normalize': {'pattern': 'Z$', 'replacement': '+00:00'},
                    },
                    '130': 'UNSUPPORTED_HIJRI_STYLE',
                    '131': 'UNSUPPORTED_HIJRI_STYLE',
                },
                'TIMESTAMP': {
                    '0': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI AM',
                    '1': 'TIMESTAMP_FORMAT:MM/DD/YY',
                    '2': 'TIMESTAMP_FORMAT:YY.MM.DD',
                    '3': 'TIMESTAMP_FORMAT:DD/MM/YY',
                    '4': 'TIMESTAMP_FORMAT:DD.MM.YY',
                    '5': 'TIMESTAMP_FORMAT:DD-MM-YY',
                    '6': 'TIMESTAMP_FORMAT:DD Mon YY',
                    '7': 'TIMESTAMP_FORMAT:Mon DD, YY',
                    '8': 'TIMESTAMP_FORMAT:HH24:MI:SS',
                    '9': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI:SS:MS AM',
                    '10': 'TIMESTAMP_FORMAT:MM-DD-YY',
                    '11': 'TIMESTAMP_FORMAT:YY/MM/DD',
                    '12': 'TIMESTAMP_FORMAT:YYMMDD',
                    '13': 'TIMESTAMP_FORMAT:DD Mon YYYY HH24:MI:SS:MS',
                    '14': 'TIMESTAMP_FORMAT:HH24:MI:SS:MS',
                    '20': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS',
                    '21': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS.MS',
                    '22': 'TIMESTAMP_FORMAT:MM/DD/YY HH12:MI:SS AM',
                    '23': 'TIMESTAMP_FORMAT:YYYY-MM-DD',
                    '24': 'TIMESTAMP_FORMAT:HH24:MI:SS',
                    '25': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS.MS',
                    '100': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI AM',
                    '101': 'TIMESTAMP_FORMAT:MM/DD/YYYY',
                    '102': 'TIMESTAMP_FORMAT:YYYY.MM.DD',
                    '103': 'TIMESTAMP_FORMAT:DD/MM/YYYY',
                    '104': 'TIMESTAMP_FORMAT:DD.MM.YYYY',
                    '105': 'TIMESTAMP_FORMAT:DD-MM-YYYY',
                    '106': 'TIMESTAMP_FORMAT:DD Mon YYYY',
                    '107': 'TIMESTAMP_FORMAT:Mon DD, YYYY',
                    '108': 'TIMESTAMP_FORMAT:HH24:MI:SS',
                    '109': 'TIMESTAMP_FORMAT:Mon DD YYYY HH12:MI:SS:MS AM',
                    '110': 'TIMESTAMP_FORMAT:MM-DD-YYYY',
                    '111': 'TIMESTAMP_FORMAT:YYYY/MM/DD',
                    '112': 'TIMESTAMP_FORMAT:YYYYMMDD',
                    '113': 'TIMESTAMP_FORMAT:DD Mon YYYY HH24:MI:SS:MS',
                    '114': 'TIMESTAMP_FORMAT:HH24:MI:SS:MS',
                    '120': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS',
                    '121': 'TIMESTAMP_FORMAT:YYYY-MM-DD HH24:MI:SS.MS',
                    '126': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?$',
                        'validation_type': 'TIMESTAMP',
                        'cast_type': 'TIMESTAMP',
                    },
                    '127': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|[+-]\d{2}:\d{2})$',
                        'validation_type': 'TIMESTAMP WITH TIME ZONE',
                        'cast_type': 'TIMESTAMP WITH TIME ZONE',
                        'normalize': {'pattern': 'Z$', 'replacement': '+00:00'},
                    },
                    '130': 'UNSUPPORTED_HIJRI_STYLE',
                    '131': 'UNSUPPORTED_HIJRI_STYLE',
                },
                'TIMESTAMPTZ': {
                    '127': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|[+-]\d{2}:\d{2})$',
                        'validation_type': 'TIMESTAMP WITH TIME ZONE',
                        'cast_type': 'TIMESTAMP WITH TIME ZONE',
                        'normalize': {'pattern': 'Z$', 'replacement': '+00:00'},
                    },
                },
                'TIME': {
                    '8': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{2}:\d{2}:\d{2}$',
                        'validation_type': 'TIME',
                        'cast_type': 'TIME',
                    },
                    '14': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{2}:\d{2}:\d{2}:\d{3}$',
                        'validation_type': 'TIME',
                        'cast_type': 'TIME',
                        'normalize': {'pattern': r':(\d{3})$', 'replacement': r'.\1'},
                    },
                    '24': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{2}:\d{2}:\d{2}$',
                        'validation_type': 'TIME',
                        'cast_type': 'TIME',
                    },
                    '108': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{2}:\d{2}:\d{2}$',
                        'validation_type': 'TIME',
                        'cast_type': 'TIME',
                    },
                    '114': {
                        'translator': 'VALIDATED_CAST',
                        'input_pattern': r'^\d{2}:\d{2}:\d{2}:\d{3}$',
                        'validation_type': 'TIME',
                        'cast_type': 'TIME',
                        'normalize': {'pattern': r':(\d{3})$', 'replacement': r'.\1'},
                    },
                },
                'XML': {
                    '0': 'UNSUPPORTED_XML_WHITESPACE_STYLE',
                    '1': 'XML_DOCUMENT',
                    '2': 'UNSUPPORTED_XML_DTD_STYLE',
                    '3': 'UNSUPPORTED_XML_DTD_STYLE',
                },
                'BYTEA': {
                    '0': 'BYTEA_TEXT',
                    '1': 'BYTEA_HEX_PREFIX',
                    '2': 'BYTEA_HEX',
                },
                # Float/money -> character, date/time -> character, and
                # binary -> character overlap on target character types. Leave
                # them in source_styles, where variable type metadata disambiguates.
            },
            'source_styles': {
                'DATE_TIME': {
                    '0': 'TO_CHAR:Mon DD YYYY HH12:MI AM',
                    '1': 'TO_CHAR:MM/DD/YY', '2': 'TO_CHAR:YY.MM.DD',
                    '3': 'TO_CHAR:DD/MM/YY', '4': 'TO_CHAR:DD.MM.YY',
                    '5': 'TO_CHAR:DD-MM-YY', '6': 'TO_CHAR:DD Mon YY',
                    '7': 'TO_CHAR:Mon DD, YY', '8': 'TO_CHAR:HH24:MI:SS',
                    '9': 'TO_CHAR:Mon DD YYYY HH12:MI:SS:MS AM',
                    '10': 'TO_CHAR:MM-DD-YY', '11': 'TO_CHAR:YY/MM/DD',
                    '12': 'TO_CHAR:YYMMDD', '13': 'TO_CHAR:DD Mon YYYY HH24:MI:SS:MS',
                    '14': 'TO_CHAR:HH24:MI:SS:MS', '20': 'TO_CHAR:YYYY-MM-DD HH24:MI:SS',
                    '21': 'TO_CHAR:YYYY-MM-DD HH24:MI:SS.MS',
                    '22': 'TO_CHAR:MM/DD/YY HH12:MI:SS AM', '23': 'TO_CHAR:YYYY-MM-DD',
                    '24': 'TO_CHAR:HH24:MI:SS', '25': 'TO_CHAR:YYYY-MM-DD HH24:MI:SS.MS',
                    '100': 'TO_CHAR:Mon DD YYYY HH12:MI AM', '101': 'TO_CHAR:MM/DD/YYYY',
                    '102': 'TO_CHAR:YYYY.MM.DD', '103': 'TO_CHAR:DD/MM/YYYY',
                    '104': 'TO_CHAR:DD.MM.YYYY', '105': 'TO_CHAR:DD-MM-YYYY',
                    '106': 'TO_CHAR:DD Mon YYYY', '107': 'TO_CHAR:Mon DD, YYYY',
                    '108': 'TO_CHAR:HH24:MI:SS',
                    '109': 'TO_CHAR:Mon DD YYYY HH12:MI:SS:MS AM',
                    '110': 'TO_CHAR:MM-DD-YYYY', '111': 'TO_CHAR:YYYY/MM/DD',
                    '112': 'TO_CHAR:YYYYMMDD', '113': 'TO_CHAR:DD Mon YYYY HH24:MI:SS:MS',
                    '114': 'TO_CHAR:HH24:MI:SS:MS', '120': 'TO_CHAR:YYYY-MM-DD HH24:MI:SS',
                    '121': 'TO_CHAR:YYYY-MM-DD HH24:MI:SS.MS',
                    '126': 'TO_CHAR:YYYY-MM-DD"T"HH24:MI:SS.MS',
                    '127': 'TO_CHAR:YYYY-MM-DD"T"HH24:MI:SS.MSOF',
                    '130': 'UNSUPPORTED_HIJRI_STYLE', '131': 'UNSUPPORTED_HIJRI_STYLE',
                },
                'FLOAT_REAL': {
                    '0': {
                        'translator': 'FLOAT_STYLE',
                        'significant_digits': 6,
                        'notation': 'AUTO',
                        'scientific_min_abs': 0.0001,
                        'scientific_max_abs': 1000000,
                        'exponent_digits': 3,
                    },
                    '1': {
                        'translator': 'FLOAT_STYLE',
                        'significant_digits': 8,
                        'notation': 'SCIENTIFIC',
                        'exponent_digits': 3,
                    },
                    '2': {
                        'translator': 'FLOAT_STYLE',
                        'significant_digits': 16,
                        'notation': 'SCIENTIFIC',
                        'exponent_digits': 3,
                    },
                    '3': {
                        'translator': 'FLOAT_STYLE',
                        'significant_digits': 17,
                        'notation': 'SCIENTIFIC',
                        'exponent_digits': 3,
                    },
                    '126': {
                        'translator': 'FLOAT_STYLE',
                        'significant_digits': 6,
                        'notation': 'AUTO',
                        'scientific_min_abs': 0.0001,
                        'scientific_max_abs': 1000000,
                        'exponent_digits': 3,
                    },
                    '128': {
                        'translator': 'FLOAT_STYLE',
                        'significant_digits': 6,
                        'notation': 'AUTO',
                        'scientific_min_abs': 0.0001,
                        'scientific_max_abs': 1000000,
                        'exponent_digits': 3,
                    },
                    '129': {
                        'translator': 'FLOAT_STYLE',
                        'significant_digits': 6,
                        'notation': 'AUTO',
                        'scientific_min_abs': 0.0001,
                        'scientific_max_abs': 1000000,
                        'exponent_digits': 3,
                    },
                },
                'MONEY': {
                    '0': 'TO_CHAR:FM999999999999990.00',
                    '1': 'TO_CHAR:FM999,999,999,999,990.00',
                    '2': 'TO_CHAR:FM999999999999990.0000',
                    '126': 'TO_CHAR:FM999999999999990.0000',
                },
                'BINARY': {
                    '0': 'BYTEA_TO_TEXT',
                    '1': 'BYTEA_TO_HEX_PREFIX',
                    '2': 'BYTEA_TO_HEX',
                },
            },
        },
    }),
    ('FUNCTION', 'TRY_CAST()', 'safe cast', 'PATTERN', 'try_cast_handler', 90, {
        'handler_options': {
            'validation_function': 'pg_input_is_valid',
            'validation_input_type': 'TEXT',
            'failure_value': 'NULL',
        },
    }),
    ('FUNCTION', 'CHOOSE()', 'CASE', 'PATTERN', 'choose_handler', 90, {
        'handler_options': {
            'target_kind': 'CASE',
            'index_base': 1,
            'index_type': 'INTEGER',
            'out_of_range': 'NULL',
        },
    }),
    ('FUNCTION', 'QUOTENAME()', 'identifier quoting', 'PATTERN', 'quotename_handler', 90, {
        'handler_options': {
            'allowed_delimiters': ['"', '[', ']'],
            'max_length': 128,
            'identifier_quoting_function': 'QUOTE_IDENT',
        },
    }),
    ('FUNCTION', 'PATINDEX()', 'regex matching', 'PATTERN', 'patindex_handler', 90, {
        'handler_options': {
            'substring_function': 'STRPOS',
            'regex_function': 'REGEXP_INSTR',
            'result_type': 'INTEGER',
            'regex_flags': '',
            'case_insensitive': False,
        },
    }),
    ('FUNCTION', 'STUFF()', 'substring replacement', 'PATTERN', 'stuff_handler', 90, {}),
    ('FUNCTION', 'LEFT()', 'LEFT()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'RIGHT()', 'RIGHT()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'SUBSTRING()', 'SUBSTRING()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'TRIM()', 'TRIM()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'STRING_AGG()', 'STRING_AGG()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'STRING_SPLIT()', 'STRING_TO_ARRAY()', 'PATTERN', 'string_split_handler', 90, {}),
    ('FUNCTION', 'CONCAT_WS()', 'CONCAT_WS()', 'PATTERN', None, 100, {}),
    ('FUNCTION', 'JSON_VALUE()', 'JSON extraction', 'PATTERN', 'json_value_handler', 90, {}),
    ('FUNCTION', 'JSON_QUERY()', 'JSON extraction', 'PATTERN', 'json_query_handler', 90, {}),
    ('FUNCTION', 'JSON_MODIFY()', 'JSON update expression', 'PATTERN', 'json_modify_handler', 90, {}),
    ('FUNCTION', 'STRING_ESCAPE()', 'JSON string escaping', 'PATTERN', 'string_escape_handler', 90, {}),
    ('FUNCTION', 'XACT_STATE()', 'exception-block transaction-state guard', 'PATTERN', 'xact_state_handler', 90, {
        'handler_options': {
            'catch_guard_patterns': [
                r'\bXACT_STATE\s*\(\s*\)\s*(?:=\s*-1|<>\s*0|!=\s*0)',
            ],
            'unsupported_outside_guard_reason': (
                'XACT_STATE() tri-state transaction status cannot be safely translated '
                'outside a pure CATCH rollback guard in PostgreSQL.'
            ),
        },
    }),
    ('FUNCTION', 'HASHBYTES()', 'digest()', 'PATTERN', 'hashbytes_handler', 90, {
        'handler_options': {
            'target_function': 'DIGEST',
            'algorithms': {
                'MD5': 'md5',
                'SHA': 'sha1',
                'SHA1': 'sha1',
                'SHA2_256': 'sha256',
                'SHA2_512': 'sha512',
            },
        },
    }),
    ('FUNCTION', 'NEWSEQUENTIALID()', 'UUID generation', 'PATTERN', 'newsequentialid_handler', 80, {
        'handler_options': {
            'unsupported_reason': 'NEWSEQUENTIALID is restricted to SQL Server defaults and has no equivalent sequential PostgreSQL UUID generator.',
        },
    }),
    ('SYNTAX', 'OFFSET FETCH', 'OFFSET LIMIT', 'PATTERN', 'pagination_handler', 100, {}),
    ('SYNTAX', 'EXEC', 'CALL / dynamic SQL', 'PATTERN', 'exec_handler', 90, {}),
    ('SYNTAX', 'EXEC sp_executesql', 'dynamic SQL', 'PATTERN', 'sp_executesql_handler', 90, {}),
    ('SYNTAX', 'PIVOT', 'conditional aggregation', 'PATTERN', 'pivot_handler', 90, {}),
    ('SYNTAX', 'UNPIVOT', 'LATERAL VALUES / UNION ALL', 'PATTERN', 'unpivot_handler', 90, {}),
    ('SYNTAX', 'TABLESAMPLE', 'SYSTEM', 'PATTERN', 'tablesample_handler', 90, {
        'handler_options': {
            'default_method': 'SYSTEM',
            'default_unit': 'PERCENT',
            'rows_behavior': 'error',
        },
    }),
    ('SYNTAX', 'WITH CTE AS', 'WITH CTE AS', 'PATTERN', 'cte_handler', 100, {}),
    ('SYNTAX', '#temp_table', 'TEMP TABLE', 'PATTERN', 'temp_table_handler', 90, {}),
    ('SYNTAX', '@table_variable', 'temporary table / equivalent', 'PATTERN', 'table_variable_handler', 80, {}),
    ('SYNTAX', 'FOR XML PATH', 'XML aggregation', 'PATTERN', 'for_xml_handler', 90, {}),
    ('SYSTEM_VARIABLE', '@@TRANCOUNT', 'transaction state', 'EXACT', 'trancount_handler', 80, {
        'requires_handler_actions': True,
        'handler_options': {
            'actions': [
                {
                    'type': 'remove_guarded_statement',
                    'scope': 'catch_body',
                    'guard_source': '@@TRANCOUNT',
                    'guard_pattern': r'(?<![\w$@#])\(?\s*@@TRANCOUNT\s*\)?\s*(?:>\s*0|>=\s*1|<>\s*0|!=\s*0)',
                    'statement_keyword': 'ROLLBACK',
                    'optional': True,
                },
            ],
        },
    }),
    ('SYSTEM_VARIABLE', '@@ERROR', 'exception handling', 'EXACT', 'error_handler', 80, {
        'requires_handler_actions': True,
        'handler_options': {
            'actions': [
                {
                    'type': 'convert_error_status_guard',
                    'source_value': '@@ERROR',
                    'nonzero_patterns': [
                        r'(?<![\w$@#])\(\s*@@ERROR\s*\)\s*(?:<>|!=|>)\s*0(?![\w$])',
                        r'(?<![\w$@#])@@ERROR\s*(?:<>|!=|>)\s*0(?![\w$])',
                        r'(?<![\w$@#])0\s*(?:<>|!=|<)\s*\(\s*@@ERROR\s*\)(?![\w$])',
                        r'(?<![\w$@#])0\s*(?:<>|!=|<)\s*@@ERROR(?![\w$])',
                    ],
                    'zero_patterns': [
                        r'(?<![\w$@#])\(\s*@@ERROR\s*\)\s*=\s*0(?![\w$])',
                        r'(?<![\w$@#])@@ERROR\s*=\s*0(?![\w$])',
                        r'(?<![\w$@#])0\s*=\s*\(\s*@@ERROR\s*\)(?![\w$])',
                        r'(?<![\w$@#])0\s*=\s*@@ERROR(?![\w$])',
                    ],
                    'exception_clause': 'EXCEPTION WHEN OTHERS THEN',
                    'omit_tx_actions_in_guard': ['BEGIN', 'COMMIT', 'ROLLBACK'],
                },
            ],
        },
        'semantic_difference': (
            'SQL Server @@ERROR checks are converted to PostgreSQL BEGIN ... EXCEPTION WHEN OTHERS '
            'blocks; explicit ROLLBACK/COMMIT statements tied to the guard are omitted because '
            'PostgreSQL subtransactions roll back automatically on error and forbid transaction control inside EXCEPTION blocks.'
        ),
    }),
    ('SYSTEM_VARIABLE', '@@LANGUAGE', 'session locale/configuration', 'EXACT', 'language_handler', 80, {}),
    ('SYSTEM_VARIABLE', '@@DATEFIRST', 'week configuration', 'EXACT', 'datefirst_handler', 80, {}),
    ('SYSTEM_VARIABLE', '@@NESTLEVEL', 'call depth strategy', 'EXACT', 'nestlevel_handler', 80, {}),
    ('SYSTEM_VARIABLE', 'SESSION_CONTEXT()', 'current_setting()', 'PATTERN', 'session_context_handler', 90, {}),
    ('EXPRESSION', 'STRING CONCATENATION (+)', '||', 'PATTERN', 'string_concat_handler', 90, {}),
    ('EXPRESSION', 'CAST()', 'CAST()', 'PATTERN', None, 100, {}),
    ('EXPRESSION', 'CONVERT()', 'CAST() / TO_CHAR()', 'PATTERN', 'convert_handler', 90, {
        'handler_options': {
            'character_types': [
                'CHAR', 'CHARACTER', 'VARCHAR', 'CHARACTER VARYING',
                'NCHAR', 'NVARCHAR', 'TEXT',
            ],
            'format_function': 'TO_CHAR',
            'style_formats': {
                '120': 'YYYY-MM-DD HH24:MI:SS',
            },
        },
    }),
    ('EXPRESSION', 'CASE', 'CASE', 'PATTERN', 'case_handler', 100, {}),
    ('EXPRESSION', 'NOT IN', 'NOT IN with NULL review', 'PATTERN', 'null_semantics_handler', 90, {}),
    ('CONSTRAINT', 'DEFAULT GETDATE()', 'DEFAULT CURRENT_TIMESTAMP', 'PATTERN', 'default_handler', 90, {}),
    ('CONSTRAINT', 'DEFAULT NEWID()', 'DEFAULT gen_random_uuid()', 'PATTERN', 'default_handler', 90, {}),
    ('CONSTRAINT', 'IDENTITY(seed, increment)', 'GENERATED AS IDENTITY', 'PATTERN', 'identity_handler', 90, {}),
    ('CONSTRAINT', 'ON DELETE CASCADE', 'ON DELETE CASCADE', 'EXACT', None, 100, {}),
    ('CONSTRAINT', 'ON UPDATE CASCADE', 'ON UPDATE CASCADE', 'EXACT', None, 100, {}),
    ('INDEX', 'CLUSTERED INDEX', 'index without clustered property', 'PATTERN', 'index_handler', 80, {}),
    ('INDEX', 'NONCLUSTERED INDEX', 'CREATE INDEX', 'PATTERN', 'index_handler', 90, {}),
    ('INDEX', 'INCLUDE (columns)', 'covering index strategy', 'PATTERN', 'include_index_handler', 90, {}),
    ('INDEX', 'FILTERED INDEX WHERE', 'partial index', 'PATTERN', 'filtered_index_handler', 90, {}),
    ('DDL', 'ALTER COLUMN', 'ALTER COLUMN', 'PATTERN', 'alter_column_handler', 90, {}),
    ('DDL', 'DROP COLUMN', 'DROP COLUMN', 'PATTERN', 'drop_column_handler', 90, {}),
    ('DDL', 'ADD CONSTRAINT', 'ADD CONSTRAINT', 'PATTERN', 'constraint_handler', 90, {}),
    ('PROCEDURE', 'CREATE PROCEDURE', 'CREATE PROCEDURE', 'CONTEXT', 'procedure_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PROCEDURE', 'ALTER PROCEDURE', 'CREATE OR REPLACE PROCEDURE', 'PATTERN', 'alter_procedure_handler', 100, {}),
    ('PROCEDURE', 'EXEC procedure_name', 'CALL procedure_name', 'PATTERN', 'procedure_call_handler', 100, {}),
    ('PROCEDURE', 'OUTPUT parameter', 'OUT or INOUT parameter', 'CONTEXT', 'procedure_output_parameter_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PROCEDURE', 'RETURN integer', 'procedure return-code strategy', 'PATTERN', 'procedure_return_handler', 90, {}),
    ('PROCEDURE', 'DEFAULT parameter', 'DEFAULT parameter', 'PATTERN', 'procedure_default_handler', 90, {}),
    ('PROCEDURE', 'multiple result sets', 'refcursor/output strategy', 'PATTERN', 'procedure_result_handler', 90, {}),
    ('PROCEDURE', 'named parameters', 'named procedure arguments', 'PATTERN', 'named_argument_handler', 90, {}),
    ('PROCEDURE', 'WITH RECOMPILE', 'remove / deployment-time tuning review', 'CONTEXT', 'recompile_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PROCEDURE', 'WITH ENCRYPTION', 'unsupported/review', 'PATTERN', 'procedure_encryption_handler', 70, {}),
    ('CONTROL_FLOW', 'IF...ELSE', 'IF...ELSE', 'PATTERN', 'if_handler', 100, {}),
    ('CONTROL_FLOW', 'WHILE', 'WHILE ... LOOP', 'CONTEXT', 'while_conversion', 40, {'level': 4, 'auto_convert': False}),
    ('CONTROL_FLOW', 'BREAK', 'EXIT', 'CONTEXT', 'break_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CONTROL_FLOW', 'CONTINUE', 'CONTINUE', 'CONTEXT', 'continue_conversion', 30, {'level': 4, 'auto_convert': False}),
    ('CONTROL_FLOW', 'RETURN', 'RETURN; (procedure exit)', 'CONTEXT', 'return_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Review value-returning SQL Server procedure RETURN status; PostgreSQL procedure RETURN exits without returning a value.'}),
    ('CONTROL_FLOW', 'GOTO label', 'block/loop rewrite', 'CONTEXT', 'goto_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CONTROL_FLOW', 'WAITFOR DELAY', 'pg_sleep(seconds)', 'CONTEXT', 'waitfor_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CONTROL_FLOW', 'WAITFOR TIME', 'scheduled wait strategy', 'PATTERN', 'waitfor_time_handler', 70, {}),
    ('CURSOR', 'DECLARE CURSOR', 'DECLARE cursor', 'CONTEXT', 'cursor_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CURSOR', 'CURSOR FOR SELECT', 'cursor query', 'PATTERN', 'cursor_query_handler', 100, {}),
    ('CURSOR', 'OPEN cursor', 'OPEN cursor', 'PATTERN', 'cursor_open_handler', 100, {}),
    ('CURSOR', 'FETCH NEXT', 'FETCH', 'CONTEXT', 'cursor_fetch_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CURSOR', '@@FETCH_STATUS', 'fetch status variable', 'PATTERN', 'fetch_status_handler', 100, {}),
    ('CURSOR', 'CLOSE cursor', 'CLOSE cursor', 'CONTEXT', 'cursor_close_conversion', 40, {'level': 4, 'auto_convert': False}),
    ('CURSOR', 'DEALLOCATE cursor', 'CLOSE / cleanup cursor', 'CONTEXT', 'cursor_deallocate_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CURSOR', 'LOCAL FAST_FORWARD', 'cursor options conversion', 'PATTERN', 'cursor_options_handler', 90, {}),
    ('CURSOR', 'SCROLL cursor', 'scroll cursor', 'PATTERN', 'scroll_cursor_handler', 80, {}),
    ('CURSOR', 'CURSOR FOR UPDATE', 'cursor FOR UPDATE', 'PATTERN', 'cursor_update_handler', 90, {}),
    ('DYNAMIC_SQL', 'EXEC(@sql)', 'EXECUTE sql', 'PATTERN', 'dynamic_exec_handler', 100, {}),
    ('DYNAMIC_SQL', 'sp_executesql', 'EXECUTE USING', 'PATTERN', 'sp_executesql_handler', 100, {}),
    ('DYNAMIC_SQL', 'dynamic parameters', 'USING parameters', 'PATTERN', 'dynamic_parameter_handler', 100, {}),
    ('DYNAMIC_SQL', 'dynamic identifiers', "format('%I', identifier)", 'PATTERN', 'dynamic_identifier_handler', 90, {}),
    ('DYNAMIC_SQL', 'dynamic literals', "format('%L', value)", 'PATTERN', 'dynamic_literal_handler', 90, {}),
    ('DYNAMIC_SQL', 'dynamic SQL concatenation', 'safe format/parameterization', 'PATTERN', 'dynamic_concat_handler', 100, {}),
    ('DYNAMIC_SQL', 'dynamic ORDER BY', 'validated identifier formatting', 'PATTERN', 'dynamic_order_handler', 90, {}),
    ('TRANSACTION', 'BEGIN TRANSACTION', 'BEGIN', 'CONTEXT', 'transaction_begin_conversion', 80, {
        'level': 3,
        'auto_convert': True,
        'requires_review': False,
        'handler_options': {
            'tx_action': 'BEGIN',
            'nested_mode': 'flatten_nested_transaction',
        },
    }),
    ('TRANSACTION', 'COMMIT TRANSACTION', 'COMMIT', 'CONTEXT', 'transaction_commit_conversion', 80, {
        'level': 3,
        'auto_convert': True,
        'requires_review': False,
        'handler_options': {
            'tx_action': 'COMMIT',
            'nested_mode': 'commit_outermost_only',
        },
    }),
    ('TRANSACTION', 'ROLLBACK TRANSACTION', 'ROLLBACK', 'CONTEXT', 'transaction_rollback_conversion', 80, {
        'level': 3,
        'auto_convert': True,
        'requires_review': False,
        'handler_options': {
            'tx_action': 'ROLLBACK',
            'pre_cursor_subtransaction': True,
            'subtransaction_sqlstate': 'PTX01',
        },
    }),
    ('TRANSACTION', 'SAVE TRANSACTION', 'BEGIN ... EXCEPTION (lexical subtransaction)', 'CONTEXT', 'savepoint_conversion', 75, {
        'level': 3,
        'auto_convert': True,
        'requires_review': False,
        'handler_options': {
            'tx_action': 'SAVEPOINT',
            'supported': True,
            'strategy': 'subtransaction_exception_block',
            'sqlstate_prefix': 'PS',
            'reason_code': 'SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL',
        },
    }),
    ('TRANSACTION', 'ROLLBACK TO SAVEPOINT', 'RAISE SQLSTATE (subtransaction rollback)', 'PATTERN', 'rollback_savepoint_handler', 80, {
        'handler_options': {
            'tx_action': 'ROLLBACK_SAVEPOINT',
            'supported': True,
            'strategy': 'subtransaction_exception_block',
            'sqlstate_prefix': 'PS',
            'reason_code': 'SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL',
        },
    }),
    ('TRANSACTION', 'nested transaction', 'flattened outermost-commit transaction', 'CONTEXT', 'nested_transaction_conversion', 75, {
        'level': 3,
        'auto_convert': True,
        'requires_review': False,
        'handler_options': {
            'supported': True,
            'strategy': 'flatten_nested_transaction',
        },
        'semantic_difference': 'Inner BEGIN/COMMIT are flattened into PostgreSQL outer transaction scope without premature commit.',
    }),
    ('TRANSACTION', 'distributed transaction', 'distributed transaction review', 'PATTERN', 'distributed_transaction_handler', 70, {}),
    ('TRANSACTION', 'implicit transaction mode', 'transaction mode review', 'PATTERN', 'implicit_transaction_handler', 80, {}),
    ('ERROR_HANDLING', 'TRY...CATCH', 'BEGIN...EXCEPTION', 'PATTERN', 'try_catch_handler', 100, {
        'handler_options': {
            'target_handler': 'EXCEPTION WHEN OTHERS',
        },
    }),
    ('ERROR_HANDLING', 'THROW', 'RAISE EXCEPTION USING MESSAGE / RAISE', 'CONTEXT', 'throw_handler', 100, {
        'handler_options': {
            'new_error_target': 'RAISE EXCEPTION USING MESSAGE',
            'rethrow_target': 'RAISE',
            'message_only': True,
            'discarded_fields': ['error_number', 'state'],
        },
        'level': 3,
        'auto_convert': True,
        'requires_review': False,
    }),
    ('ERROR_HANDLING', 'RAISERROR', 'RAISE', 'CONTEXT', 'raiserror_handler', 90, {
        'level': 4,
        'auto_convert': True,
        'requires_review': False,
        'semantic_difference': 'Severity, state, formatting, and NOWAIT behavior are not one-to-one.',
        'handler_options': {
            'exception_target': 'RAISE EXCEPTION',
            'notice_target': 'RAISE NOTICE',
            'exception_min_severity': 11,
            'exception_max_severity': 18,
            'notice_max_severity': 10,
            'message_placeholder': '%',
            'printf_specifier_pattern': r'%(?:[-+# 0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?(?:h|l|ll|I|I32|I64)?[diouxXscpgGeEfFaAn])',
            'unsupported_with_options': ['NOWAIT', 'SETERROR'],
        },
    }),
    ('ERROR_HANDLING', 'ERROR_MESSAGE()', 'SQLERRM', 'CONTEXT', 'error_message_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('ERROR_HANDLING', 'ERROR_NUMBER()', 'SQLSTATE / exception diagnostics', 'CONTEXT', 'error_number_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('ERROR_HANDLING', 'ERROR_LINE()', 'diagnostics / source tracking', 'CONTEXT', 'error_line_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('ERROR_HANDLING', '@@ROWCOUNT', 'ROW_COUNT', 'EXACT', None, 100, {
        'reverse_supported': True,
        'tsql_expression': '@@ROWCOUNT',
    }),
    ('ERROR_HANDLING', 'PG_DIAGNOSTIC_MESSAGE', 'MESSAGE_TEXT', 'EXACT', None, 100, {
        'reverse_supported': True,
        'tsql_expression': 'ERROR_MESSAGE()',
    }),
    ('ERROR_HANDLING', 'PG_DIAGNOSTIC_SQLSTATE', 'RETURNED_SQLSTATE', 'EXACT', None, 100, {
        'reverse_supported': True,
        'tsql_expression': 'CAST(ERROR_NUMBER() AS NVARCHAR(20))',
        'requires_review': True,
        'semantic_difference': 'SQL Server error numbers are not PostgreSQL SQLSTATE values.',
    }),
    ('ERROR_HANDLING', 'PG_DIAGNOSTIC_EXCEPTION_CONTEXT', 'PG_EXCEPTION_CONTEXT', 'EXACT', None, 100, {
        'reverse_supported': True,
        'tsql_expression': 'ERROR_PROCEDURE()',
        'requires_review': True,
        'semantic_difference': 'T-SQL ERROR_PROCEDURE() does not reproduce PostgreSQL exception context.',
    }),
    ('ERROR_HANDLING', 'PG_DIAGNOSTIC_CONTEXT', 'PG_CONTEXT', 'EXACT', None, 100, {
        'reverse_supported': True,
        'tsql_expression': 'ERROR_PROCEDURE()',
        'requires_review': True,
        'semantic_difference': 'T-SQL ERROR_PROCEDURE() does not reproduce PostgreSQL execution context.',
    }),
    ('ERROR_HANDLING', 'PG_DIAGNOSTIC_EXCEPTION_DETAIL', 'PG_EXCEPTION_DETAIL', 'EXACT', None, 100, {
        'reverse_supported': True,
        'tsql_expression': 'ERROR_MESSAGE()',
        'requires_review': True,
        'semantic_difference': 'T-SQL does not expose PostgreSQL exception detail separately.',
    }),
    ('ERROR_HANDLING', 'PG_DIAGNOSTIC_EXCEPTION_HINT', 'PG_EXCEPTION_HINT', 'EXACT', None, 100, {
        'reverse_supported': True,
        'tsql_expression': 'ERROR_MESSAGE()',
        'requires_review': True,
        'semantic_difference': 'T-SQL does not expose PostgreSQL exception hint separately.',
    }),
    ('ERROR_HANDLING', 'ERROR_PROCEDURE()', 'context tracking', 'PATTERN', 'error_procedure_handler', 90, {}),
    ('ERROR_HANDLING', 'XACT_STATE()', 'transaction state strategy', 'PATTERN', 'xact_state_handler', 90, {}),
    ('ERROR_HANDLING', 'SET XACT_ABORT ON', 'exception/transaction handling', 'PATTERN', 'xact_abort_handler', 90, {'skip_generation': True}),
    ('ERROR_HANDLING', 'SET XACT_ABORT OFF', 'exception/transaction handling', 'PATTERN', 'xact_abort_handler', 90, {'skip_generation': True}),
    ('TRIGGER', 'AFTER INSERT', 'AFTER INSERT', 'PATTERN', 'after_insert_trigger_handler', 100, {}),
    ('TRIGGER', 'AFTER UPDATE', 'AFTER UPDATE', 'PATTERN', 'after_update_trigger_handler', 100, {}),
    ('TRIGGER', 'AFTER DELETE', 'AFTER DELETE', 'PATTERN', 'after_delete_trigger_handler', 100, {}),
    ('TRIGGER', 'INSTEAD OF', 'INSTEAD OF', 'PATTERN', 'instead_of_trigger_handler', 100, {}),
    ('TRIGGER', 'INSERTED', 'NEW', 'PATTERN', 'inserted_handler', 100, {}),
    ('TRIGGER', 'DELETED', 'OLD', 'PATTERN', 'deleted_handler', 100, {}),
    ('TRIGGER', 'multi-row trigger', 'set-based trigger logic', 'PATTERN', 'multirow_trigger_handler', 100, {}),
    ('TRIGGER', 'DISABLE TRIGGER', 'ALTER TABLE DISABLE TRIGGER', 'PATTERN', 'trigger_state_handler', 90, {}),
    ('TRIGGER', 'ENABLE TRIGGER', 'ALTER TABLE ENABLE TRIGGER', 'PATTERN', 'trigger_state_handler', 90, {}),
    ('TRIGGER', 'nested triggers', 'nested trigger behavior review', 'PATTERN', 'nested_trigger_handler', 80, {}),
    ('TRIGGER', 'recursive trigger', 'recursive trigger strategy', 'PATTERN', 'recursive_trigger_handler', 80, {}),
    ('TRIGGER', 'TRIGGER_NESTLEVEL()', 'trigger depth strategy', 'PATTERN', 'trigger_nestlevel_handler', 80, {}),
    ('TEMP_TABLE', '#local_temp', 'CREATE TEMP TABLE', 'PATTERN', 'local_temp_handler', 100, {
        'reverse_supported': True,
        'reverse_temp_table': {
            'cleanup_template': 'DROP TABLE IF EXISTS {table_name};',
            'cleanup_comment_template': '-- PostgreSQL temp table {table_name} has no ON COMMIT DROP clause; added procedure-end cleanup for the SQL Server local temp table.',
        },
        'on_commit': 'DROP',
        'drop_before_create': True,
        'message_lines': [
            'Converted SQL Server local temp table #{name} to a PostgreSQL temp table.',
            'It is dropped at transaction commit.',
        ],
    }),
    ('TEMP_TABLE', '##global_temp', 'CREATE TEMP TABLE', 'PATTERN', 'global_temp_handler', 80, {
        'on_commit': 'DROP',
        'drop_before_create': True,
        'message_lines': [
            'PostgreSQL does not support SQL Server global temp tables.',
            'Converted ##{name} to session-local temp table {name}.',
            'Other sessions cannot access it; it is dropped at transaction commit.',
        ],
    }),
    ('TEMP_TABLE', '@table_variable', 'CREATE TEMP TABLE', 'PATTERN', 'table_variable_handler', 90, {
        'on_commit': 'DROP',
        'drop_before_create': True,
    }),
    ('TEMP_TABLE', 'temp table index', 'temporary index', 'PATTERN', 'temp_index_handler', 90, {}),
    ('TEMP_TABLE', 'temp table scope', 'session/transaction lifecycle', 'PATTERN', 'temp_scope_handler', 90, {}),
    ('TEMP_TABLE', 'temp table DROP', 'DROP TABLE IF EXISTS', 'PATTERN', 'temp_drop_handler', 100, {}),
    ('TEMP_TABLE', 'temp table SELECT INTO', 'CREATE TEMP TABLE AS', 'PATTERN', 'temp_select_into_handler', 90, {}),
    ('TEMP_TABLE', 'temp table constraints', 'temporary table constraints', 'PATTERN', 'temp_constraint_handler', 90, {}),
    ('CTE', 'recursive CTE', 'WITH RECURSIVE', 'CONTEXT', 'recursive_cte_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CTE', 'MAXRECURSION', 'recursion termination logic', 'PATTERN', 'maxrecursion_handler', 90, {}),
    ('CTE', 'recursive hierarchy traversal', 'recursive query', 'PATTERN', 'hierarchy_handler', 100, {}),
    ('CTE', 'recursive cycle detection', 'cycle detection strategy', 'PATTERN', 'recursive_cycle_handler', 90, {}),
    ('WINDOW', 'OVER(PARTITION BY)', 'OVER(PARTITION BY)', 'PATTERN', 'partition_handler', 100, {}),
    ('WINDOW', 'ROWS BETWEEN', 'ROWS BETWEEN', 'PATTERN', 'window_frame_handler', 100, {}),
    ('WINDOW', 'ROW_NUMBER()', 'ROW_NUMBER()', 'EXACT', None, 100, {}),
    ('WINDOW', 'RANK()', 'RANK()', 'EXACT', None, 100, {}),
    ('WINDOW', 'DENSE_RANK()', 'DENSE_RANK()', 'EXACT', None, 100, {}),
    ('WINDOW', 'NTILE()', 'NTILE()', 'PATTERN', None, 100, {}),
    ('WINDOW', 'LAG()', 'LAG()', 'PATTERN', None, 100, {}),
    ('WINDOW', 'LEAD()', 'LEAD()', 'PATTERN', None, 100, {}),
    ('WINDOW', 'WITH TIES', 'tie preserving logic', 'PATTERN', 'ties_handler', 90, {}),
    ('WINDOW', 'GROUPING SETS', 'GROUPING SETS', 'PATTERN', 'grouping_sets_handler', 100, {}),
    ('WINDOW', 'ROLLUP', 'ROLLUP', 'PATTERN', None, 100, {}),
    ('WINDOW', 'CUBE', 'CUBE', 'PATTERN', None, 100, {}),
    ('WINDOW', 'window named definition', 'WINDOW clause', 'PATTERN', 'named_window_handler', 90, {}),
    ('SECURITY', 'GRANT EXECUTE', 'GRANT EXECUTE', 'PATTERN', 'grant_handler', 100, {}),
    ('SECURITY', 'GRANT SELECT', 'GRANT SELECT', 'PATTERN', None, 100, {}),
    ('SECURITY', 'DENY', 'REVOKE/privilege strategy', 'PATTERN', 'deny_handler', 90, {}),
    ('SECURITY', 'REVOKE', 'REVOKE', 'PATTERN', None, 100, {}),
    ('SECURITY', 'EXECUTE AS', 'role switching strategy', 'PATTERN', 'execute_as_handler', 90, {}),
    ('SECURITY', 'USER WITHOUT LOGIN', 'role strategy', 'PATTERN', 'user_without_login_handler', 80, {}),
    ('SECURITY', 'ownership chaining', 'explicit grants / security-definer review', 'CONTEXT', 'ownership_chain_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SECURITY', 'application role', 'role strategy', 'PATTERN', 'application_role_handler', 80, {}),
    ('SEQUENCE', 'CREATE SEQUENCE', 'CREATE SEQUENCE', 'PATTERN', 'sequence_handler', 100, {}),
    ('SEQUENCE', 'NEXT VALUE FOR', 'nextval()', 'PATTERN', 'next_value_handler', 100, {
        'handler_options': {
            'sequence_value': True,
            'sequence_mapping_category': 'SEQUENCE',
            'target_template': "nextval('{sequence_name}')",
        },
    }),
    ('SEQUENCE', 'IDENT_CURRENT()', 'sequence lookup strategy', 'PATTERN', 'ident_current_handler', 90, {
        'requires_review': True,
        'semantic_difference': (
            'SQL Server IDENT_CURRENT(table) is table-wide and cross-session; PostgreSQL '
            'resolves the table identity/serial sequence via pg_catalog.pg_sequences.last_value '
            '(NULL when uninitialized), which is cross-session but differs for unowned '
            'custom DEFAULT sequences or cached sequence gaps.'
        ),
        'handler_options': {
            'identity_assignment': True,
            'identity_lookup': 'dynamic_catalog_sequence',
            'identity_mapping_category': 'IDENTITY_COLUMN',
            'sequence_metadata_field': 'sequence_name',
            'null_target_type': 'BIGINT',
            'catalog_schema': 'pg_catalog',
            'sequences_catalog': 'pg_sequences',
            'class_catalog': 'pg_class',
            'namespace_catalog': 'pg_namespace',
            'depend_catalog': 'pg_depend',
            'table_relkinds': ['r', 'p'],
            'sequence_relkind': 'S',
            'identity_deptypes': ['i', 'a'],
            'primary_identity_deptype': 'i',
            'excluded_schemas': ['pg_catalog', 'information_schema'],
            'temp_schema_pattern': 'pg_temp%',
            'regclass_type': 'REGCLASS',
            'target_template': 'SELECT last_value INTO {variable} FROM {sequence_name}',
            'comment_template': (
                '-- IDENT_CURRENT resolves the table identity/serial sequence '
                'dynamically across sessions via {catalog_schema}.{sequences_catalog}.'
            ),
        },
    }),
    ('SEQUENCE', 'sp_sequence_get_range', 'sequence range strategy', 'PATTERN', 'sequence_range_handler', 80, {}),
    ('SEQUENCE', 'ALTER SEQUENCE', 'ALTER SEQUENCE', 'PATTERN', 'alter_sequence_handler', 90, {}),
    ('LOCKING', 'TABLOCK', 'table locking strategy', 'PATTERN', 'tablock_handler', 80, {}),
    ('LOCKING', 'HOLDLOCK', 'transaction/locking strategy', 'PATTERN', 'holdlock_handler', 80, {}),
    ('LOCKING', 'SERIALIZABLE', 'SERIALIZABLE', 'PATTERN', 'isolation_handler', 100, {}),
    ('LOCKING', 'READ UNCOMMITTED', 'READ COMMITTED limitation', 'PATTERN', 'read_uncommitted_handler', 80, {}),
    ('LOCKING', 'READ COMMITTED', 'READ COMMITTED', 'PATTERN', 'isolation_handler', 100, {}),
    ('LOCKING', 'REPEATABLE READ', 'REPEATABLE READ', 'PATTERN', 'isolation_handler', 100, {}),
    ('LOCKING', 'SNAPSHOT isolation', 'REPEATABLE READ strategy', 'PATTERN', 'snapshot_handler', 80, {}),
    ('LOCKING', 'DEADLOCK_PRIORITY', 'deadlock strategy', 'PATTERN', 'deadlock_priority_handler', 70, {}),
    ('QUERY_HINT', 'OPTION(RECOMPILE)', 'remove/review', 'PATTERN', 'query_hint_handler', 80, {}),
    ('QUERY_HINT', 'OPTION(OPTIMIZE FOR)', 'remove/review', 'PATTERN', 'optimize_for_handler', 80, {}),
    ('QUERY_HINT', 'OPTION(MAXDOP)', 'remove/review', 'PATTERN', 'maxdop_handler', 80, {}),
    ('QUERY_HINT', 'FORCESEEK', 'remove/review', 'PATTERN', 'forceseek_handler', 70, {}),
    ('QUERY_HINT', 'FORCEPLAN', 'remove/review', 'PATTERN', 'forceplan_handler', 70, {}),
    ('QUERY_HINT', 'USE HINT', 'remove/review', 'PATTERN', 'use_hint_handler', 70, {}),
    ('BULK', 'BULK INSERT', 'COPY / staging-based load', 'CONTEXT', 'bulk_insert_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('BULK', 'OPENROWSET', 'external/import strategy', 'PATTERN', 'openrowset_handler', 90, {}),
    ('BULK', 'BCP', 'COPY or external migration utility', 'CONTEXT', 'bcp_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('BULK', 'bulk error file', 'COPY error handling strategy', 'PATTERN', 'bulk_error_handler', 80, {}),
    ('BULK', 'bulk identity preservation', 'identity override strategy', 'PATTERN', 'bulk_identity_handler', 80, {}),
    ('PERCENTILE', 'PERCENTILE_CONT()', 'PERCENTILE_CONT()', 'PATTERN', None, 100, {}),
    ('PERCENTILE', 'PERCENTILE_DISC()', 'PERCENTILE_DISC()', 'PATTERN', None, 100, {}),
    ('PERCENTILE', 'APPROX_COUNT_DISTINCT()', 'approximate distinct strategy', 'PATTERN', 'approx_count_handler', 80, {}),
    ('PERCENTILE', 'STDEV()', 'STDDEV()', 'PATTERN', 'stdev_handler', 90, {}),
    ('PERCENTILE', 'STDEVP()', 'population standard deviation', 'PATTERN', 'stdevp_handler', 90, {}),
    ('PERCENTILE', 'VAR()', 'VAR_SAMP()', 'PATTERN', 'variance_handler', 90, {}),
    ('PERCENTILE', 'VARP()', 'VAR_POP()', 'PATTERN', 'variance_population_handler', 90, {}),
    ('XML', 'XML.value()', 'XPath extraction', 'PATTERN', 'xml_value_handler', 100, {
        'handler_options': {
            'target_construct': 'XMLTABLE',
            'scalar_row_xpath': '.',
            'scalar_alias_prefix': '_xml_val',
            'scalar_column_name': 'xml_value',
            'xml_type': 'XML',
        },
        'level': 2,
        'auto_convert': True,
        'requires_review': False,
    }),
    ('XML', 'XML.nodes()', 'XML set expansion', 'PATTERN', 'xml_nodes_handler', 100, {
        'handler_options': {
            'target_construct': 'XMLTABLE',
            'column_prefix': 'xml_col_',
            'default_column_name': 'xml_node',
            'default_column_type': 'TEXT',
            'default_column_path': '.',
            'default_table_alias': '_xml_nodes',
            'xml_type': 'XML',
        },
        'level': 2,
        'auto_convert': True,
        'requires_review': False,
    }),
    ('XML', 'XML.query()', 'XPath query', 'PATTERN', 'xml_query_handler', 100, {}),
    ('XML', 'XML.exist()', 'XPath existence', 'PATTERN', 'xml_exist_handler', 100, {}),
    ('XML', 'OPENXML', 'XMLTABLE', 'PATTERN', 'openxml_handler', 100, {
        'handler_options': {
            'target_construct': 'XMLTABLE',
            'prepare_procedure': 'sp_xml_preparedocument',
            'remove_procedure': 'sp_xml_removedocument',
            'default_alias': '_openxml',
            'default_flags': 1,
            'xml_type': 'XML',
            'flag_path_templates': {
                '1': '@{column}',
                '2': '{column}',
                '3': '@{column}|{column}',
                '8': '@{column}',
            },
        },
        'level': 2,
        'auto_convert': True,
        'requires_review': False,
    }),
    ('XML', 'sp_xml_preparedocument', 'XML document prepare (handled inline by XMLTABLE)', 'EXACT', 'xml_prepare_document_handler', 100, {
        'handler_options': {
            'skip_generation': True,
        },
        'level': 2,
        'auto_convert': True,
        'requires_review': False,
    }),
    ('XML', 'sp_xml_removedocument', 'XML document cleanup (handled inline by XMLTABLE)', 'EXACT', 'xml_remove_document_handler', 100, {
        'handler_options': {
            'skip_generation': True,
        },
        'level': 2,
        'auto_convert': True,
        'requires_review': False,
    }),
    ('XML', 'XML.modify()', 'XML modification strategy', 'PATTERN', 'xml_modify_handler', 90, {}),
    ('XML', 'FOR XML PATH', 'XML aggregation', 'PATTERN', 'for_xml_handler', 90, {}),
    ('XML', 'FOR XML AUTO', 'XML aggregation', 'PATTERN', 'for_xml_auto_handler', 90, {}),
    ('XML', 'FOR XML EXPLICIT', 'XML construction strategy', 'PATTERN', 'for_xml_explicit_handler', 80, {}),
    ('JSON', 'OPENJSON', 'jsonb_to_record', 'PATTERN', None, 100, {
        'handler_options': {
            'object_function': 'jsonb_to_record',
            'array_elements_function': 'jsonb_array_elements',
            'object_constructor': 'jsonb_build_object',
            'json_type': 'JSONB',
            'default_table_alias': 'openjson',
            'rows_alias': '__openjson_rows',
            'row_value_alias': 'value',
            'record_alias': '__openjson_record',
            'input_cast_template': '({expression})::jsonb',
            'array_input_template': "CASE WHEN jsonb_typeof({input}) = 'array' THEN {input} ELSE jsonb_build_array({input}) END",
            'path_expression_template': '({input}) #> {path}',
            'array_mode': 'object_or_array',
        },
    }),
    ('JSON', 'FOR JSON PATH', 'jsonb_build_object / jsonb_agg', 'PATTERN', None, 100, {
        'handler_options': {
            'path_separator': '.',
            'object_constructor': 'jsonb_build_object',
            'array_aggregate': 'jsonb_agg',
            'array_mode': 'array',
            'empty_array_expression': "'[]'::jsonb",
            'omit_null_function': 'jsonb_strip_nulls',
            'null_mode': 'omit',
            'rows_alias': '__json_rows',
            'row_alias': '__json_value',
            'single_row_limit': 'LIMIT 1',
            'array_result_template': 'COALESCE({aggregate}, {empty_array})',
            'root_result_template': '{object_constructor}({root_literal}, {value})',
            'text_result_template': '{value}::text',
        },
    }),
    ('JSON', 'FOR JSON AUTO', 'JSON aggregation', 'PATTERN', 'for_json_auto_handler', 90, {
        'requires_review': True,
        'unsupported_reason': 'FOR JSON AUTO is not yet lowered to PostgreSQL JSON constructors.',
    }),
    ('JSON', 'FOR JSON ROOT', 'rooted JSON output', 'PATTERN', None, 90, {
        'handler_options': {
            'root_result_template': '{object_constructor}({root_literal}, {value})',
        },
    }),
    ('JSON', 'FOR JSON INCLUDE_NULL_VALUES', 'include null values', 'PATTERN', None, 90, {
        'handler_options': {'null_mode': 'include'},
    }),
    ('JSON', 'FOR JSON WITHOUT_ARRAY_WRAPPER', 'single JSON object', 'PATTERN', None, 90, {
        'handler_options': {'array_mode': 'single_object'},
    }),
    ('JSON', 'nested JSON PATH', 'nested jsonb_build_object', 'PATTERN', 'json_nested_handler', 100, {}),
    ('JSON', 'JSON_QUERY nested array', 'jsonb nested extraction', 'PATTERN', 'json_nested_array_handler', 90, {}),
    ('JSON', 'JSON validation', 'json/jsonb validation', 'PATTERN', 'json_validation_handler', 90, {}),
    ('CROSS_DATABASE', 'database.schema.table', 'schema.table strategy', 'PATTERN', 'cross_database_handler', 90, {}),
    ('CROSS_DATABASE', 'USE database', 'connection/schema strategy', 'PATTERN', 'use_database_handler', 90, {}),
    ('CROSS_DATABASE', 'DB_NAME()', 'database name lookup', 'PATTERN', 'db_name_handler', 90, {}),
    ('CROSS_DATABASE', 'linked server', 'foreign data wrapper strategy', 'PATTERN', 'linked_server_handler', 70, {}),
    ('CROSS_DATABASE', 'four part name', 'foreign data/schema strategy', 'PATTERN', 'four_part_name_handler', 80, {}),
    ('PROCEDURE_RESULT', 'SELECT result inside procedure', 'procedure result/refcursor strategy', 'PATTERN', 'procedure_select_handler', 100, {}),
    ('PROCEDURE_RESULT', 'multiple SELECT results', 'multiple refcursor strategy', 'PATTERN', 'multiple_result_handler', 90, {}),
    ('PROCEDURE_RESULT', 'OUTPUT result parameter', 'OUT/INOUT parameter', 'PATTERN', 'output_result_handler', 100, {}),
    ('PROCEDURE_RESULT', 'return status code', 'OUT status parameter', 'PATTERN', 'return_status_handler', 90, {}),
    ('PROCEDURE_RESULT', 'result set metadata', 'explicit cursor/result contract', 'PATTERN', 'result_metadata_handler', 80, {}),
    ('TABLE_VALUED', 'inline table valued function', 'RETURNS TABLE', 'PATTERN', 'inline_tvf_handler', 100, {}),
    ('TABLE_VALUED', 'multi statement table valued function', 'RETURNS SETOF/RETURNS TABLE', 'PATTERN', 'multi_tvf_handler', 90, {}),
    ('TABLE_VALUED', 'CROSS APPLY TVF', 'CROSS JOIN LATERAL', 'PATTERN', 'cross_apply_tvf_handler', 100, {}),
    ('TABLE_VALUED', 'OUTER APPLY TVF', 'LEFT JOIN LATERAL', 'PATTERN', 'outer_apply_tvf_handler', 100, {}),
    ('TABLE_VALUED', 'TVF default parameter', 'function parameter defaults', 'PATTERN', 'tvf_default_handler', 90, {}),
    ('DDL_ADVANCED', 'CREATE SCHEMA AUTHORIZATION', 'CREATE SCHEMA', 'PATTERN', 'create_schema_handler', 90, {}),
    ('DDL_ADVANCED', 'CREATE DATABASE options', 'CREATE DATABASE options review', 'PATTERN', 'create_database_handler', 80, {}),
    ('DDL_ADVANCED', 'ALTER TABLE SWITCH', 'partition/data movement strategy', 'PATTERN', 'table_switch_handler', 70, {}),
    ('DDL_ADVANCED', 'partition scheme', 'partition strategy', 'PATTERN', 'partition_scheme_handler', 80, {}),
    ('DDL_ADVANCED', 'partition function', 'partition strategy', 'PATTERN', 'partition_function_handler', 80, {}),
    ('DDL_ADVANCED', 'computed column PERSISTED', 'generated column', 'PATTERN', 'computed_column_handler', 90, {}),
    ('DDL_ADVANCED', 'SPARSE column', 'nullable/storage strategy', 'PATTERN', 'sparse_column_handler', 70, {}),
    ('DDL_ADVANCED', 'WITH CHECK OPTION', 'WITH CHECK OPTION', 'PATTERN', 'view_check_option_handler', 90, {}),
    ('DDL_ADVANCED', 'schema-bound view', 'view dependency strategy', 'PATTERN', 'schemabinding_handler', 80, {}),
    ('DDL_ADVANCED', 'DROP IF EXISTS', 'DROP IF EXISTS', 'PATTERN', 'drop_if_exists_handler', 100, {}),
    ('SPECIAL', 'IDENTITY_INSERT ON', 'identity override strategy', 'PATTERN', 'identity_insert_handler', 90, {
        'skip_generation': True,
        'stateful_rewrite': {
            'name': 'explicit_identity_values',
            'scope': 'table',
            'target_statement': 'INSERT',
            'target_clause': 'OVERRIDING SYSTEM VALUE',
        },
    }),
    ('SPECIAL', 'IDENTITY_INSERT OFF', 'identity override strategy', 'PATTERN', 'identity_insert_handler', 90, {
        'skip_generation': True,
        'stateful_rewrite': {
            'name': 'explicit_identity_values',
            'scope': 'table',
            'target_statement': 'INSERT',
            'target_clause': 'OVERRIDING SYSTEM VALUE',
        },
    }),
    ('SPECIAL', 'SET NOCOUNT ON', 'remove/review', 'PATTERN', 'nocount_handler', 100, {'skip_generation': True}),
    ('SPECIAL', 'SET ANSI_NULLS', 'standard NULL semantics', 'PATTERN', 'ansi_nulls_handler', 90, {'skip_generation': True}),
    ('SPECIAL', 'SET QUOTED_IDENTIFIER', 'identifier quoting strategy', 'PATTERN', 'quoted_identifier_handler', 90, {'skip_generation': True}),
    ('SPECIAL', 'SET DATEFORMAT', 'date parsing configuration', 'PATTERN', 'dateformat_handler', 80, {'skip_generation': True}),
    ('SPECIAL', 'SET LANGUAGE', 'locale configuration', 'PATTERN', 'set_language_handler', 80, {'skip_generation': True}),
    ('SPECIAL', 'SQL_VARIANT_PROPERTY()', 'type metadata strategy', 'PATTERN', 'sql_variant_property_handler', 70, {}),
    ('SPECIAL', 'CONTEXT_INFO()', 'session setting strategy', 'PATTERN', 'context_info_handler', 80, {}),
    ('SPECIAL', 'SESSION_CONTEXT set', 'set_config/current_setting', 'PATTERN', 'session_context_set_handler', 90, {}),
    ('SPECIAL', 'SYSTEM_USER', 'CURRENT_USER', 'PATTERN', 'system_user_handler', 100, {}),
    ('SPECIAL', 'HOST_NAME()', 'client/session metadata', 'PATTERN', 'host_name_handler', 80, {}),
    ('SPECIAL', 'APP_NAME()', 'application/session metadata', 'PATTERN', 'app_name_handler', 80, {}),
    ('AGGREGATE', 'STRING_AGG', 'string_agg', 'CONTEXT', 'string_agg_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Check ordering, separator, NULL handling, and source compatibility.'}),
    ('AGGREGATE', 'STDEV', 'stddev_samp', 'EXACT', 'aggregate_sample_conversion', 30, {'level': 4, 'auto_convert': True}),
    ('AGGREGATE', 'STDEVP', 'stddev_pop', 'EXACT', 'aggregate_population_conversion', 30, {'level': 4, 'auto_convert': True}),
    ('AGGREGATE', 'VAR', 'var_samp', 'EXACT', 'aggregate_sample_conversion', 30, {'level': 4, 'auto_convert': True}),
    ('AGGREGATE', 'VARP', 'var_pop', 'EXACT', 'aggregate_population_conversion', 30, {'level': 4, 'auto_convert': True}),
    ('AGGREGATE', 'CHECKSUM_AGG', 'custom aggregate / review', 'CONTEXT', 'checksum_agg_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'No equivalent checksum aggregate; define validation-specific replacement.'}),
    ('OPERATOR', '!<', '>=', 'EXACT', None, 100, {'reverse_supported': True, 'reverse_target': '>='}),
    ('OPERATOR', '!>', '<=', 'EXACT', None, 100, {'reverse_supported': True, 'reverse_target': '<='}),
    ('OPERATOR', '!=', '<>', 'EXACT', None, 100, {'reverse_supported': True, 'reverse_target': '<>'}),
    ('OPERATOR', '+=', 'x := x + value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'T-SQL compound assignment must be rewritten as an assignment expression/statement.'}),
    ('OPERATOR', '-=', 'x := x - value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('OPERATOR', '*=', 'x := x * value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('OPERATOR', '/=', 'x := x / value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('OPERATOR', '%', '%', 'EXACT', None, 100, {}),
    ('OPERATOR', '^', '#', 'EXACT', None, 100, {'reverse_supported': True, 'reverse_target': '^'}),
    ('OPERATOR', '%=', 'x := x % value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('OPERATOR', '&=', 'x := x & value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('OPERATOR', '|=', 'x := x | value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('OPERATOR', '^=', 'x := x # value', 'CONTEXT', 'compound_assignment_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('OPERATOR', 'NOT LIKE', 'NOT LIKE', 'EXACT', None, 100, {}),
    ('OPERATOR', 'IS NULL', 'IS NULL', 'EXACT', None, 100, {}),
    ('OPERATOR', 'IS NOT NULL', 'IS NOT NULL', 'EXACT', None, 100, {}),
    ('OPERATOR', "LIKE '[A-Z]%'", "value ~ '^[A-Z].*$'", 'CONTEXT', 'like_pattern_handler', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'SQL Server bracket ranges must be translated to PostgreSQL regular expressions; verify collation semantics.'}),
    ('OPERATOR', "LIKE '%[^0-9]%'", "value ~ '.*[^0-9].*'", 'CONTEXT', 'like_pattern_handler', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'SQL Server negated bracket classes must be translated to PostgreSQL regular expressions.'}),
    ('DATE_TIME', 'SYSDATETIME()', 'clock_timestamp()', 'CONTEXT', 'sysdatetime_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'CLOCK_TIMESTAMP is the closest PostgreSQL wall-clock equivalent.'}),
    ('DATE_TIME', 'SYSUTCDATETIME()', "CURRENT_TIMESTAMP AT TIME ZONE 'UTC'", 'CONTEXT', 'sysutcdatetime_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Use appropriate timestamptz semantics; expression type and session timezone matter.'}),
    ('DATE_TIME', 'DATEADD', 'date/time arithmetic', 'CONTEXT', 'dateadd_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Rewrite datepart/value/date arguments; PostgreSQL intervals and dynamic dateparts need structural handling.'}),
    ('DATE_TIME', 'DATEDIFF', 'date/time subtraction or date_part', 'CONTEXT', 'datediff_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'SQL Server counts datepart boundaries; naive timestamp subtraction may not match.'}),
    ('DATE_TIME', 'DATEPART', 'EXTRACT', 'CONTEXT', 'datepart_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATE_TIME', 'DATENAME', 'to_char / EXTRACT', 'CONTEXT', 'datename_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATE_TIME', 'EOMONTH', "date_trunc('month', date) + interval '1 month - 1 day'", 'CONTEXT', 'eomonth_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATE_TIME', 'DAY', 'EXTRACT(DAY FROM date)', 'CONTEXT', 'day_conversion', 40, {'level': 4, 'auto_convert': False, 'handler_options': {'unit': 'DAY', 'cast_type': 'INTEGER'}}),
    ('DATE_TIME', 'MONTH', 'EXTRACT(MONTH FROM date)', 'CONTEXT', 'month_conversion', 40, {'level': 4, 'auto_convert': False, 'handler_options': {'unit': 'MONTH', 'cast_type': 'INTEGER'}}),
    ('DATE_TIME', 'YEAR', 'EXTRACT(YEAR FROM date)', 'CONTEXT', 'year_conversion', 40, {'level': 4, 'auto_convert': False, 'handler_options': {'unit': 'YEAR', 'cast_type': 'INTEGER'}}),
    ('DATE_TIME', 'TIMEFROMPARTS', 'make_time', 'CONTEXT', 'timefromparts_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATE_TIME', 'DATEFROMPARTS', 'make_date', 'CONTEXT', 'datefromparts_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATE_TIME', 'DATETIMEFROMPARTS', 'make_timestamp', 'CONTEXT', 'datetimefromparts_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('IDENTIFIER', 'OBJECT_ID', 'catalog lookup', 'CONTEXT', 'object_id_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('IDENTIFIER', 'OBJECT_NAME', 'catalog lookup', 'CONTEXT', 'object_name_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('IDENTIFIER', 'SCHEMA_NAME', 'schema lookup', 'CONTEXT', 'schema_name_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('IDENTIFIER', 'COL_LENGTH', 'catalog lookup', 'CONTEXT', 'col_length_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SCHEMA', 'CREATE SCHEMA', 'CREATE SCHEMA', 'CONTEXT', 'create_schema_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SCHEMA', 'ALTER SCHEMA ... TRANSFER', 'ALTER TABLE SET SCHEMA / object move', 'CONTEXT', 'schema_transfer_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('TABLE', 'CREATE TABLE', 'CREATE TABLE', 'CONTEXT', 'create_table_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('TABLE', 'ALTER TABLE ... ADD', 'ALTER TABLE ADD COLUMN', 'CONTEXT', 'alter_table_add_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('TABLE', 'ALTER TABLE ... ALTER COLUMN', 'ALTER TABLE ALTER COLUMN', 'CONTEXT', 'alter_column_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('TABLE', 'ALTER TABLE ... DROP COLUMN', 'ALTER TABLE DROP COLUMN', 'CONTEXT', 'drop_column_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('TABLE', 'sp_rename table/column', 'ALTER TABLE ... RENAME', 'CONTEXT', 'sp_rename_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('TABLE', 'IDENTITY(seed, increment)', 'GENERATED ... AS IDENTITY', 'CONTEXT', 'identity_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Preserve seed, increment, restart behavior, and identity mode.'}),
    ('TABLE', 'computed column', 'generated column or trigger', 'CONTEXT', 'computed_column_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'PostgreSQL generated-column restrictions and expression support differ.'}),
    ('VIEW', 'CREATE VIEW', 'CREATE VIEW', 'CONTEXT', 'create_view_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('VIEW', 'WITH SCHEMABINDING', 'remove / dependency enforcement rewrite', 'CONTEXT', 'schemabinding_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('VIEW', 'indexed view', 'materialized view or index redesign', 'CONTEXT', 'indexed_view_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SYNONYM', 'CREATE SYNONYM', 'view or search_path / application mapping', 'CONTEXT', 'synonym_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CONSTRAINT', 'PRIMARY KEY', 'PRIMARY KEY', 'EXACT', 'constraint_conversion', 40, {'level': 4, 'auto_convert': True}),
    ('CONSTRAINT', 'FOREIGN KEY', 'FOREIGN KEY', 'CONTEXT', 'foreign_key_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Review cascade actions, deferrability, and validation state.'}),
    ('CONSTRAINT', 'CHECK constraint', 'CHECK constraint', 'CONTEXT', 'check_constraint_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CONSTRAINT', 'DEFAULT constraint', 'DEFAULT expression', 'CONTEXT', 'default_constraint_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CONSTRAINT', 'UNIQUE constraint', 'UNIQUE constraint', 'CONTEXT', 'unique_constraint_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('INDEX', 'CREATE CLUSTERED INDEX', 'CREATE INDEX', 'CONTEXT', 'clustered_index_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'PostgreSQL does not have SQL Server clustered-index storage semantics.'}),
    ('INDEX', 'CREATE NONCLUSTERED INDEX', 'CREATE INDEX', 'CONTEXT', 'nonclustered_index_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('INDEX', 'INCLUDE columns', 'covering index columns / index-only scan consideration', 'CONTEXT', 'include_index_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('INDEX', 'filtered index', 'partial index WHERE', 'CONTEXT', 'filtered_index_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DDL_ADVANCED', 'partition scheme/function', 'PARTITION BY', 'CONTEXT', 'partition_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Partition boundaries, partition key, and maintenance strategy must be redesigned.'}),
    ('DDL_ADVANCED', 'FILEGROUP', 'tablespace', 'CONTEXT', 'filegroup_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DDL_ADVANCED', 'DATA_COMPRESSION', 'table/index storage parameters', 'CONTEXT', 'compression_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DDL_ADVANCED', 'temporal table SYSTEM_VERSIONING', 'trigger/history table or application temporal design', 'CONTEXT', 'temporal_table_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DDL_ADVANCED', 'ledger table', 'audit architecture / append-only controls', 'CONTEXT', 'ledger_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PROCEDURE_RESULT', 'SELECT result set from procedure', 'REFCURSOR or explicit result contract', 'CONTEXT', 'procedure_resultset_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Keep PostgreSQL procedure; caller opens/fetches cursor or uses agreed OUT/INOUT contract. Do not convert procedure to function.'}),
    ('PROCEDURE_RESULT', 'multiple result sets', 'multiple REFCURSOR outputs or staged result contract', 'CONTEXT', 'multiple_resultset_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Define result ordering, cursor names, caller transaction, and fetch behavior.'}),
    ('PROCEDURE', 'RETURN integer status', 'OUT parameter / procedure status contract', 'CONTEXT', 'procedure_return_status_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PROCEDURE', 'EXEC procedure with named arguments', 'CALL procedure with named arguments', 'CONTEXT', 'procedure_call_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PROCEDURE', 'INSERT EXEC', 'CALL plus staging/refcursor processing', 'CONTEXT', 'insert_exec_conversion', 10, {
        'level': 4,
        'auto_convert': True,
        'requires_review': False,
        'semantic_difference': (
            'PostgreSQL does not support INSERT INTO ... CALL; migrated procedures returning a result set '
            'expose an INOUT refcursor parameter, so INSERT ... EXEC is converted to CALL + FETCH loop + INSERT + CLOSE.'
        ),
        'handler_options': {
            'cursor_variable_name': 'v_exec_cursor',
            'row_variable_name': 'v_exec_row',
            'cursor_parameter_name': 'p_migration_result_2',
            'fetch_direction': 'NEXT',
            'requires_explicit_columns': True,
        },
    }),
    ('PROCEDURE', 'EXECUTE AS', 'SECURITY DEFINER or role-based design', 'CONTEXT', 'execute_as_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CONTROL_FLOW', 'IF ... ELSE', 'IF ... THEN ... ELSE ... END IF', 'CONTEXT', 'if_else_conversion', 40, {'level': 4, 'auto_convert': False}),
    ('CONTROL_FLOW', 'DECLARE @variable', 'DECLARE variable', 'CONTEXT', 'variable_declaration_conversion', 40, {'level': 4, 'auto_convert': False}),
    ('CONTROL_FLOW', 'ROWCOUNT_FOUND', 'FOUND_AFTER_DML', 'EXACT', None, 100, {'tsql_expression': '(@@ROWCOUNT > 0)'}),
    ('CONTROL_FLOW', 'ROWCOUNT_NOT_FOUND', 'NOT_FOUND_AFTER_DML', 'EXACT', None, 100, {'tsql_expression': '(@@ROWCOUNT = 0)'}),
    ('CONTROL_FLOW', 'FETCH_STATUS_FOUND', 'FOUND_AFTER_CURSOR', 'EXACT', None, 100, {'tsql_expression': '(@@FETCH_STATUS = 0)'}),
    ('CONTROL_FLOW', 'FETCH_STATUS_NOT_FOUND', 'NOT_FOUND_AFTER_CURSOR', 'EXACT', None, 100, {'tsql_expression': '(@@FETCH_STATUS <> 0)'}),
    ('CONTROL_FLOW', 'FETCH_STATUS_SUCCESS', 'FETCH_STATUS_SUCCESS', 'EXACT', None, 100, {'tsql_expression': '(@@FETCH_STATUS = 0)'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_UNIQUE_VIOLATION', 'UNIQUE_VIOLATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (2627, 2601)'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_FOREIGN_KEY_VIOLATION', 'FOREIGN_KEY_VIOLATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 547', 'semantic_difference': 'SQL Server error 547 is shared by foreign-key and check-constraint violations; ERROR_NUMBER() cannot distinguish them.'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_NOT_NULL_VIOLATION', 'NOT_NULL_VIOLATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 515'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_CHECK_VIOLATION', 'CHECK_VIOLATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 547', 'semantic_difference': 'SQL Server error 547 is shared by foreign-key and check-constraint violations; ERROR_NUMBER() cannot distinguish them.'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_INTEGRITY_CONSTRAINT_VIOLATION', 'INTEGRITY_CONSTRAINT_VIOLATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (515, 547, 2601, 2627)'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_DIVISION_BY_ZERO', 'DIVISION_BY_ZERO', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 8134'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_NUMERIC_VALUE_OUT_OF_RANGE', 'NUMERIC_VALUE_OUT_OF_RANGE', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 8115'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_STRING_DATA_RIGHT_TRUNCATION', 'STRING_DATA_RIGHT_TRUNCATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (2628, 8152)'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_INVALID_TEXT_REPRESENTATION', 'INVALID_TEXT_REPRESENTATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (245, 8114)'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_INVALID_DATETIME_FORMAT', 'INVALID_DATETIME_FORMAT', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (241, 242)'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_CARDINALITY_VIOLATION', 'CARDINALITY_VIOLATION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 512'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_DATETIME_FIELD_OVERFLOW', 'DATETIME_FIELD_OVERFLOW', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (241, 242)'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_DEADLOCK_DETECTED', 'DEADLOCK_DETECTED', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 1205'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_LOCK_NOT_AVAILABLE', 'LOCK_NOT_AVAILABLE', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 1222'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_SERIALIZATION_FAILURE', 'SERIALIZATION_FAILURE', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 3960'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_UNDEFINED_TABLE', 'UNDEFINED_TABLE', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 208'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_UNDEFINED_COLUMN', 'UNDEFINED_COLUMN', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 207'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_UNDEFINED_FUNCTION', 'UNDEFINED_FUNCTION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 2812'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_DUPLICATE_TABLE', 'DUPLICATE_TABLE', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 2714'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_INSUFFICIENT_PRIVILEGE', 'INSUFFICIENT_PRIVILEGE', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 229'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_SYNTAX_ERROR', 'SYNTAX_ERROR', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 102'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_RAISE_EXCEPTION', 'RAISE_EXCEPTION', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 50000'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_23505', '23505', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (2627, 2601)'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_23503', '23503', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 547'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_23502', '23502', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 515'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_23514', '23514', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 547'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_22007', '22007', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (241, 242)'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_21000', '21000', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 512'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_22P02', '22P02', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (245, 8114)'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_40001', '40001', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 3960'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_42P01', '42P01', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 208'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_42703', '42703', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 207'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_42883', '42883', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 2812'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_42P07', '42P07', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 2714'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_42501', '42501', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 229'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_42601', '42601', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 102'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_P0001', 'P0001', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 50000'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_22012', '22012', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 8134'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_22003', '22003', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 8115'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_22001', '22001', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() IN (2628, 8152)'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_40P01', '40P01', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 1205'}),
    ('ERROR_HANDLING', 'PG_SQLSTATE_55P03', '55P03', 'EXACT', None, 100, {'tsql_predicate': 'ERROR_NUMBER() = 1222'}),
    ('ERROR_HANDLING', 'PG_EXCEPTION_OTHERS', 'OTHERS', 'EXACT', None, 100, {'tsql_predicate': '1 = 1'}),
    ('TEMP_TABLE', 'table variable @table', 'temporary table or array/composite type', 'CONTEXT', 'table_variable_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Choose temp-table lifecycle, indexes, transaction behavior, and scope.'}),
    ('WINDOW', 'PERCENTILE_CONT', 'percentile_cont', 'CONTEXT', 'percentile_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('WINDOW', 'PERCENTILE_DISC', 'percentile_disc', 'CONTEXT', 'percentile_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('WINDOW', 'FIRST_VALUE', 'first_value', 'CONTEXT', 'window_function_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('WINDOW', 'LAST_VALUE', 'last_value', 'CONTEXT', 'window_function_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Window frame defaults may differ; preserve explicit frame semantics.'}),
    ('TRANSACTION', 'SET XACT_ABORT ON', 'exception/transaction policy', 'CONTEXT', 'xact_abort_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True, 'skip_generation': True}),
    ('TRANSACTION', 'SET TRANSACTION ISOLATION LEVEL', 'SET TRANSACTION ISOLATION LEVEL', 'CONTEXT', 'isolation_level_conversion', 20, {
        'level': 4,
        'auto_convert': True,
        'requires_review': False,
        'semantic_difference': (
            'PostgreSQL requires SET TRANSACTION ISOLATION LEVEL before any query/snapshot in a transaction '
            'and applies isolation level per-transaction rather than persisting across subsequent session transactions.'
        ),
        'handler_options': {
            'directive_prefix': 'SET TRANSACTION ISOLATION LEVEL',
            'target_template': 'SET TRANSACTION ISOLATION LEVEL {value}',
            'value_mappings': {
                'READ UNCOMMITTED': 'READ COMMITTED',
                'READ COMMITTED': 'READ COMMITTED',
                'REPEATABLE READ': 'REPEATABLE READ',
                'SNAPSHOT': 'REPEATABLE READ',
                'SERIALIZABLE': 'SERIALIZABLE',
            },
            'requires_clean_transaction': True,
            'pre_statements_when_allowed': [
                'COMMIT',
            ],
        },
    }),
    ('ERROR_HANDLING', 'TRY ... CATCH', 'BEGIN ... EXCEPTION', 'CONTEXT', 'try_catch_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PRIVILEGE', 'GRANT SELECT/INSERT/UPDATE/DELETE', 'GRANT privileges', 'CONTEXT', 'grant_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('PRIVILEGE', 'DENY', 'REVOKE or role design', 'CONTEXT', 'deny_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'PostgreSQL has no SQL Server DENY equivalent with the same precedence model.'}),
    ('PRIVILEGE', 'GRANT EXECUTE', 'GRANT EXECUTE', 'CONTEXT', 'execute_privilege_conversion', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SECURITY', 'row-level security policy', 'CREATE POLICY', 'CONTEXT', 'rls_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SECURITY', 'dynamic masking', 'view / expression / privilege strategy', 'CONTEXT', 'dynamic_masking_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SECURITY', 'certificate / asymmetric key', 'PostgreSQL cryptographic facilities / external KMS', 'CONTEXT', 'key_management_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('EXTENSION', 'PostGIS spatial requirement', 'CREATE EXTENSION postgis', 'CONTEXT', 'extension_requirement', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('EXTENSION', 'ltree hierarchy requirement', 'CREATE EXTENSION ltree', 'CONTEXT', 'extension_requirement', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('EXTENSION', 'pgcrypto encryption/hash requirement', 'CREATE EXTENSION pgcrypto', 'CONTEXT', 'extension_requirement', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('COMPATIBILITY', 'SQL Server compatibility level', 'PostgreSQL version capability checks', 'CONTEXT', 'compatibility_level_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('COMPATIBILITY', 'SQL Server feature not supported in target PG', 'unsupported-feature report', 'CONTEXT', 'unsupported_feature_detection', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SEQUENCE_ADVANCED', 'IDENT_CURRENT', 'sequence catalog lookup', 'CONTEXT', 'ident_current_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Sequence ownership and concurrent usage make a simple last-value expression unsafe.'}),
    ('SEQUENCE_ADVANCED', 'DBCC CHECKIDENT', 'ALTER SEQUENCE RESTART / setval', 'CONTEXT', 'checkident_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATA_MIGRATION', 'SQL Server row count validation', 'PostgreSQL row count validation', 'CONTEXT', 'row_count_validation', 40, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATA_MIGRATION', 'checksum validation', 'hash/checksum validation with type normalization', 'CONTEXT', 'checksum_validation', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATA_MIGRATION', 'identity seed validation', 'sequence state validation', 'CONTEXT', 'identity_sequence_validation', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATA_MIGRATION', 'constraint validation', 'constraint and index validation', 'CONTEXT', 'constraint_validation', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATA_MIGRATION', 'date/time validation', 'timezone and precision validation', 'CONTEXT', 'datetime_validation', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('DATA_MIGRATION', 'source-target comparison', 'source/target reconciliation report', 'CONTEXT', 'data_reconciliation', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('ASSEMBLY', 'CREATE ASSEMBLY', 'native PostgreSQL code / extension / external service', 'CONTEXT', 'clr_assembly_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('ASSEMBLY', 'CLR stored procedure/function', 'PL/pgSQL procedure or external service', 'CONTEXT', 'clr_routine_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('FULL_TEXT', 'CONTAINS', 'tsquery/@@', 'CONTEXT', 'fulltext_contains_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('FULL_TEXT', 'FREETEXT', 'to_tsvector / plainto_tsquery', 'CONTEXT', 'freetext_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('FULL_TEXT', 'CONTAINSTABLE', 'full-text query plus ranked result rewrite', 'CONTEXT', 'containstable_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SPATIAL', 'STDistance', 'ST_Distance', 'CONTEXT', 'spatial_method_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'postgres_extension': 'postgis'}),
    ('SPATIAL', 'STIntersects', 'ST_Intersects', 'CONTEXT', 'spatial_method_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'postgres_extension': 'postgis'}),
    ('SPATIAL', 'STContains', 'ST_Contains', 'CONTEXT', 'spatial_method_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'postgres_extension': 'postgis'}),
    ('SPATIAL', 'STWithin', 'ST_Within', 'CONTEXT', 'spatial_method_conversion', 20, {'level': 4, 'auto_convert': False, 'requires_review': True, 'postgres_extension': 'postgis'}),
    ('AGENT_JOB', 'SQL Server Agent job', 'pg_cron / external scheduler / orchestration', 'CONTEXT', 'agent_job_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('AGENT_JOB', 'job schedule', 'cron schedule or scheduler configuration', 'CONTEXT', 'job_schedule_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SERVICE', 'Service Broker', 'PostgreSQL queue / external messaging system', 'CONTEXT', 'service_broker_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SERVICE', 'Database Mail', 'external mail service / application integration', 'CONTEXT', 'database_mail_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('REPLICATION', 'CDC', 'logical decoding / CDC platform', 'CONTEXT', 'cdc_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('REPLICATION', 'Change Tracking', 'audit table / trigger / logical change tracking', 'CONTEXT', 'change_tracking_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('REPLICATION', 'SQL Server replication', 'PostgreSQL replication architecture / migration tooling', 'CONTEXT', 'replication_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CROSS_DATABASE', 'OPENQUERY', 'FDW / dblink / ETL rewrite', 'CONTEXT', 'openquery_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('CROSS_DATABASE', 'OPENROWSET', 'foreign table / external ETL / import rewrite', 'CONTEXT', 'openrowset_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SPECIAL', 'CROSS APPLY', 'CROSS JOIN LATERAL', 'CONTEXT', 'cross_apply_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SPECIAL', 'OUTER APPLY', 'LEFT JOIN LATERAL', 'CONTEXT', 'outer_apply_conversion', 30, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('SPECIAL', 'WITH ENCRYPTION', 'unsupported; external protection / access controls', 'CONTEXT', 'procedure_encryption_conversion', 10, {'level': 4, 'auto_convert': False, 'requires_review': True}),
    ('COLLATION', 'COLLATE Latin1_General_CI_AS', 'COLLATE "default" / icu collation', 'PATTERN', 'collation_handler', 80, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'PostgreSQL default collation is database or column-level; case-insensitive collations require ICU collations, citext, or LOWER().'}),
    ('COLLATION', 'DATABASE_DEFAULT', 'COLLATE "default"', 'PATTERN', 'collation_handler', 90, {'level': 4, 'auto_convert': True, 'requires_review': False, 'semantic_difference': 'Explicit collation override resolving to database default collation.'}),
    ('COLLATION', 'CI_AS / CS_AS sensitivity', 'citext / LOWER() / COLLATE', 'CONTEXT', 'collation_sensitivity_handler', 80, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'SQL Server case/accent sensitivity differences require citext extension, expression indexes, or ILIKE.'}),
    ('FUNCTION_CONVERSION', 'CHECKSUM()', 'md5() / hashtext()', 'PATTERN', 'checksum_handler', 80, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'SQL Server CHECKSUM returns a 32-bit int hash; PostgreSQL does not have direct equivalent, use hashtext() or md5().'}),
    ('FUNCTION_CONVERSION', 'BINARY_CHECKSUM()', 'md5() / hashtext()', 'PATTERN', 'binary_checksum_handler', 80, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Binary-level hash; use md5() or digest() via pgcrypto.'}),
    ('FUNCTION_CONVERSION', 'PARSE()', 'TO_DATE() / TO_TIMESTAMP() / CAST', 'PATTERN', 'parse_handler', 80, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'PARSE uses culture info; translate culture format to PostgreSQL to_date/to_timestamp format.'}),
    ('FUNCTION_CONVERSION', 'TRY_PARSE()', 'safe parse / regex validation', 'PATTERN', 'try_parse_handler', 80, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Culture-aware try-parse; rewrite with regex validation or safe cast wrapper.'}),
    ('FUNCTION_CONVERSION', 'SERVERPROPERTY()', 'current_setting() / version()', 'PATTERN', 'serverproperty_handler', 80, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Server metadata lookup; map specific property names to PostgreSQL SHOW / current_setting().'}),
    ('FUNCTION_CONVERSION', 'ERROR_NUMBER()', 'CASE SQLSTATE ... END', 'PATTERN', 'error_number_handler', 100, {'handler_options': {'error_code_mappings': [
        {'mssql_codes': [2627, 2601], 'sqlstate': '23505', 'condition': 'unique_violation'},
        {'mssql_codes': [547], 'sqlstate': '23503', 'condition': 'foreign_key_violation'},
        {'mssql_codes': [547], 'sqlstate': '23514', 'condition': 'check_violation'},
        {'mssql_codes': [515], 'sqlstate': '23502', 'condition': 'not_null_violation'},
        {'mssql_codes': [2628, 8152], 'sqlstate': '22001', 'condition': 'string_data_right_truncation'},
        {'mssql_codes': [8134], 'sqlstate': '22012', 'condition': 'division_by_zero'},
        {'mssql_codes': [8115], 'sqlstate': '22003', 'condition': 'numeric_value_out_of_range'},
        {'mssql_codes': [245], 'sqlstate': '22P02', 'condition': 'invalid_text_representation'},
        {'mssql_codes': [241], 'sqlstate': '22007', 'condition': 'invalid_datetime_format'},
        {'mssql_codes': [512], 'sqlstate': '21000', 'condition': 'cardinality_violation'},
        {'mssql_codes': [1205], 'sqlstate': '40P01', 'condition': 'deadlock_detected'},
        {'mssql_codes': [3960], 'sqlstate': '40001', 'condition': 'serialization_failure'},
        {'mssql_codes': [1222], 'sqlstate': '55P03', 'condition': 'lock_not_available'},
        {'mssql_codes': [208], 'sqlstate': '42P01', 'condition': 'undefined_table'},
        {'mssql_codes': [207], 'sqlstate': '42703', 'condition': 'undefined_column'},
        {'mssql_codes': [2812], 'sqlstate': '42883', 'condition': 'undefined_function'},
        {'mssql_codes': [2714], 'sqlstate': '42P07', 'condition': 'duplicate_table'},
        {'mssql_codes': [229], 'sqlstate': '42501', 'condition': 'insufficient_privilege'},
        {'mssql_codes': [102], 'sqlstate': '42601', 'condition': 'syntax_error'},
    ]}, 'level': 1, 'auto_convert': True, 'requires_review': False}),
    ('FUNCTION_CONVERSION', 'ERROR_MESSAGE()', 'SQLERRM', 'PATTERN', 'error_message_handler', 100, {'handler_options': {}, 'level': 1, 'auto_convert': True, 'requires_review': False}),
    ('FUNCTION_CONVERSION', 'ERROR_STATE()', 'NULL::INTEGER', 'PATTERN', 'unavailable_error_value_handler', 100, {'handler_options': {'target_type': 'INTEGER'}, 'level': 1, 'auto_convert': True, 'requires_review': False}),
    ('FUNCTION_CONVERSION', 'ERROR_SEVERITY()', 'NULL::INTEGER', 'PATTERN', 'unavailable_error_value_handler', 100, {'handler_options': {'target_type': 'INTEGER'}, 'level': 1, 'auto_convert': True, 'requires_review': False}),
    ('FUNCTION_CONVERSION', 'ERROR_LINE()', 'PG_EXCEPTION_CONTEXT', 'PATTERN', 'error_context_handler', 100, {'handler_options': {'context_variable': 'v_error_context', 'extract': 'line_number'}, 'level': 2, 'auto_convert': True, 'requires_review': True, 'semantic_difference': 'Extracts the PostgreSQL PL/pgSQL context line; it is not the original SQL Server source line.'}),
    ('FUNCTION_CONVERSION', 'ERROR_PROCEDURE()', 'PG_EXCEPTION_CONTEXT', 'PATTERN', 'error_context_handler', 100, {'handler_options': {'context_variable': 'v_error_context', 'extract': 'procedure_name'}, 'level': 2, 'auto_convert': True, 'requires_review': True, 'semantic_difference': 'Extracts the PostgreSQL routine name from exception context; dynamic or inline contexts can return NULL.'}),
    ('PERFORMANCE', 'FORCE ORDER', 'join_collapse_limit = 1', 'PATTERN', 'performance_hint_handler', 70, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'PostgreSQL planner respects FROM order when join_collapse_limit = 1.'}),
    ('PERFORMANCE', 'LOOP / MERGE / HASH JOIN hints', 'enable_nestloop / enable_mergejoin / enable_hashjoin', 'PATTERN', 'join_hint_handler', 70, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Session or query-level planner method flags.'}),
    ('PERFORMANCE', 'OPTIMIZE FOR UNKNOWN', 'generic query plan', 'PATTERN', 'optimize_hint_handler', 70, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Prevents parameter sniffing; in PostgreSQL, use PREPARE or plan_cache_mode = force_generic_plan.'}),
    ('TABLE_VALUED', 'Table-Valued Parameter (TVP)', 'composite type array / temporary table / JSONB', 'CONTEXT', 'tvp_handler', 90, {
        'level': 4,
        'auto_convert': True,
        'requires_review': False,
        'semantic_difference': (
            'SQL Server READONLY table-valued parameters map to PostgreSQL composite type arrays '
            '(schema.type[]) expanded via UNNEST(param) WITH explicit column aliases from the source table type.'
        ),
        'handler_options': {
            'parameter_type_template': '{target_type}[]',
            'from_source_template': 'UNNEST({target_variable})',
            'alias_prefix': '_tvp_',
            'lowercase_type_name': True,
            'emit_composite_type_ddl': True,
            'type_dollar_tag': '$sp_tvp$',
        },
    }),
    ('TABLE_VALUED', 'CREATE TYPE ... AS TABLE', 'CREATE TYPE ... AS (composite type)', 'CONTEXT', 'table_type_handler', 90, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'Table types become PostgreSQL composite types or schemas for staging tables.'}),
    ('TABLE_VALUED', 'dbo.TagInputType', 'dbo.taginputtype', 'EXACT', None, 100, {
        'columns': [
            {'name': 'TagID', 'data_type': 'INT'},
            {'name': 'TagName', 'data_type': 'VARCHAR(50)'},
        ],
    }),
    ('SYNTAX', 'OUTPUT INTO @table', 'RETURNING ... INTO / staging CTE', 'PATTERN', 'output_into_handler', 90, {'level': 4, 'auto_convert': False, 'requires_review': True, 'semantic_difference': 'PostgreSQL uses RETURNING col INTO var or WITH inserted AS (...) INSERT INTO target.'}),
]

# PostgreSQL source function -> registered MSSQL rewrite handler. These rows are
# stored beside the MSSQL->PostgreSQL mappings but isolated in FUNCTION_REVERSE,
# so they are consulted only by reverse lookup and cannot alter the forward path.
_POSTGRES_MSSQL_FUNCTION_HANDLERS = [
    ('DATE_TRUNC', 'date_trunc_handler'),
    ('DATE_PART', 'date_part_handler'),
    ('MAKE_DATE', 'make_date_handler'),
    ('MAKE_TIME', 'make_time_handler'),
    ('MAKE_TIMESTAMP', 'make_timestamp_handler'),
    ('MAKE_TIMESTAMPTZ', 'make_timestamptz_handler'),
    ('TO_CHAR', 'to_char_handler'),
    ('TO_DATE', 'to_date_handler'),
    ('TO_TIMESTAMP', 'to_timestamp_handler'),
    ('STRPOS', 'strpos_handler'),
    ('SUBSTR', 'substr_handler'),
    ('SUBSTRING', 'substring_handler'),
    ('LENGTH', 'length_handler'),
    ('CHAR_LENGTH', 'length_handler'),
    ('CHARACTER_LENGTH', 'length_handler'),
    ('OCTET_LENGTH', 'octet_length_handler'),
    ('BTRIM', 'btrim_handler'),
    ('LPAD', 'lpad_handler'),
    ('RPAD', 'rpad_handler'),
    ('REPEAT', 'repeat_handler'),
    ('OVERLAY', 'overlay_handler'),
    ('SPLIT_PART', 'split_part_handler'),
    ('STRING_TO_ARRAY', 'string_to_array_handler'),
    ('STRING_TO_TABLE', 'string_to_table_handler'),
    ('CHR', 'chr_handler'),
    ('CEIL', 'ceil_handler'),
    ('TRUNC', 'trunc_handler'),
    ('MOD', 'mod_handler'),
    ('LN', 'ln_handler'),
    ('LOG', 'log_handler'),
    ('ATAN2', 'atan2_handler'),
    ('RANDOM', 'random_handler'),
    ('GEN_RANDOM_UUID', 'gen_random_uuid_handler'),
    ('UUID_GENERATE_V4', 'gen_random_uuid_handler'),
    ('MD5', 'md5_handler'),
    ('DIGEST', 'digest_handler'),
    ('PG_INPUT_IS_VALID', 'pg_input_is_valid_handler'),
    ('JSONB_EXTRACT_PATH_TEXT', 'json_extract_path_text_handler'),
    ('JSON_EXTRACT_PATH_TEXT', 'json_extract_path_text_handler'),
    ('JSONB_EXTRACT_PATH', 'json_extract_path_handler'),
    ('JSON_EXTRACT_PATH', 'json_extract_path_handler'),
    ('JSONB_SET', 'jsonb_set_handler'),
    ('JSON_SET', 'jsonb_set_handler'),
    ('JSONB_ARRAY_LENGTH', 'jsonb_array_length_handler'),
    ('JSON_ARRAY_LENGTH', 'jsonb_array_length_handler'),
    ('JSONB_BUILD_OBJECT', 'jsonb_build_object_handler'),
    ('JSON_BUILD_OBJECT', 'jsonb_build_object_handler'),
    ('QUOTE_IDENT', 'quote_ident_handler'),
    ('QUOTE_LITERAL', 'quote_literal_handler'),
    ('FORMAT', 'pg_format_handler'),
    ('CURRENT_SETTING', 'current_setting_handler'),
    ('NEXTVAL', 'nextval_handler'),
    ('REGEXP_INSTR', 'regexp_instr_handler'),
]

# CURRENT_TIMESTAMP is a special SQLGlot AST node, so reverse conversion uses
# a direct database target instead of a callable function handler.
MAPPINGS.append(
    ('FUNCTION_REVERSE', 'CURRENT_TIMESTAMP', 'CURRENT_TIMESTAMP', 'EXACT', None, 100, {'direct_target': True})
)
MAPPINGS.append(
    ('FUNCTION_REVERSE', 'SYSDATETIME()', 'CLOCK_TIMESTAMP', 'EXACT', None, 90, {'direct_target': True})
)
_POSTGRES_MSSQL_FUNCTION_OPTIONS = {
    'PG_INPUT_IS_VALID': {
        'type_argument_indexes': [1],
        'validation_template': 'TRY_CONVERT({type}, {value}) IS NOT NULL',
        'json_validation_template': 'ISJSON({value}) = 1',
        'safe_cast_case_rewrite': {
            'is_active': True,
            'target_template': 'TRY_CONVERT({type}, {value})',
            'style_target_template': 'TRY_CONVERT({type}, {value}, {style})',
            'regex_validation_styles': [
                {
                    'type': 'DATE',
                    'pattern': r'^\d{4}-\d{2}-\d{2}$',
                    'style': 23,
                },
            ],
            'unwrap_text_types': [
                'TEXT',
                'VARCHAR',
                'CHARACTER VARYING',
                'NVARCHAR',
                'CHAR',
                'NCHAR',
            ],
            'require_else_null': True,
        },
    },
    'REGEXP_INSTR': {
        'target_function': 'PATINDEX',
        'max_pattern_length': 8000,
        'wildcard_token': '%',
        'single_char_token': '_',
        'regex_any_many': '.*',
        'regex_any_single': '.',
        'start_anchor': '^',
        'end_anchor': '$',
        'supported_defaults': {
            'start': 1,
            'occurrence': 1,
            'endoption': 0,
            'subexpr': 0,
        },
        'supported_flags': ['', 'i', 'c'],
        'case_insensitive_flag': 'i',
        'case_insensitive_template': '{target_function}({pattern}, LOWER({value}))',
        'char_class_pattern': r'\^?[A-Za-z0-9 -]+',
        'escape_prefix': '\\',
        'shorthand_classes': {'d': '[0-9]'},
        'max_exact_repeat_count': 64,
        'unsupported_regex_tokens': ['+', '?', '(', ')', '|'],
        'null_result_type': 'INT',
    },
    'DATE_PART': {
        'result_functions': {'DATEPART': 'INT', 'EXTRACT': 'INT', 'DATEDIFF': 'INT'},
        'constructor_component_rewrites': [
            {
                'constructor': 'DATEFROMPARTS',
                'component_positions': {'0': 'YEAR', '1': 'MONTH'},
                'function_map': {'YEAR': 'YEAR', 'MONTH': 'MONTH'},
            },
        ],
        'expression_patterns': [
            {
                'postgres_pattern': "timezone('UTC', CURRENT_TIMESTAMP)",
                'mssql_template': 'GETUTCDATE()',
            },
            {
                'postgres_pattern': "timezone('UTC', clock_timestamp())",
                'mssql_template': 'SYSUTCDATETIME()',
            },
            {
                'postgres_pattern': "(__value AT TIME ZONE 'UTC') + (__offset * INTERVAL '1 MINUTE')",
                'mssql_template': 'SWITCHOFFSET(__value, __offset)',
            },
            {
                'postgres_pattern': 'EXTRACT(YEAR FROM __end) - EXTRACT(YEAR FROM __start)',
                'mssql_template': 'DATEDIFF(YEAR, __start, __end)',
            },
            {
                'postgres_pattern': '(EXTRACT(YEAR FROM __end) * 4 + EXTRACT(QUARTER FROM __end)) - (EXTRACT(YEAR FROM __start) * 4 + EXTRACT(QUARTER FROM __start))',
                'mssql_template': 'DATEDIFF(QUARTER, __start, __end)',
            },
            {
                'postgres_pattern': '(EXTRACT(YEAR FROM __end) * 12 + EXTRACT(MONTH FROM __end)) - (EXTRACT(YEAR FROM __start) * 12 + EXTRACT(MONTH FROM __start))',
                'mssql_template': 'DATEDIFF(MONTH, __start, __end)',
            },
            {
                'postgres_pattern': 'CAST(__end AS DATE) - CAST(__start AS DATE)',
                'mssql_template': 'DATEDIFF(DAY, __start, __end)',
            },
            {
                'postgres_pattern': 'FLOOR((CAST(__end AS DATE) - DATE \'1900-01-07\')::numeric / 7) - FLOOR((CAST(__start AS DATE) - DATE \'1900-01-07\')::numeric / 7)',
                'mssql_template': 'DATEDIFF(WEEK, __start, __end)',
            },
            {
                'postgres_pattern': 'FLOOR(EXTRACT(EPOCH FROM (DATE_TRUNC(\'hour\', __end) - DATE_TRUNC(\'hour\', __start))) / 3600)',
                'mssql_template': 'DATEDIFF(HOUR, __start, __end)',
            },
            {
                'postgres_pattern': 'FLOOR(EXTRACT(EPOCH FROM (DATE_TRUNC(\'minute\', __end) - DATE_TRUNC(\'minute\', __start))) / 60)',
                'mssql_template': 'DATEDIFF(MINUTE, __start, __end)',
            },
            {
                'postgres_pattern': 'FLOOR(EXTRACT(EPOCH FROM (DATE_TRUNC(\'second\', __end) - DATE_TRUNC(\'second\', __start))) / 1)',
                'mssql_template': 'DATEDIFF(SECOND, __start, __end)',
            },
            {
                'postgres_pattern': 'FLOOR(EXTRACT(EPOCH FROM (DATE_TRUNC(\'millisecond\', __end) - DATE_TRUNC(\'millisecond\', __start))) / 0.001)',
                'mssql_template': 'DATEDIFF(MILLISECOND, __start, __end)',
            },
            {
                'postgres_pattern': 'FLOOR(EXTRACT(EPOCH FROM (DATE_TRUNC(\'microsecond\', __end) - DATE_TRUNC(\'microsecond\', __start))) / 0.000001)',
                'mssql_template': 'DATEDIFF(MICROSECOND, __start, __end)',
            },
        ],
        'unit_map': {
            'year': 'YEAR', 'years': 'YEAR', 'yr': 'YEAR', 'y': 'YEAR',
            'quarter': 'QUARTER', 'quarters': 'QUARTER', 'qtr': 'QUARTER',
            'month': 'MONTH', 'months': 'MONTH', 'mon': 'MONTH', 'mons': 'MONTH',
            'day': 'DAY', 'days': 'DAY', 'd': 'DAY', 'doy': 'DAYOFYEAR',
            'week': 'ISO_WEEK', 'weeks': 'ISO_WEEK', 'w': 'ISO_WEEK',
            'hour': 'HOUR', 'hours': 'HOUR', 'hr': 'HOUR', 'h': 'HOUR',
            'minute': 'MINUTE', 'minutes': 'MINUTE', 'min': 'MINUTE',
            'mins': 'MINUTE', 'm': 'MINUTE', 'second': 'SECOND',
            'seconds': 'SECOND', 'sec': 'SECOND', 'secs': 'SECOND', 's': 'SECOND',
            'millisecond': 'MILLISECOND', 'milliseconds': 'MILLISECOND', 'ms': 'MILLISECOND',
            'microsecond': 'MICROSECOND', 'microseconds': 'MICROSECOND', 'us': 'MICROSECOND',
        },
        'interval_unit_map': {
            'year': 'YEAR', 'years': 'YEAR', 'yr': 'YEAR', 'yrs': 'YEAR',
            'quarter': 'QUARTER', 'quarters': 'QUARTER',
            'month': 'MONTH', 'months': 'MONTH', 'mon': 'MONTH', 'mons': 'MONTH',
            'week': 'WEEK', 'weeks': 'WEEK',
            'day': 'DAY', 'days': 'DAY',
            'hour': 'HOUR', 'hours': 'HOUR', 'hr': 'HOUR', 'hrs': 'HOUR',
            'minute': 'MINUTE', 'minutes': 'MINUTE', 'min': 'MINUTE', 'mins': 'MINUTE',
            'second': 'SECOND', 'seconds': 'SECOND', 'sec': 'SECOND', 'secs': 'SECOND',
            'millisecond': 'MILLISECOND', 'milliseconds': 'MILLISECOND', 'ms': 'MILLISECOND',
            'microsecond': 'MICROSECOND', 'microseconds': 'MICROSECOND',
        },
        'special_unit_map': {
            'dow': '((DATEPART(WEEKDAY, __dt) + @@DATEFIRST - 1) % 7)',
            'isodow': '(((DATEPART(WEEKDAY, __dt) + @@DATEFIRST - 2) % 7) + 1)',
            'epoch': {
                'value': "DATEDIFF_BIG(SECOND, '1970-01-01T00:00:00', CAST(__dt AS DATETIME2))",
                'subtraction': "DATEDIFF_BIG(SECOND, __start, __end)",
            },
        },
        'month_end_rewrite': {
            'is_active': True,
            'truncate_function': 'DATE_TRUNC',
            'truncate_unit': 'month',
            'interval_adjustments': {'MONTH': 1, 'DAY': -1},
            'target_function': 'EOMONTH',
            'result_function': 'EOMONTH',
            'result_type': 'DATE',
        },
    },
    'DATE_TRUNC': {
        'unit_map': {
            'year': 'YEAR', 'years': 'YEAR', 'quarter': 'QUARTER',
            'quarters': 'QUARTER', 'month': 'MONTH', 'months': 'MONTH',
            'week': 'ISO_WEEK', 'weeks': 'ISO_WEEK', 'day': 'DAY', 'days': 'DAY',
            'hour': 'HOUR', 'hours': 'HOUR', 'minute': 'MINUTE', 'minutes': 'MINUTE',
            'second': 'SECOND', 'seconds': 'SECOND', 'millisecond': 'MILLISECOND',
            'milliseconds': 'MILLISECOND', 'microsecond': 'MICROSECOND',
            'microseconds': 'MICROSECOND',
        },
    },
    'TO_CHAR': {
        'type_category_mappings': {
            'numeric': ['SMALLINT', 'INT', 'INTEGER', 'BIGINT', 'TINYINT', 'DECIMAL', 'NUMERIC', 'REAL', 'FLOAT', 'DOUBLE PRECISION', 'MONEY', 'SMALLMONEY'],
            'date': ['DATE'],
            'time': ['TIME', 'TIME WITHOUT TIME ZONE', 'TIME WITH TIME ZONE'],
            'timestamp': ['TIMESTAMP', 'TIMESTAMP WITHOUT TIME ZONE', 'TIMESTAMP WITH TIME ZONE', 'TIMESTAMPTZ', 'DATETIME', 'DATETIME2', 'SMALLDATETIME', 'DATETIMEOFFSET'],
            'interval': ['INTERVAL'],
            'text': ['TEXT', 'VARCHAR', 'CHARACTER VARYING', 'CHAR', 'CHARACTER', 'BPCHAR', 'NVARCHAR', 'NCHAR', 'STRING'],
        },
        'date_time_categories': ['date', 'time', 'timestamp'],
        'numeric_category': 'numeric',
        'ast_type_categories': {
            'CurrentDate': 'date',
            'CurrentTime': 'time',
            'CurrentTimestamp': 'timestamp',
        },
        'result_functions': {
            'NOW': 'TIMESTAMP WITH TIME ZONE',
            'CLOCK_TIMESTAMP': 'TIMESTAMP WITH TIME ZONE',
            'STATEMENT_TIMESTAMP': 'TIMESTAMP WITH TIME ZONE',
            'TRANSACTION_TIMESTAMP': 'TIMESTAMP WITH TIME ZONE',
        },
        'numeric_format_detect_tokens': ['9', '0'],
        'require_numeric_culture': True,
        'roman_max': 3999,
        'roman_invalid_result': '###############',
        'scientific_format_template': '0{fraction}{exponent}',
        'roman_digit_mappings': [
            {'divisor': 1000, 'digits': ['', 'M', 'MM', 'MMM', '', '', '', '', '', '']},
            {'divisor': 100, 'digits': ['', 'C', 'CC', 'CCC', 'CD', 'D', 'DC', 'DCC', 'DCCC', 'CM']},
            {'divisor': 10, 'digits': ['', 'X', 'XX', 'XXX', 'XL', 'L', 'LX', 'LXX', 'LXXX', 'XC']},
            {'divisor': 1, 'digits': ['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX']},
        ],
        'numeric_format_token_mappings': [
            {
                'source_token': source_token,
                'target_token': target_token,
                'transform_type': transform_type,
                'priority': priority,
                'is_active': True,
                'category': 'modifier' if source_token == 'FM' else 'numeric',
                'format_role': 'modifier' if source_token == 'FM' else 'field',
                'category_priority': 10 if source_token == 'MI' else 100,
                'numeric_role': numeric_role,
                **({
                    'suffixes': {
                        'one': 'ST' if suffix_case == 'upper' else 'st',
                        'two': 'ND' if suffix_case == 'upper' else 'nd',
                        'few': 'RD' if suffix_case == 'upper' else 'rd',
                        'other': 'TH' if suffix_case == 'upper' else 'th',
                    }
                } if suffix_case else {}),
                **({
                    'sign_values': {
                        'positive': '+' if source_token in ('S', 'SG', 'PL') else (' ' if source_token == 'MI' else ''),
                        'negative': '-' if source_token in ('S', 'SG', 'MI') else (' ' if source_token == 'PL' else ''),
                        'zero': ' ' if source_token in ('MI', 'PL') else ('+' if source_token in ('S', 'SG') else ''),
                    }
                } if numeric_role.startswith('sign') else {}),
                **({'unsupported_reason': reason} if reason else {}),
                **({'sections': sections} if sections else {}),
            }
            for source_token, target_token, transform_type, priority, reason, sections, numeric_role, suffix_case in [
                ('FM', '', 'FILL_MODE', 120, None, None, 'fill_mode', None),
                ('B', '', 'BLANK_ZERO', 110, None, None, 'blank_zero', None),
                ('9', '#', 'FORMAT', 100, None, None, 'optional_digit', None),
                ('0', '0', 'FORMAT', 100, None, None, 'required_digit', None),
                ('EEEE', 'E+00', 'SCIENTIFIC', 120, None, None, 'scientific', None),
                ('RN', '', 'ROMAN', 110, None, None, 'roman', 'upper'),
                ('rn', '', 'ROMAN', 110, None, None, 'roman', 'lower'),
                ('MI', '', 'SIGN', 110, None, None, 'sign_after_minus', None),
                ('PL', '', 'SIGN', 110, None, None, 'sign_plus', None),
                ('SG', '', 'SIGN', 110, None, None, 'sign', None),
                ('PR', '', 'SIGN_BRACKETS', 110, None, None, 'sign_brackets', None),
                ('V', '', 'SCALE', 110, None, None, 'scale', None),
                ('S', '', 'SIGN', 100, None, None, 'sign', None),
                ('D', '.', 'FORMAT', 100, None, None, 'decimal_separator', None),
                ('G', ',', 'FORMAT', 100, None, None, 'group_separator', None),
                ('L', 'L', 'LOCALE_CURRENCY', 100, None, None, 'locale_currency', None),
                ('C', '', 'ISO_CURRENCY', 100, None, None, 'iso_currency', None),
                ('TH', '', 'ORDINAL', 100, None, None, 'ordinal_suffix', 'upper'),
                ('th', '', 'ORDINAL', 100, None, None, 'ordinal_suffix', 'lower'),
            ]
        ],
        'format_token_mappings': [
            {
                'source_token': source_token,
                'target_token': target_token,
                'transform_type': 'FORMAT',
                'priority': 100,
                'is_active': True,
                'category': 'date_time',
                'format_role': 'modifier' if source_token in ('FM', 'TM') else 'field',
                'category_priority': 10 if source_token == 'MI' else 100,
            }
            for source_token, target_token in [
                ('FMMonth', 'MMMM'), ('TMMonth', 'MMMM'), ('Month', 'MMMM'), ('MONTH', 'MMMM'),
                ('Mon', 'MMM'), ('MON', 'MMM'), ('FMDay', 'dddd'), ('TMDay', 'dddd'),
                ('Day', 'dddd'), ('DAY', 'dddd'), ('Dy', 'ddd'), ('DY', 'ddd'),
                ('YYYY', 'yyyy'), ('YYY', 'yyy'), ('YY', 'yy'), ('Y', 'y'),
                ('FMMM', 'M'), ('MM', 'MM'),
                ('FMDD', 'd'), ('DD', 'dd'), ('HH24', 'HH'), ('FMHH24', 'H'),
                ('HH12', 'hh'), ('FMHH12', 'h'), ('HH', 'hh'), ('FMMI', 'm'),
                ('MI', 'mm'), ('FMSS', 's'), ('SS', 'ss'), ('US', 'ffffff'),
                ('MS', 'fff'), ('A.M.', 'tt'), ('P.M.', 'tt'), ('AM', 'tt'), ('PM', 'tt'),
                ('TM', ''), ('FM', ''), ('TZH:TZM', 'zzz'), ('TZH', 'zz'),
            ]
        ] + [
            {
                'source_token': source_token,
                'target_token': '',
                'transform_type': 'UNSUPPORTED',
                'priority': 120,
                'is_active': True,
                'unsupported_reason': reason,
                'category': 'date_time',
                'format_role': 'field',
            }
            for source_token, reason in [
                ('IYYY', 'ISO week-year formatting has no direct SQL Server FORMAT token.'),
                ('IYY', 'ISO week-year formatting has no direct SQL Server FORMAT token.'),
                ('DDD', 'Day-of-year formatting requires a configured DATEPART expression.'),
                ('SSSSS', 'Seconds-since-midnight formatting requires a composed expression.'),
                ('IW', 'ISO week formatting has no direct SQL Server FORMAT token.'),
                ('WW', 'PostgreSQL week-of-year numbering differs from SQL Server week formats.'),
                ('W', 'PostgreSQL week-of-month formatting has no direct SQL Server equivalent.'),
                ('Q', 'Quarter formatting has no direct SQL Server FORMAT token.'),
                ('D', 'Day-of-week numbering depends on PostgreSQL semantics and SQL Server DATEFIRST.'),
                ('TH', 'Ordinal suffix formatting requires a language-aware expression.'),
                ('th', 'Ordinal suffix formatting requires a language-aware expression.'),
            ]
        ] + [
            {
                'source_token': source_token,
                'target_token': target_token,
                'transform_type': 'DATENAME',
                'priority': 110,
                'is_active': True,
                'category': 'date_time',
                'format_role': 'field',
            }
            for source_token, target_token in [
                ('Month', 'MONTH'), ('FMMonth', 'MONTH'),
                ('Day', 'WEEKDAY'), ('FMDay', 'WEEKDAY'),
            ]
        ],
    },
    'TO_DATE': {
        'style_map': {
            'YYYY-MM-DD HH24:MI:SS': 120,
            'YYYY-MM-DD HH24:MI:SS.MS': 121,
            'YYYY-MM-DD': 23,
            'YYYY/MM/DD': 111,
            'YYYYMMDD': 112,
            'MM/DD/YYYY': 101,
            'MM-DD-YYYY': 110,
            'DD/MM/YYYY': 103,
            'DD.MM.YYYY': 104,
            'DD-MM-YYYY': 105,
            'HH24:MI:SS': 108,
            'HH24:MI:SS:MS': 114,
        },
    },
    'TO_TIMESTAMP': {
        'style_map': {
            'YYYY-MM-DD HH24:MI:SS': 120,
            'YYYY-MM-DD HH24:MI:SS.MS': 121,
            'YYYY-MM-DD': 23,
            'YYYY/MM/DD': 111,
            'YYYYMMDD': 112,
            'MM/DD/YYYY': 101,
            'MM-DD-YYYY': 110,
            'DD/MM/YYYY': 103,
            'DD.MM.YYYY': 104,
            'DD-MM-YYYY': 105,
            'HH24:MI:SS': 108,
            'HH24:MI:SS:MS': 114,
        },
    },
}
MAPPINGS.extend(
    (
        'FUNCTION_REVERSE',
        f'MSSQL_HANDLER_{function_name}()',
        f'{function_name}()',
        'PATTERN',
        handler_name,
        100,
        (
            {'handler_options': _POSTGRES_MSSQL_FUNCTION_OPTIONS[function_name]}
            if function_name in _POSTGRES_MSSQL_FUNCTION_OPTIONS
            else {}
        ),
    )
    for function_name, handler_name in _POSTGRES_MSSQL_FUNCTION_HANDLERS
)
MAPPINGS.extend(
    (
        'FUNCTION_REVERSE',
        target_sql,
        f'{function_name}()',
        'EXACT',
        None,
        100,
        {'direct_target': True},
    )
    for function_name, target_sql in {
        # FUNCTION_REVERSE rows are unique by source_value in the database.
        # Parenthesized forms preserve the result while keeping these aliases
        # distinct from each other and from the CURRENT_TIMESTAMP row above.
        'NOW': '(CURRENT_TIMESTAMP)',
        'TRANSACTION_TIMESTAMP': '((CURRENT_TIMESTAMP))',
        'STATEMENT_TIMESTAMP': 'GETDATE()',
        'CURRENT_DATE': 'CAST(GETDATE() AS DATE)',
        'CURRENT_TIME': 'CAST(GETDATE() AS TIME)',
        'LASTVAL': 'SCOPE_IDENTITY()',
        'VERSION': '@@VERSION',
        'PG_BACKEND_PID': '@@SPID',
        'CURRENT_DATABASE': 'DB_NAME()',
        'CURRENT_SCHEMA': 'SCHEMA_NAME()',
    }.items()
)


def _with_reverse_support_metadata(mapping):
    """Declare whether a seeded forward rule has a safe reverse rule."""
    (
        category_name,
        source_value,
        target_value,
        match_type,
        handler_name,
        priority,
        metadata,
    ) = mapping
    category = str(category_name).strip().upper()
    source = str(source_value).strip().upper()
    target = str(target_value or "").strip().upper()
    meta = dict(metadata) if isinstance(metadata, dict) else {}

    if category == "DATA_TYPE":
        supported = True
    elif category == "FUNCTION_REVERSE":
        supported = True
    elif category == "FUNCTION":
        # A function-to-expression rewrite (for example CHOOSE() -> CASE)
        # cannot be mechanically inverted. Preserve only true identity rules.
        source_name = source.removesuffix("()")
        target_name = target.removesuffix("()")
        supported = bool(source_name and source_name == target_name)
    elif category == "OPERATOR":
        token_pattern = r"[!<>=~^&#|+*/%\-]+"
        supported = (
            str(match_type).strip().upper() == "EXACT"
            and re.fullmatch(token_pattern, source) is not None
            and re.fullmatch(token_pattern, target) is not None
        )
        if supported:
            # Reverse outputs are canonical PostgreSQL/T-SQL operators; never
            # emit SQL Server's deprecated !< / !> aliases from PostgreSQL.
            meta.setdefault("reverse_target", source)
    elif category == "CONTROL_FLOW":
        supported = "tsql_expression" in meta
    elif category == "ERROR_HANDLING":
        supported = "tsql_predicate" in meta
    else:
        supported = (
            str(match_type).strip().upper() == "EXACT"
            and source == target
        )

    supported = bool(meta.get("reverse_supported", supported))
    meta["reverse_supported"] = supported
    if not supported:
        if category == "FUNCTION":
            reason = (
                "Forward function conversion is not a callable reverse mapping; "
                "define a PostgreSQL-specific reverse handler if needed."
            )
        elif category == "OPERATOR":
            reason = (
                "This operator rule is a contextual rewrite and cannot be "
                "inverted as a token mapping."
            )
        else:
            reason = "No safe reverse mapping is defined for this seeded rule."
        meta.setdefault("reverse_reason", reason)
    return (
        category_name,
        source_value,
        target_value,
        match_type,
        handler_name,
        priority,
        meta,
    )


# Keep reverse support visible in the seed definitions and in rows upserted to
# the database. Forward conversion continues to use the original source/target.
MAPPINGS = [_with_reverse_support_metadata(mapping) for mapping in MAPPINGS]

# =========================================================
# HIGH-PERFORMANCE SEEDING FUNCTIONS (SQLAlchemy Models)
# =========================================================

def seed_dialects(session: Session) -> None:
    """Seed or verify supported RDBMS dialects in batch."""
    records = [
        {
            "dialect_name": name,
            "dialect_code": code,
            "is_active": is_active,
        }
        for name, code, is_active in DIALECTS
    ]
    stmt = (
        insert(RdbmsDialect)
        .values(records)
        .on_conflict_do_nothing(index_elements=["dialect_code"])
    )
    session.execute(stmt)


def seed_categories(session: Session) -> None:
    """Seed or verify conversion categories in batch."""
    records = [
        {
            "category_name": cat_name,
            "description": desc,
        }
        for cat_name, desc in CATEGORIES
    ]
    stmt = (
        insert(ConversionCategory)
        .values(records)
        .on_conflict_do_nothing(index_elements=["category_name"])
    )
    session.execute(stmt)


def get_dialect_ids(session: Session) -> Tuple[int, int]:
    """Fetch dialect code to ID map."""
    rows = session.execute(
        select(RdbmsDialect.dialect_code, RdbmsDialect.dialect_id)
    ).all()
    dialect_map = dict(rows)
    for code in ("MSSQL", "POSTGRES"):
        if code not in dialect_map:
            raise ValueError(f"Dialect not found in database: {code}")
    return dialect_map["MSSQL"], dialect_map["POSTGRES"]


def get_category_map(session: Session) -> Dict[str, int]:
    """Pre-fetch all category names to IDs to eliminate N+1 lookups."""
    rows = session.execute(
        select(ConversionCategory.category_name, ConversionCategory.category_id)
    ).all()
    return dict(rows)


def seed_mappings(
    session: Session, source_dialect_id: int, target_dialect_id: int
) -> int:
    """
    Insert new mappings and synchronize existing rows with the seed definitions.
    """
    category_map = get_category_map(session)

    records = []
    for mapping in MAPPINGS:
        (
            category_name,
            source_value,
            target_value,
            match_type,
            handler_name,
            priority,
            metadata,
        ) = mapping

        category_id = category_map.get(category_name)
        if not category_id:
            raise ValueError(
                f"Category '{category_name}' not found in conversion_category table."
            )

        meta = dict(metadata) if isinstance(metadata, dict) else {}
        if category_name == "DATA_TYPE":
            reverse_priority = _REVERSE_DATA_TYPE_PRIORITIES.get(
                str(source_value).strip().upper()
            )
            if reverse_priority is not None:
                meta["reverse_priority"] = reverse_priority
        if handler_name and "handler_name" not in meta:
            meta["handler_name"] = handler_name

        records.append({
            "source_dialect_id": source_dialect_id,
            "target_dialect_id": target_dialect_id,
            "category_id": category_id,
            "source_value": source_value,
            "target_value": target_value,
            "match_type": match_type,
            "priority": priority,
            "metadata": meta,
            "is_active": True,
        })

    if not records:
        return 0

    mapping_table = ConversionMapping.__table__
    insert_stmt = insert(mapping_table).values(records)
    stmt = insert_stmt.on_conflict_do_update(
        index_elements=[
            "source_dialect_id",
            "target_dialect_id",
            "category_id",
            "source_value",
        ],
        set_={
            "target_value": insert_stmt.excluded.target_value,
            "match_type": insert_stmt.excluded.match_type,
            "priority": insert_stmt.excluded.priority,
            "metadata": insert_stmt.excluded.metadata,
            "is_active": insert_stmt.excluded.is_active,
            "updated_at": func.now(),
        },
    ).returning(mapping_table.c.mapping_id)

    result = session.execute(stmt)
    affected_rows = result.all()

    # Remove obsolete legacy rows that are no longer part of the seed.
    special_category_id = category_map.get("SPECIAL")
    if special_category_id is not None:
        session.execute(
            delete(ConversionMapping)
            .where(
                ConversionMapping.source_dialect_id == source_dialect_id,
                ConversionMapping.target_dialect_id == target_dialect_id,
                ConversionMapping.category_id == special_category_id,
                ConversionMapping.source_value.in_(("PIVOT", "UNPIVOT")),
            )
        )
    # OPENJSON is a structured JSON table source, and IIF uses its active
    # syntax rule; neither needs a legacy scalar FUNCTION mapping.
    function_category_id = category_map.get("FUNCTION")
    if function_category_id is not None:
        session.execute(
            delete(ConversionMapping)
            .where(
                ConversionMapping.source_dialect_id == source_dialect_id,
                ConversionMapping.target_dialect_id == target_dialect_id,
                ConversionMapping.category_id == function_category_id,
                func.upper(ConversionMapping.source_value).in_(("IIF()", "OPENJSON()")),
            )
        )
    # These functions are now represented by direct reverse mappings. Remove
    # legacy handler placeholders that can surface as MSSQL_HANDLER_* output.
    function_reverse_category_id = category_map.get("FUNCTION_REVERSE")
    if function_reverse_category_id is not None:
        session.execute(
            delete(ConversionMapping)
            .where(
                ConversionMapping.source_dialect_id == source_dialect_id,
                ConversionMapping.target_dialect_id == target_dialect_id,
                ConversionMapping.category_id == function_reverse_category_id,
                ConversionMapping.source_value.in_(
                    (
                        "MSSQL_HANDLER_CLOCK_TIMESTAMP()",
                        "MSSQL_HANDLER_CURRENT_TIMESTAMP()",
                        "MSSQL_HANDLER_NOW()",
                        "MSSQL_HANDLER_TRANSACTION_TIMESTAMP()",
                        "MSSQL_HANDLER_STATEMENT_TIMESTAMP()",
                        "MSSQL_HANDLER_CURRENT_DATE()",
                        "MSSQL_HANDLER_CURRENT_TIME()",
                        "MSSQL_HANDLER_LASTVAL()",
                        "MSSQL_HANDLER_VERSION()",
                        "MSSQL_HANDLER_PG_BACKEND_PID()",
                        "MSSQL_HANDLER_CURRENT_DATABASE()",
                        "MSSQL_HANDLER_CURRENT_SCHEMA()",
                    )
                ),
            )
        )
    # QUOTENAME is handled by its active FUNCTION handler. The older
    # IDENTIFIER-category advisory row duplicated that source rule and has no
    # runtime consumer, so deactivate it for databases seeded previously.
    identifier_category_id = category_map.get("IDENTIFIER")
    if identifier_category_id is not None:
        session.execute(
            delete(ConversionMapping)
            .where(
                ConversionMapping.source_dialect_id == source_dialect_id,
                ConversionMapping.target_dialect_id == target_dialect_id,
                ConversionMapping.category_id == identifier_category_id,
                func.upper(ConversionMapping.source_value) == "QUOTENAME",
            )
        )
    # DATA_TYPE_ADVANCED was advisory-only; executable mappings live in
    # DATA_TYPE, so remove obsolete advanced rows.
    advanced_type_category_id = category_map.get("DATA_TYPE_ADVANCED")
    if advanced_type_category_id is not None:
        session.execute(
            delete(ConversionMapping)
            .where(
                ConversionMapping.source_dialect_id == source_dialect_id,
                ConversionMapping.target_dialect_id == target_dialect_id,
                ConversionMapping.category_id == advanced_type_category_id,
                ConversionMapping.is_active.is_(True),
            )
        )
    return len(affected_rows)


# =========================================================
# MAIN EXECUTION
# =========================================================

def main():
    if not DATABASE_URL:
        raise ValueError(
            "DATABASE_URL not found. Please configure it in your .env file."
        )

    print("=" * 65)
    print("Starting Optimized MSSQL -> PostgreSQL Comprehensive Seeder")
    print(f"Total Unique Mappings to Process: {len(MAPPINGS)}")
    print(f"Total Categories: {len(CATEGORIES)}")
    print("=" * 65)

    start_time = time.perf_counter()

    try:
        with SessionLocal() as session:
            with session.begin():
                # 1. Batch seed dialects
                seed_dialects(session)
                print("[1/3] Dialects verified.")

                # 2. Batch seed categories
                seed_categories(session)
                print("[2/3] Categories verified.")

                # 3. Retrieve cached dialect IDs
                source_id, target_id = get_dialect_ids(session)

                # 4. Batch seed deduplicated mappings
                processed_count = seed_mappings(session, source_id, target_id)
                print("[3/3] Conversion mappings processed.")

            elapsed = time.perf_counter() - start_time
            print("-" * 65)
            print(f"Seed completed successfully in {elapsed:.2f}s.")
            print(f"Total Mapping Rules Defined: {len(MAPPINGS)}")
            print(f"Mappings Inserted/Updated:   {processed_count}")
            print("=" * 65)

    except Exception as error:
        print(f"\n[ERROR] Seeding failed: {error}")
        raise


if __name__ == "__main__":
    main()
