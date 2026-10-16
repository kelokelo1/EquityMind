"""Text2SQL AST 安全沙箱：基于 sqlglot 解析生成的 SQL，仅允许单条只读 SELECT/WITH 语句，
禁止任何 DDL/DML、系统表探测与多语句拼接，并强制注入 LIMIT 上限。"""
from __future__ import annotations

import sqlglot
from sqlglot import exp

MAX_ROW_LIMIT = 200

FORBIDDEN_TABLE_PREFIXES = ("pg_", "information_schema")

FORBIDDEN_EXPRESSION_TYPES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.TruncateTable,
    exp.Grant,
    exp.Attach,
    exp.Command,
)


class SQLValidationError(ValueError):
    pass


def validate_and_enforce_limit(sql: str) -> str:
    """校验 SQL 安全性并强制注入/收紧 LIMIT，返回可安全执行的 SQL 字符串。

    校验失败会抛出 SQLValidationError，上层 engine.py 据此触发自愈重试。
    """
    sql = sql.strip().rstrip(";")
    try:
        statements = sqlglot.parse(sql, dialect="postgres")
    except Exception as exc:  # noqa: BLE001
        raise SQLValidationError(f"SQL 语法解析失败：{exc}") from exc

    if len(statements) != 1 or statements[0] is None:
        raise SQLValidationError("仅允许单条 SQL 语句，检测到多语句拼接")

    root = statements[0]
    if not isinstance(root, (exp.Select, exp.With)):
        raise SQLValidationError("仅允许 SELECT 或 WITH ... SELECT 语句")

    for forbidden_type in FORBIDDEN_EXPRESSION_TYPES:
        if list(root.find_all(forbidden_type)):
            raise SQLValidationError(f"检测到禁止的语句类型：{forbidden_type.__name__}")

    for table in root.find_all(exp.Table):
        table_name = (table.name or "").lower()
        schema_name = (table.db or "").lower()
        catalog_name = (table.catalog or "").lower()
        full_name = ".".join(part for part in [catalog_name, schema_name, table_name] if part)
        if any(table_name.startswith(prefix) or schema_name.startswith(prefix) or full_name.startswith(prefix) for prefix in FORBIDDEN_TABLE_PREFIXES):
            raise SQLValidationError(f"禁止访问系统表：{full_name or table_name}")

    existing_limit = root.args.get("limit") if isinstance(root, exp.Select) else None
    select_root = root if isinstance(root, exp.Select) else root.this

    if isinstance(select_root, exp.Select):
        current_limit_expr = select_root.args.get("limit")
        if current_limit_expr is not None:
            try:
                current_limit_value = int(current_limit_expr.expression.this)
            except (AttributeError, TypeError, ValueError):
                current_limit_value = MAX_ROW_LIMIT
            final_limit = min(current_limit_value, MAX_ROW_LIMIT)
        else:
            final_limit = MAX_ROW_LIMIT
        select_root.set("limit", exp.Limit(expression=exp.Literal.number(final_limit)))

    return root.sql(dialect="postgres")
