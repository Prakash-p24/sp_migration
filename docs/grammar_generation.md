# ANTLR Grammar Generation

The MSSQL parser is generated from the grammar in `src/grammar/mssql`. Keep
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

From the repository root in PowerShell, run:

```powershell
.\scripts\generate_mssql_parser.ps1
```

The script generates the lexer first, then the parser using the lexer token
vocabulary. Generated Python modules are written to `src/generated/mssql`.
Edit the `.g4` grammar files; do not hand-edit generated Python, token, or
interpreter files. Regeneration may replace those files.

If PowerShell cannot find the script, run this from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\generate_mssql_parser.ps1
```

If the script cannot locate Java, run the generator commands directly with
your installed `java.exe` path. Replace the example JDK folder if yours differs:

```powershell
$Java = "C:\Program Files\Eclipse Adoptium\jdk-25.0.5.10002-hotspot\bin\java.exe"
$Root = (Get-Location).Path
$Jar = Join-Path $Root "src\antlr-4.13.2-complete.jar"
$Grammar = Join-Path $Root "src\grammar\mssql"
$Output = Join-Path $Root "src\generated\mssql"
New-Item -ItemType Directory -Force -Path $Output | Out-Null
Push-Location $Grammar
try {
    & $Java -jar $Jar -Dlanguage=Python3 -visitor -no-listener -o $Output TSqlLexer.g4
    if ($LASTEXITCODE -ne 0) { throw "Lexer generation failed." }
    & $Java -jar $Jar -Dlanguage=Python3 -visitor -no-listener -lib $Output -o $Output TSqlParser.g4
    if ($LASTEXITCODE -ne 0) { throw "Parser generation failed." }
}
finally {
    Pop-Location
}
```

The generated Python modules are needed at runtime. The grammar sources,
ANTLR JAR, `.tokens`, and `.interp` files are generation assets and can be
omitted from a runtime image only if generation is not performed there.

There is no MySQL grammar in this repository. The MySQL parser-generation
script is a placeholder and intentionally exits with an explanatory error.
