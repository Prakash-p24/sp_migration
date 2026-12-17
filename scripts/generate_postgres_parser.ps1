$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Jar = Join-Path $Root "src\antlr-4.13.2-complete.jar"
$Grammar = Join-Path $Root "src\grammar\postgres"
$Output = Join-Path $Root "src\generated\postgres"

$Java = (Get-Command java -ErrorAction SilentlyContinue).Source
if (-not $Java) {
    # Support standard Windows Adoptium installs when Java is not on PATH.
    $Java = Get-ChildItem -Path "C:\Program Files\Eclipse Adoptium" `
        -Filter java.exe -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.DirectoryName -match "\\bin$" } |
        Sort-Object FullName -Descending |
        Select-Object -First 1 -ExpandProperty FullName
}
if (-not $Java) {
    throw "Java was not found on PATH or under C:\Program Files\Eclipse Adoptium. Install a JDK or add java.exe to PATH."
}
if (-not (Test-Path -LiteralPath $Jar)) {
    throw "ANTLR JAR not found: $Jar"
}
foreach ($file in @("PostgreSQLLexer.g4", "PostgreSQLParser.g4")) {
    if (-not (Test-Path -LiteralPath (Join-Path $Grammar $file))) {
        throw "Grammar file not found: $(Join-Path $Grammar $file)"
    }
}

New-Item -ItemType Directory -Force -Path $Output | Out-Null
Push-Location $Grammar
try {
    & $Java -jar $Jar -Dlanguage=Python3 -o $Output PostgreSQLLexer.g4
    if ($LASTEXITCODE -ne 0) { throw "ANTLR lexer generation failed (exit $LASTEXITCODE)." }

    & $Java -jar $Jar -Dlanguage=Python3 -visitor -no-listener -lib $Output -o $Output PostgreSQLParser.g4
    if ($LASTEXITCODE -ne 0) { throw "ANTLR parser generation failed (exit $LASTEXITCODE)." }
}
finally {
    Pop-Location
}
