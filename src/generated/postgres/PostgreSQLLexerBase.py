"""Runtime helpers required by the PostgreSQL ANTLR lexer grammar.

Python port of the grammar's PostgreSQLLexerBase.cs support class.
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

from antlr4 import Lexer
from antlr4.Token import Token


class PostgreSQLLexerBase(Lexer):
    def __init__(self, input_stream, output=None):
        super().__init__(input_stream, output)
        self._dollar_quote_tags: list[str] = []

    def PushTag(self) -> None:
        self._dollar_quote_tags.append(self.text)

    def IsTag(self) -> bool:
        return bool(self._dollar_quote_tags) and self.text == self._dollar_quote_tags[-1]

    def PopTag(self) -> None:
        if self._dollar_quote_tags:
            self._dollar_quote_tags.pop()

    def UnterminatedBlockCommentDebugAssert(self) -> None:
        assert self._input.LA(1) == Token.EOF

    def CheckLaMinus(self) -> bool:
        return self._input.LA(1) != ord("-")

    def CheckLaStar(self) -> bool:
        return self._input.LA(1) != ord("*")

    def CharIsLetter(self) -> bool:
        value = self._input.LA(-1)
        return value != Token.EOF and chr(value).isalpha()

    def HandleNumericFail(self) -> None:
        self._input.seek(self._input.index - 2)
        self.type = self.Integral

    def HandleLessLessGreaterGreater(self) -> None:
        if self.text == "<<":
            self.type = self.LESS_LESS
        elif self.text == ">>":
            self.type = self.GREATER_GREATER

    def CheckIfUtf32Letter(self) -> bool:
        high = self._input.LA(-2)
        low = self._input.LA(-1)
        if high == Token.EOF or low == Token.EOF:
            return False
        try:
            value = chr(high) + chr(low)
            if 0xD800 <= high <= 0xDBFF and 0xDC00 <= low <= 0xDFFF:
                value = chr(0x10000 + ((high - 0xD800) << 10) + (low - 0xDC00))
            return value.isalpha()
        except ValueError:
            return False

    def IsSemiColon(self) -> bool:
        return self._input.LA(1) == ord(";")
