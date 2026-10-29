"""
utils/sql.py  [NEW]

[FIX] DatabaseHandler used `schema_sql.split(";")`.  That breaks as soon as a semicolon
appears inside a string literal, a JSON default or a comment, and a failure half-way left
the connection with FOREIGN_KEY_CHECKS = 0 forever.  This small state machine splits a SQL
script into statements while respecting quotes and comments.

It intentionally does NOT support `DELIMITER` (stored procedures/triggers).  If you ever
need those, keep them in their own migration file and run them with a different tool.
"""
from __future__ import annotations


def split_sql_statements(script: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []

    in_single = in_double = in_backtick = False
    in_line_comment = in_block_comment = False
    i = 0
    n = len(script)

    while i < n:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < n else ""

        # ---- inside a comment: swallow characters until the comment ends -------------
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                current.append(ch)  # keep the newline so statements stay readable
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        # ---- inside a quoted string ---------------------------------------------------
        if in_single or in_double or in_backtick:
            current.append(ch)
            # backslash escapes the next character in '...' and "..." strings
            if ch == "\\" and (in_single or in_double) and nxt:
                current.append(nxt)
                i += 2
                continue
            if in_single and ch == "'":
                in_single = False
            elif in_double and ch == '"':
                in_double = False
            elif in_backtick and ch == "`":
                in_backtick = False
            i += 1
            continue

        # ---- normal code --------------------------------------------------------------
        if ch == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "#":
            in_line_comment = True
            i += 1
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "`":
            in_backtick = True
        elif ch == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
            i += 1
            continue

        current.append(ch)
        i += 1

    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements
