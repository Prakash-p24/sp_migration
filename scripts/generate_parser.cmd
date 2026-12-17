@echo off
setlocal

rem Usage: generate_parser.cmd [postgres|mssql]
set "DIALECT=%~1"
if not defined DIALECT set "DIALECT=postgres"

if /i "%DIALECT%"=="postgres" (
    set "SCRIPT=generate_postgres_parser.ps1"
    set "GRAMMAR_DIR=postgres"
    set "LEXER=PostgreSQLLexer.g4"
    set "PARSER=PostgreSQLParser.g4"
) else if /i "%DIALECT%"=="mssql" (
    set "SCRIPT=generate_mssql_parser.ps1"
    set "GRAMMAR_DIR=mssql"
    set "LEXER=TSqlLexer.g4"
    set "PARSER=TSqlParser.g4"
) else (
    echo Unsupported dialect "%DIALECT%". Use postgres or mssql.
    exit /b 2
)

rem Try the PowerShell generator with a process-scoped policy override first.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0%SCRIPT%"
if not errorlevel 1 exit /b 0

echo PowerShell generation failed; falling back to direct ANTLR commands.
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
set "JAR=%ROOT%\src\antlr-4.13.2-complete.jar"
set "GRAMMAR=%ROOT%\src\grammar\%GRAMMAR_DIR%"
set "OUTPUT=%ROOT%\src\generated\%GRAMMAR_DIR%"

if not exist "%JAR%" (
    echo ANTLR JAR not found: "%JAR%"
    exit /b 1
)

set "JAVA="
for /f "delims=" %%J in ('where java.exe 2^>nul') do if not defined JAVA set "JAVA=%%J"
if not defined JAVA (
    for /f "delims=" %%D in ('dir /b /ad /o-n "%ProgramFiles%\Eclipse Adoptium\jdk*" 2^>nul') do if not defined JAVA if exist "%ProgramFiles%\Eclipse Adoptium\%%D\bin\java.exe" set "JAVA=%ProgramFiles%\Eclipse Adoptium\%%D\bin\java.exe"
)
if not defined JAVA (
    echo Java was not found on PATH or under "%ProgramFiles%\Eclipse Adoptium".
    exit /b 1
)

if not exist "%GRAMMAR%\%LEXER%" (
    echo Lexer grammar not found: "%GRAMMAR%\%LEXER%"
    exit /b 1
)
if not exist "%GRAMMAR%\%PARSER%" (
    echo Parser grammar not found: "%GRAMMAR%\%PARSER%"
    exit /b 1
)
if not exist "%OUTPUT%" mkdir "%OUTPUT%"

pushd "%GRAMMAR%"
"%JAVA%" -jar "%JAR%" -Dlanguage=Python3 -o "%OUTPUT%" "%LEXER%"
if errorlevel 1 (
    popd
    echo ANTLR lexer generation failed.
    exit /b 1
)
"%JAVA%" -jar "%JAR%" -Dlanguage=Python3 -visitor -no-listener -lib "%OUTPUT%" -o "%OUTPUT%" "%PARSER%"
if errorlevel 1 (
    popd
    echo ANTLR parser generation failed.
    exit /b 1
)
popd
echo %DIALECT% parser generated in "%OUTPUT%".
exit /b 0
