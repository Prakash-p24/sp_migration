# ANTLR Grammar Generation

The MSSQL and PostgreSQL parsers are generated from the grammars in
`src/grammar/mssql` and `src/grammar/postgres`. Keep
the ANTLR generator JAR and Python runtime on the same version; this project
uses ANTLR `4.13.2` and includes the matching JAR at
`src/antlr-4.13.2-complete.jar`.

Requirements:

- Java available as `java` on `PATH`, or installed under
  `C:\Program Files\Eclipse Adoptium` (the script checks both locations).
- The project dependencies installed with Poetry, including
  `antlr4-python3-runtime==4.13.2`.

Install a JDK from [Eclipse Adoptium](https://adoptium.net/) if Java is not
available. The ANTLR grammar source is maintained in the
[grammars-v4 SQL repository](https://github.com/antlr/grammars-v4/tree/master/sql);
this project already contains the T-SQL grammar files it uses. The matching
[ANTLR 4.13.2 JAR](https://www.antlr.org/download/antlr-4.13.2-complete.jar)
is included at `src/antlr-4.13.2-complete.jar`.

The Python runtime is already pinned in `pyproject.toml`. Install project
dependencies with `poetry install`; do not add a second runtime version.

From the repository root, use either the combined `.cmd` launcher or the
PowerShell command for the dialect you need.

PostgreSQL, using the `.cmd` launcher:

```text
.\scripts\generate_parser.cmd postgres
```

MSSQL, using the `.cmd` launcher:

```text
.\scripts\generate_parser.cmd mssql
```

If no dialect argument is supplied, the launcher defaults to PostgreSQL. It
first tries the matching PowerShell script with a process-scoped execution
policy bypass. If that fails, it runs ANTLR directly from the command file.
Each path generates the lexer first, then the parser using the lexer token
vocabulary. Generated Python modules are written to the matching dialect
directory under `src/generated`.

## PowerShell alternatives

To run either generator directly from PowerShell, use the matching command
below. `-ExecutionPolicy Bypass` applies only to that PowerShell process and
does not change the machine or user policy.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\generate_postgres_parser.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\generate_mssql_parser.ps1
```

Alternatively, in the current PowerShell window, set the policy for that
process and run the selected script as a separate command:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\generate_postgres_parser.ps1
# Or, to generate MSSQL instead:
.\scripts\generate_mssql_parser.ps1
```

Do not append the script path to the `Set-ExecutionPolicy` command; run it on
the next line as shown.
Edit the `.g4` grammar files; do not hand-edit generated Python, token, or
interpreter files. Regeneration may replace those files.

The launcher discovers Java on `PATH` or under the standard Eclipse Adoptium
installation directory. If neither the PowerShell path nor direct ANTLR
fallback succeeds, the launcher prints the failing step and exits with a
nonzero status.

The generated Python modules are needed at runtime. The grammar sources,
ANTLR JAR, `.tokens`, and `.interp` files are generation assets and can be
omitted from a runtime image only if generation is not performed there.
The PostgreSQL generated lexer and parser also require the handwritten
`PostgreSQLLexerBase.py` and `PostgreSQLParserBase.py` runtime support modules
in `src/generated/postgres`; keep these files when packaging the application.
The PostgreSQL grammar captures routine bodies as strings. The PostgreSQL IR
visitor structurally parses common PL/pgSQL blocks, declarations, conditionals,
loops, exception handlers, and statements from that text; unrecognized
constructs remain explicit unsupported IR nodes for review.

There is no MySQL grammar in this repository. The MySQL parser-generation
script is a placeholder and intentionally exits with an explanatory error.
