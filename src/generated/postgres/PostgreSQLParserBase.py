"""Runtime helpers required by the PostgreSQL ANTLR parser grammar.

Python port of the grammar's PostgreSQLParserBase.cs support class.
Copyright (c) 2021-2023, Oleksii Kovalov. Licensed under the MIT License.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from antlr4 import Parser


class PostgreSQLParserBase(Parser):
    def ParseRoutineBody(self) -> None:
        """Keep the routine body as the grammar's string token.

        This grammar recognizes PostgreSQL CREATE FUNCTION/PROCEDURE options,
        but does not parse PL/pgSQL source embedded in AS string literals.
        The IR visitor extracts that source and marks it unsupported until a
        dedicated routine-body parser is implemented.
        """

    def OnlyAcceptableOps(self) -> bool:
        token = self._input.LT(1)
        return token is not None and token.text in {"!", "!!", "!=-"}
