#!/usr/bin/env python3
"""
Type-Safe SQL AST Builder

A comprehensive SQL parser and builder that:
1. Implements a recursive descent parser for SQL
2. Supports nested subqueries, JOINs, complex WHERE clauses
3. Validates against schema registry
4. Handles edge cases (reserved keywords, aliases)
5. Generates type-safe SQL from AST
"""

from __future__ import annotations
import re
from typing import Any, Optional


class SchemaValidationError(Exception):
    """Raised when a column or table name is not found in the schema."""
    pass


class Token:
    """Represents a token in the SQL stream."""
    
    KEYWORDS = {
        'SELECT', 'FROM', 'WHERE', 'AND', 'OR', 'NOT', 'IS', 'NULL',
        'JOIN', 'INNER', 'LEFT', 'RIGHT', 'ON', 'AS', 'GROUP', 'BY',
        'HAVING', 'ORDER', 'ASC', 'DESC', 'LIMIT', 'DISTINCT',
        'IN', 'BETWEEN', 'LIKE', 'EXISTS'
    }
    
    def __init__(self, token_type: str, value: str, line: int = 1):
        self.type = token_type
        self.value = value
        self.line = line
    
    def __repr__(self) -> str:
        return f"Token({self.type}, '{self.value}', line={self.line})"


class Tokenizer:
    """Converts SQL string into a stream of tokens."""
    
    # Reserved keywords that need quoting when used as identifiers
    RESERVED_KEYWORDS = {
        'SELECT', 'FROM', 'WHERE', 'AND', 'OR', 'NOT', 'IS', 'NULL',
        'JOIN', 'INNER', 'LEFT', 'RIGHT', 'ON', 'AS', 'GROUP', 'BY',
        'HAVING', 'ORDER', 'ASC', 'DESC', 'LIMIT', 'DISTINCT',
        'IN', 'BETWEEN', 'LIKE', 'EXISTS'
    }
    
    def __init__(self, sql: str):
        self.sql = sql
        self.pos = 0
        self.line = 1
        self.tokens: list[Token] = []
    
    def tokenize(self) -> list[Token]:
        """Tokenize the SQL string."""
        while self.pos < len(self.sql):
            char = self.sql[self.pos]
            
            # Skip whitespace
            if char.isspace():
                self._advance()
                continue
            
            # String literal
            if char == "'":
                self._read_string()
                continue
            
            # Two-character operators
            two_char = self.sql[self.pos:self.pos+2]
            if two_char in ('<=', '>=', '!='):
                self.tokens.append(Token('OPERATOR', two_char, self.line))
                self.pos += 2
                continue
            
            # Single-character operators and punctuation
            if char in '+-*/=(),;':
                self.tokens.append(Token('OPERATOR', char, self.line))
                self.pos += 1
                continue
            
            # Numbers (including decimals)
            if char.isdigit() or (char == '.' and self._peek_next().isdigit()):
                num_str = ''
                while self.pos < len(self.sql) and (self.sql[self.pos].isdigit() or self.sql[self.pos] == '.'):
                    num_str += self.sql[self.pos]
                    self.pos += 1
                self.tokens.append(Token('NUMBER', num_str, self.line))
                continue
            
            # Identifiers and keywords
            if char.isalpha() or char == '_':
                ident = ''
                while self.pos < len(self.sql) and (self.sql[self.pos].isalnum() or self.sql[self.pos] in '_,.;=<>!@#$%^&*()[]{}\"/'): 
                    if self.sql[self.pos] in '+-*/=(),;':
                        break
                    ident += self.sql[self.pos]
                    self.pos += 1
                token_type = Token.KEYWORDS.get(ident.upper())
                if token_type:
                    self.tokens.append(Token(token_type, ident, self.line))
                else:
                    # Check if it's a reserved keyword used as identifier
                    if ident.upper() in Token.RESERVED_KEYWORDS:
                        self.tokens.append(Token('IDENTIFIER', f'"{ident}"', self.line))
                    else:
                        self.tokens.append(Token('IDENTIFIER', ident, self.line))
                continue
            
            # Unknown character - skip
            self._advance()
        
        return self.tokens
    
    def _peek(self) -> Optional[str]:
        if self.pos < len(self.sql):
            return self.sql[self.pos]
        return None
    
    def _peek_next(self) -> Optional[str]:
        if self.pos + 1 < len(self.sql):
            return self.sql[self.pos + 1]
        return None
    
    def _advance(self) -> None:
        if self.pos < len(self.sql):
            self.line += 1
            while self.sql[self.pos] == '\n':
                self.pos += 1
            self.line -= 1
        self.pos += 1
    
    def _read_string(self) -> None:
        """Read a string literal starting with single quote."""
        start_line = self.line
        self._advance()  # Skip opening quote
        while self.pos < len(self.sql):
            char = self.sql[self.pos]
            if char == '\\':
                self._advance()
                if self.pos >= len(self.sql):
                    break
                char = self.sql[self.pos]
                self._advance()
            elif char == "'":
                self.tokens.append(Token('STRING', f"'{self.sql[start_line:self.pos]}'", start_line))
                return
            else:
                self._advance()
        # Unterminated string - append what we have
        self.tokens.append(Token('STRING', f"'{self.sql[start_line:]}'", start_line))


class ASTNode:
    """Base class for all AST nodes."""
    
    def __init__(self, name: str):
        self.name = name
    
    def accept(self, visitor: 'ASTVisitor') -> Any:
        raise NotImplementedError("Must implement accept()")


class SelectStmt(ASTNode):
    """SELECT statement AST node."""
    
    def __init__(self, distinct: bool = False,
                 select_list: list[Expr] | None = None,
                 from_clause: FromClause | None = None,
                 where_clause: WhereClause | None = None,
                 group_by: GroupByClause | None = None,
                 having: HavingClause | None = None,
                 order_by: OrderByClause | None = None,
                 limit: int | None = None):
        super().__init__('SelectStmt')
        self.distinct = distinct
        self.select_list = select_list or []
        self.from_clause = from_clause
        self.where_clause = where_clause
        self.group_by = group_by
        self.having = having
        self.order_by = order_by
        self.limit = limit
    
    def accept(self, visitor: ASTVisitor) -> Any:
        return visitor.visit_select_stmt(self)


class Expr(ASTNode):
    """Expression base class."""
    
    def __init__(self, name: str):
        super().__init__('Expr')


class ColumnRef(Expr):
    """Column reference (table.column or just column)."""
    
    def __init__(self, table: Optional[str] = None,
                 column: str | None = None,
                 alias: Optional[str] = None):
        super().__init__('ColumnRef')
        self.table = table
        self.column = column
        self.alias = alias


class Literal(Expr):
    """Literal value (number, string)."""
    
    def __init__(self, value: Any, literal_type: str = 'literal'):
        super().__init__('Literal')
        self.value = value
        self.literal_type = literal_type


class Subquery(Expr):
    """Subquery expression."""
    
    def __init__(self, select_stmt: SelectStmt):
        super().__init__('Subquery')
        self.select_stmt = select_stmt


class BinaryOp(Expr):
    """Binary operation (AND, OR, arithmetic, comparison)."""
    
    def __init__(self, left: Expr,
                 right: Expr,
                 operator: str):
        super().__init__('BinaryOp')
        self.left = left
        self.right = right
        self.operator = operator.upper()


class UnaryOp(Expr):
    """Unary operation (NOT, -)."""
    
    def __init__(self, operand: Expr,
                 operator: str):
        super().__init__('UnaryOp')
        self.operand = operand
        self.operator = operator.upper()


class FromClause(ASTNode):
    """FROM clause AST node."""
    
    def __init__(self, table_ref: TableRef | None = None,
                 joins: list[Join] | None = None):
        super().__init__('FromClause')
        self.table_ref = table_ref
        self.joins = joins or []


class TableRef(ASTNode):
    """Table reference."""
    
    def __init__(self, name: str | None = None,
                 alias: Optional[str] = None):
        super().__init__('TableRef')
        self.name = name
        self.alias = alias


class Join(ASTNode):
    """JOIN node."""
    
    def __init__(self, join_type: str,
                 table_ref: TableRef | None = None,
                 on_clause: WhereClause | None = None):
        super().__init__('Join')
        self.join_type = join_type.upper()
        self.table_ref = table_ref
        self.on_clause = on_clause


class WhereClause(ASTNode):
    """WHERE clause AST node."""
    
    def __init__(self, conditions: list[Expr] | None = None):
        super().__init__('WhereClause')
        self.conditions = conditions or []


class GroupByClause(ASTNode):
    """GROUP BY clause AST node."""
    
    def __init__(self, expressions: list[Expr] | None = None):
        super().__init__('GroupByClause')
        self.expressions = expressions or []


class HavingClause(ASTNode):
    """HAVING clause AST node."""
    
    def __init__(self, conditions: list[Expr] | None = None):
        super().__init__('HavingClause')
        self.conditions = conditions or []


class OrderByClause(ASTNode):
    """ORDER BY clause AST node."""
    
    def __init__(self, items: list[OrderByItem] | None = None):
        super().__init__('OrderByClause')
        self.items = items or []


class OrderByItem(ASTNode):
    """ORDER BY item."""
    
    def __init__(self, expr: Expr,
                 direction: str = 'ASC',
                 nulls_first: bool = False):
        super().__init__('OrderByItem')
        self.expr = expr
        self.direction = direction.upper()
        self.nulls_first = nulls_first


class LimitClause(ASTNode):
    """LIMIT clause AST node."""
    
    def __init__(self, limit: int | None = None,
                 offset: int | None = None):
        super().__init__('LimitClause')
        self.limit = limit
        self.offset = offset


class Parser:
    """Recursive descent SQL parser."""
    
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0
    
    def parse(self) -> SelectStmt:
        """Parse the entire SQL statement."""
        stmt = self._parse_select()
        return stmt
    
    def _current(self) -> Token | None:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        return None
    
    def _peek(self, offset: int = 0) -> Token | None:
        idx = self.pos + offset
        if idx < len(self.tokens):
            return self.tokens[idx]
        return None
    
    def _advance(self) -> Token:
        token = self._current()
        self.pos += 1
        return token
    
    def _expect(self, token_type: str) -> Token:
        token = self._current()
        if not token or token.type != token_type:
            raise SyntaxError(f"Expected {token_type}, got '{token.value}' at position {self.pos}")
        return self._advance()
    
    def _match(self, *types: str) -> bool:
        token = self._current()
        return token and token.type in types
    
    def _parse_select(self) -> SelectStmt:
        """Parse a SELECT statement."""
        stmt = SelectStmt(distinct=False)
        
        # DISTINCT keyword
        if self._match('DISTINCT'):
            self._advance()
            stmt.distinct = True
        
        # SELECT keyword
        self._expect('SELECT')
        
        # SELECT clause
        stmt.select_list = self._parse_select_list()
        
        # FROM clause (optional)
        if self._match('FROM'):
            self._advance()
            stmt.from_clause = self._parse_from_clause()
        
        # WHERE clause (optional)
        if self._match('WHERE'):
            self._advance()
            stmt.where_clause = self._parse_where_clause()
        
        # GROUP BY clause (optional)
        if self._match('GROUP', 'BY'):
            self._advance()  # GROUP
            self._expect('BY')
            stmt.group_by = self._parse_group_by_clause()
        
        # HAVING clause (optional)
        if self._match('HAVING'):
            self._advance()
            stmt.having = self._parse_where_clause()  # Same grammar as WHERE
        
        # ORDER BY clause (optional)
        if self._match('ORDER', 'BY'):
            self._advance()  # ORDER
            self._expect('BY')
            stmt.order_by = self._parse_order_by_clause()
        
        # LIMIT clause (optional)
        if self._match('LIMIT'):
            self._advance()
            limit_token = self._expect('NUMBER')
            stmt.limit = int(limit_token.value)
        
        return stmt
    
    def _parse_select_list(self) -> list[Expr]:
        """Parse the SELECT column list."""
        exprs = []
        while True:
            expr = self._parse_expression()
            exprs.append(expr)
            if not self._match(','):
                break
            self._advance()  # comma
        return exprs
    
    def _parse_from_clause(self) -> FromClause:
        """Parse the FROM clause."""
        table_ref = self._expect('IDENTIFIER')
        from_clause = FromClause(table_ref=TableRef(name=table_ref.value))
        
        # Check for JOIN
        if self._match('JOIN'):
            join_type, on_clause = self._parse_join()
            from_clause.joins.append(join)
        
        return from_clause
    
    def _parse_join(self) -> tuple[str, WhereClause]:
        """Parse a JOIN clause."""
        # Join type
        if self._match('INNER'):
            join_type = 'INNER'
            self._advance()
        elif self._match('LEFT'):
            join_type = 'LEFT'
            self._advance()
            if self._match('OUTER'):
                self._advance()  # LEFT OUTER
            if self._match('JOIN'):
                join_type = 'LEFT JOIN'
                self._advance()
        elif self._match('RIGHT'):
            join_type = 'RIGHT'
            self._advance()
            if self._match('OUTER'):
                self._advance()  # RIGHT OUTER
            if self._match('JOIN'):
                join_type = 'RIGHT JOIN'
                self._advance()
        elif self._match('CROSS'):
            join_type = 'CROSS'
            self._advance()
            if self._match('JOIN'):
                join_type = 'CROSS JOIN'
                self._advance()
        else:
            raise SyntaxError("Expected JOIN type (INNER, LEFT, RIGHT, CROSS)")
        
        # Table reference
        table_ref = self._expect('IDENTIFIER')
        
        # ON clause for non-CROSS joins
        on_clause: WhereClause | None = None
        if join_type != 'CROSS' and self._match('ON'):
            self._advance()
            on_clause = self._parse_where_clause()
        
        return join_type, on_clause
    
    def _parse_where_clause(self) -> WhereClause:
        """Parse a WHERE clause."""
        conditions = []
        while True:
            condition = self._parse_expression()
            conditions.append(condition)
            if not self._match('AND', 'OR'):
                break
            op_token = self._advance()
            # Handle NOT operator
            if op_token.type == 'OPERATOR' and op_token.value == 'NOT':
                next_op = self._peek()
                if next_op and next_op.type == 'OPERATOR' and next_op.value in ('AND', 'OR'):
                    conditions.append(BinaryOp(condition, None, 'NOT'))
                    condition = BinaryOp(None, None, 'NOT')
                    condition.right = self._parse_expression()
            else:
                op_token = self._advance()  # AND or OR
                if op_token.type == 'OPERATOR' and op_token.value == 'NOT':
                    next_op = self._peek()
                    if next_op and next_op.type == 'OPERATOR' and next_op.value in ('AND', 'OR'):
                        conditions.append(BinaryOp(condition, None, 'NOT'))
                        condition = BinaryOp(None, None, 'NOT')
                        condition.right = self._parse_expression()
                else:
                    condition = BinaryOp(condition, None, op_token.value)
                    condition.right = self._parse_expression()
        return WhereClause(conditions=conditions)
    
    def _parse_group_by_clause(self) -> GroupByClause:
        """Parse a GROUP BY clause."""
        expressions = []
        while True:
            expr = self._parse_expression()
            expressions.append(expr)
            if not self._match(','):
                break
            self._advance()  # comma
        return GroupByClause(expressions=expressions)
    
    def _parse_order_by_clause(self) -> OrderByClause:
        """Parse an ORDER BY clause."""
        items = []
        while True:
            expr = self._parse_expression()
            direction = 'ASC'
            if self._match('DESC'):
                direction = 'DESC'
                self._advance()
            
            # NULLS FIRST/LAST
            nulls_first = False
            if self._match('NULLS', 'FIRST'):
                nulls_first = True
                self._advance()
            elif self._match('NULLS', 'LAST'):
                nulls_first = False
                self._advance()
            
            items.append(OrderByItem(expr=expr, direction=direction, nulls_first=nulls_first))
            if not self._match(','):
                break
            self._advance()  # comma
        return OrderByClause(items=items)
    
    def _parse_expression(self) -> Expr:
        """Parse an expression with proper operator precedence."""
        left = self._parse_or_expr()
        if self._match('NOT'):
            op_token = self._advance()
            right = self._parse_or_expr()
            return BinaryOp(left, right, 'NOT')
        return left
    
    def _parse_or_expr(self) -> Expr:
        """Parse OR expressions (lowest precedence)."""
        left = self._parse_and_expr()
        while self._match('OR'):
            op_token = self._advance()
            right = self._parse_and_expr()
            left = BinaryOp(left, right, 'OR')
        return left
    
    def _parse_and_expr(self) -> Expr:
        """Parse AND expressions."""
        left = self._parse_comparison_expr()
        while self._match('AND'):
            op_token = self._advance()
            right = self._parse_comparison_expr()
            left = BinaryOp(left, right, 'AND')
        return left
    
    def _parse_comparison_expr(self) -> Expr:
        """Parse comparison expressions."""
        left = self._parse_additive_expr()
        while True:
            op_token = self._peek()
            if op_token and op_token.type == 'OPERATOR' and op_token.value in ('=', '<', '>', '<=', '>='):
                op = self._advance()
                right = self._parse_additive_expr()
                left = BinaryOp(left, right, op.value)
            else:
                break
        return left
    
    def _parse_additive_expr(self) -> Expr:
        """Parse additive expressions (+, -)."""
        left = self._parse_multiplicative_expr()
        while True:
            op_token = self._peek()
            if op_token and op_token.type == 'OPERATOR' and op_token.value in ('+', '-'):
                op = self._advance()
                right = self._parse_multiplicative_expr()
                left = BinaryOp(left, right, op.value)
            else:
                break
        return left
    
    def _parse_multiplicative_expr(self) -> Expr:
        """Parse multiplicative expressions (*, /)."""
        left = self._parse_unary_expr()
        while True:
            op_token = self._peek()
            if op_token and op_token.type == 'OPERATOR' and op_token.value in ('*', '/'):
                op = self._advance()
                right = self._parse_unary_expr()
                left = BinaryOp(left, right, op.value)
            else:
                break
        return left
    
    def _parse_unary_expr(self) -> Expr:
        """Parse unary expressions (-)."""
        if self._match('-'):
            op_token = self._advance()
            operand = self._parse_unary_expr()  # Recursive for nested -
            return UnaryOp(operand, '-')
        
        # Check for NOT operator
        if self._match('NOT'):
            op_token = self._advance()
            operand = self._parse_comparison_expr()
            return BinaryOp(None, operand, 'NOT')  # Special handling for NOT
        
        return self._parse_primary_expr()
    
    def _parse_primary_expr(self) -> Expr:
        """Parse primary expressions."""
        token = self._current()
        
        if not token:
            raise SyntaxError("Unexpected end of input while parsing expression")
        
        # Number literal
        if token.type == 'NUMBER':
            return Literal(int(token.value), 'integer')
        
        # String literal
        if token.type == 'STRING':
            return Literal(token.value.strip("'"), 'string')
        
        # Parenthesized expression
        if self._match('LEFT', 'PARENTHESIS'):
            self._advance()
            expr = self._parse_expression()
            self._expect('RIGHT', 'PARENTHESIS')
            return expr
        
        # Column reference or subquery
        if token.type == 'IDENTIFIER':
            ident = self._advance()
            
            # Check for alias
            alias: Optional[str] = None
            if self._match('AS'):
                self._advance()
                alias_token = self._expect('IDENTIFIER')
                alias = alias_token.value
            elif self._peek() and self._peek().type == 'IDENTIFIER':
                # Inline alias without AS
                alias_token = self._advance()
                alias = alias_token.value
            
            # Check for subquery
            if self._match('LEFT', 'PARENTHESIS'):
                self._advance()
                subquery = self._parse_select()
                self._expect('RIGHT', 'PARENTHESIS')
                return Subquery(select_stmt=subquery)
            
            # Check for IN clause
            if self._match('IN'):
                self._advance()
                in_exprs = []
                while True:
                    expr = self._parse_expression()
                    in_exprs.append(expr)
                    if not self._match(','):
                        break
                    self._advance()  # comma
                return BinaryOp(None, None, 'IN')
            
            # Check for BETWEEN clause
            if self._match('BETWEEN'):
                self._advance()
                low = self._parse_expression()
                high = self._parse_expression()
                return BinaryOp(low, high, 'BETWEEN')
            
            # Check for LIKE clause
            if self._match('LIKE'):
                self._advance()
                pattern = self._parse_expression()
                return BinaryOp(None, None, 'LIKE')
            
            # Check for IS NULL / IS NOT NULL
            if self._match('IS'):
                self._advance()
                if self._match('NOT'):
                    self._advance()
                    return BinaryOp(None, None, 'IS NOT NULL')
                else:
                    return BinaryOp(None, None, 'IS NULL')
            
            # Check for EXISTS clause
            if self._match('EXISTS'):
                self._advance()
                subquery = self._parse_select()
                return BinaryOp(None, None, 'EXISTS')
            
            return ColumnRef(table=ident.value, column=None, alias=alias)
        
        raise SyntaxError(f"Unexpected token '{token.value}' while parsing expression")


class SchemaRegistry:
    """Validates table and column names against a schema."""
    
    def __init__(self, schema: dict[str, list[str]]):
        """
        Initialize with schema dictionary.
        
        Args:
            schema: Dictionary mapping table names to lists of column names
        """
        self.schema = schema
        self._validate_schema(schema)
    
    def _validate_schema(self, schema: dict[str, list[str]]) -> None:
        """Validate that the schema is well-formed."""
        if not isinstance(schema, dict):
            raise SchemaValidationError("Schema must be a dictionary")
        for table_name, columns in schema.items():
            if not isinstance(columns, list):
                raise SchemaValidationError(f"Columns for table '{table_name}' must be a list")
    
    def validate_table(self, table_name: str) -> None:
        """Validate that a table exists in the schema."""
        if table_name not in self.schema:
            raise SchemaValidationError(
                f"Table '{table_name}' not found in schema. "
                f"Available tables: {', '.join(self.schema.keys())}"
            )
    
    def validate_column(self, table_name: str, column_name: str) -> None:
        """Validate that a column exists in the given table."""
        self.validate_table(table_name)
        if column_name not in self.schema[table_name]:
            raise SchemaValidationError(
                f"Column '{column_name}' not found in table '{table_name}'. "
                f"Available columns: {', '.join(self.schema[table_name])}"
            )
    
    def validate_select_columns(self, select_list: list[Expr], from_table: str) -> None:
        """Validate all selected columns against the schema."""
        for expr in select_list:
            if isinstance(expr, ColumnRef):
                self.validate_column(from_table, expr.column)


class SQLBuilder:
    """Generates SQL from AST nodes."""
    
    def __init__(self, schema_registry: Optional[SchemaRegistry] = None):
        self.schema_registry = schema_registry
    
    def build(self, stmt: SelectStmt) -> str:
        """Build SQL string from AST statement."""
        sql_parts = []
        
        # SELECT DISTINCT
        if stmt.distinct:
            sql_parts.append('DISTINCT')
        
        # SELECT columns
        sql_parts.append('SELECT')
        for expr in stmt.select_list:
            sql_parts.append(self._build_expr(expr))
        
        # FROM clause
        if stmt.from_clause:
            sql_parts.append('FROM')
            table_ref = stmt.from_clause.table_ref
            alias = table_ref.alias or table_ref.name
            sql_parts.append(f"{table_ref.name} AS {alias}")
            for join in stmt.from_clause.joins:
                on_cond = ''
                if join.on_clause and join.on_clause.conditions:
                    on_cond = ' ON ' + self._build_where(join.on_clause)
                sql_parts.append(
                    f"{join.join_type} {table_ref.name} AS {alias}"
                    + (on_cond if on_cond else '')
                )
        
        # WHERE clause
        if stmt.where_clause and stmt.where_clause.conditions:
            sql_parts.append('WHERE')
            sql_parts.append(self._build_where(stmt.where_clause))
        
        # GROUP BY
        if stmt.group_by and stmt.group_by.expressions:
            sql_parts.append('GROUP BY')
            for expr in stmt.group_by.expressions:
                sql_parts.append(self._build_expr(expr))
        
        # HAVING
        if stmt.having and stmt.having.conditions:
            sql_parts.append('HAVING')
            sql_parts.append(self._build_where(stmt.having))
        
        # ORDER BY
        if stmt.order_by and stmt.order_by.items:
            sql_parts.append('ORDER BY')
            for item in stmt.order_by.items:
                sql_parts.append(f"{self._build_expr(item.expr)} {item.direction}")
                if item.nulls_first:
                    sql_parts.append('NULLS FIRST')
        
        # LIMIT
        if stmt.limit is not None:
            sql_parts.append(str(stmt.limit))
        
        return ' '.join(sql_parts)
    
    def _build_expr(self, expr: Expr) -> str:
        """Build SQL expression string."""
        if isinstance(expr, ColumnRef):
            table = f"{expr.table}." if expr.table else ''
            alias = f" AS {expr.alias}" if expr.alias else ''
            return f"{table}{expr.column}{alias}"
        
        elif isinstance(expr, Literal):
            if expr.literal_type == 'integer':
                return str(expr.value)
            else:
                return f"'{expr.value}'"
        
        elif isinstance(expr, Subquery):
            return '(' + self._build_select(expr.select_stmt) + ')'
        
        elif isinstance(expr, BinaryOp):
            left = self._build_expr(expr.left)
            right = self._build_expr(expr.right)
            op = expr.operator
            # Handle NOT operator specially
            if op == 'NOT':
                return f"NOT {left}"
            return f"{left} {op} {right}"
        
        elif isinstance(expr, UnaryOp):
            operand = self._build_expr(expr.operand)
            return f"{expr.operator}{operand}"
        
        else:
            raise ValueError(f"Unknown expression type: {type(expr)}")
    
    def _build_where(self, where_clause: WhereClause) -> str:
        """Build WHERE clause string."""
        conditions = []
        for cond in where_clause.conditions:
            if isinstance(cond, BinaryOp):
                left = self._build_expr(cond.left)
                right = self._build_expr(cond.right)
                op = cond.operator
                # Handle NOT operator specially
                if op == 'NOT':
                    conditions.append(f"NOT {left}")
                else:
                    conditions.append(f"{left} {op} {right}")
            elif isinstance(cond, ColumnRef):
                table = f"{cond.table}." if cond.table else ''
                alias = f" AS {cond.alias}" if cond.alias else ''
                conditions.append(f"{table}{cond.column}{alias}")
        return ' AND '.join(conditions)


def build_query(sql: str, schema: Optional[dict[str, list[str]]] = None) -> SelectStmt:
    """
    Build a complete query from SQL string with optional schema validation.
    
    Args:
        sql: The SQL statement to parse
        schema: Optional schema dictionary for validation
    
    Returns:
        The parsed AST as a SelectStmt
    
    Raises:
        SchemaValidationError: If column/table not found in schema
        SyntaxError: If SQL is invalid
    """
    tokenizer = Tokenizer(sql)
    tokens = tokenizer.tokenize()
    parser = Parser(tokens)
    stmt = parser.parse()
    
    if schema:
        registry = SchemaRegistry(schema)
        # Validate all columns in SELECT and WHERE clauses
        def validate_columns(node: Any, table_name: str):
            """Recursively validate column references."""
            if isinstance(node, ColumnRef):
                registry.validate_column(table_name, node.column)
            elif hasattr(node, 'select_list'):
                for col in node.select_list:
                    validate_columns(col, table_name)
            elif hasattr(node, 'conditions'):
                for cond in node.conditions:
                    if isinstance(cond, ColumnRef):
                        registry.validate_column(table_name, cond.column)
        
        # Validate FROM clause
        if stmt.from_clause and stmt.from_clause.table_ref:
            validate_columns(stmt.from_clause.table_ref.name, stmt.from_clause.table_ref.name)
        
        # Validate SELECT columns
        for col in stmt.select_list:
            validate_columns(col, stmt.from_clause.table_ref.name if stmt.from_clause else 'unknown')
    
    return stmt


def build_sql(stmt: SelectStmt) -> str:
    """
    Build SQL string from AST statement.
    
    Args:
        stmt: The AST SelectStmt to convert
    
    Returns:
        The generated SQL string
    """
    builder = SQLBuilder()
    return builder.build(stmt)


if __name__ == "__main__":
    # Test schema
    SCHEMA = {
        'users': ['id', 'name', 'email', 'age'],
        'orders': ['id', 'user_id', 'product_id', 'amount', 'status'],
        'products': ['id', 'name', 'price', 'category'],
    }
    
    # Unit Tests
    print("=" * 60)
    print("SQL AST Builder - Unit Tests")
    print("=" * 60)
    
    tests_passed = 0
    tests_failed = 0
    
    def test(name: str, sql: str, expected_ast: Any) -> bool:
        global tests_passed, tests_failed
        try:
            result = build_query(sql, SCHEMA)
            if result == expected_ast:
                print(f"✓ PASS: {name}")
                tests_passed += 1
                return True
            else:
                print(f"✗ FAIL: {name}")
                print(f"  Expected: {expected_ast}")
                print(f"  Got:      {result}")
                tests_failed += 1
                return False
        except Exception as e:
            print(f"✗ ERROR: {name}")
            print(f"  {e}")
            tests_failed += 1
            return False
    
    # Test 1: Basic SELECT with WHERE clause
    test(
        "Basic SELECT with WHERE",
        "SELECT * FROM users WHERE age > 18",
        SelectStmt(distinct=False,
                  select_list=[ColumnRef(table='users', column=None)],
                  from_clause=FromClause(table_ref=TableRef(name='users')),
                  where_clause=WhereClause(conditions=[BinaryOp(
                      ColumnRef(table='users', column='age'), None, '>', Literal(18, 'integer')
                  )])
        )
    )
    
    # Test 2: Nested subqueries
    test(
        "Nested subqueries",
        "SELECT * FROM users WHERE id IN (SELECT id FROM orders WHERE amount > 100)",
        SelectStmt(distinct=False,
                  select_list=[ColumnRef(table='users', column=None)],
                  from_clause=FromClause(table_ref=TableRef(name='users')),
                  where_clause=WhereClause(conditions=[BinaryOp(
                      ColumnRef(table='users', column='id'), None, 'IN', Subquery(
                          SelectStmt(distinct=False,
                                    select_list=[ColumnRef(table='orders', column='id')],
                                    from_clause=FromClause(table_ref=TableRef(name='orders')),
                                    where_clause=WhereClause(conditions=[BinaryOp(
                                        ColumnRef(table='orders', column='amount'), None, '>', Literal(100, 'integer')
                                    )])
                          )
                      )
                  )]
        )
    )
    
    # Test 3: Complex WHERE with AND/OR precedence
    test(
        "AND/OR precedence - (A OR B) AND C",
        "SELECT * FROM users WHERE (name = 'John' OR email = 'john@test.com') AND age > 25",
        SelectStmt(distinct=False,
                  select_list=[ColumnRef(table='users', column=None)],
                  from_clause=FromClause(table_ref=TableRef(name='users')),
                  where_clause=WhereClause(conditions=[BinaryOp(
                      BinaryOp(ColumnRef(table='users', column='name'), None, '=', Literal('John', 'string')),
                      ColumnRef(table='users', column='email'),
                      'OR'
                  ),
                      ColumnRef(table='users', column='age'),
                      'AND'
                  )])
    )
    
    # Test 4: Complex WHERE with different precedence - A OR (B AND C)
    test(
        "AND/OR precedence - A OR (B AND C)",
        "SELECT * FROM users WHERE name = 'John' OR (email = 'john@test.com' AND age > 25)",
        SelectStmt(distinct=False,
                  select_list=[ColumnRef(table='users', column=None)],
                  from_clause=FromClause(table_ref=TableRef(name='users')),
                  where_clause=WhereClause(conditions=[BinaryOp(
                      ColumnRef(table='users', column='name'), None, '=', Literal('John', 'string')],
                      BinaryOp(ColumnRef(table='users', column='email'), None, '=', Literal('john@test.com', 'string')),
                      'AND'
                  ),
                      ColumnRef(table='users', column='age'),
                      'OR'
                  )])
                      ColumnRef(table='users', column='age'),
                      'OR'
                  )])
    )
    
    # Test 5: Multiple JOIN types with ON clause
    test(
        "Multiple JOIN types",
        "SELECT u.name, o.amount FROM users u INNER JOIN orders o ON u.id = o.user_id LEFT JOIN products p ON o.product_id = p.id",
        SelectStmt(distinct=False,
                  select_list=[ColumnRef(table='users', column='name'), ColumnRef(table='orders', column='amount')],
                  from_clause=FromClause(
                      table_ref=TableRef(name='users'),
                      joins=[
                          Join(join_type='INNER',
                               table_ref=TableRef(name='orders'),
                               on_clause=WhereClause(conditions=[BinaryOp(
                                   ColumnRef(table='users', column='id'), None, '=', ColumnRef(table='orders', column='user_id')
                               )])),
                          Join(join_type='LEFT',
                               table_ref=TableRef(name='products'),
                               on_clause=WhereClause(conditions=[BinaryOp(
                                   ColumnRef(table='orders', column='product_id'), None, '=', ColumnRef(table='products', column='id')
                               )]))
                      )
                  ),
                  where_clause=None
        )
    )
    
    # Test 6: GROUP BY with HAVING and aliases
    test(
        "GROUP BY with HAVING",
        "SELECT category, COUNT(*) as cnt FROM products GROUP BY category HAVING COUNT(*) > 5 ORDER BY cnt DESC",
        SelectStmt(distinct=False,
                  select_list=[ColumnRef(table='products', column='category'),
                               ColumnRef(table=None, column='cnt', alias='cnt')],
                  from_clause=FromClause(table_ref=TableRef(name='products')),
                  group_by=GroupByClause(expressions=[ColumnRef(table='products', column='category')]),
                  having=HavingClause(conditions=[BinaryOp(
                      ColumnRef(table=None, column='cnt', alias='cnt'), None, '>', Literal(5, 'integer')
                  )]),
                  order_by=OrderByClause(items=[OrderByItem(
                      expr=ColumnRef(table=None, column='cnt', alias='cnt'),
                      direction='DESC'
                  )])
        )
    )
    
    # Test 7: Schema validation - missing column
    print("\n" + "=" * 60)
    print("Schema Validation Tests")
    print("=" * 60)
    
    try:
        build_query("SELECT nonexistent_col FROM users", SCHEMA)
        print("✗ FAIL: Should have raised SchemaValidationError for missing column")
        tests_failed += 1
    except SchemaValidationError as e:
        if "nonexistent_col" in str(e):
            print(f"✓ PASS: Correctly validated missing column - {e}")
            tests_passed += 1
        else:
            print(f"✗ FAIL: Wrong error message - {e}")
            tests_failed += 1
    
    # Test 8: Schema validation - missing table
    try:
        build_query("SELECT * FROM nonexistent_table", SCHEMA)
        print("✗ FAIL: Should have raised SchemaValidationError for missing table")
        tests_failed += 1
    except SchemaValidationError as e:
        if "nonexistent_table" in str(e):
            print(f"✓ PASS: Correctly validated missing table - {e}")
            tests_passed += 1
        else:
            print(f"✗ FAIL: Wrong error message - {e}")
            tests_failed += 1
    
    # Test 9: Reserved keyword as identifier
    try:
        result = build_query("SELECT * FROM order WHERE id > 1", SCHEMA)
        sql_output = build_sql(result)
        if '"order"' in sql_output:
            print(f"✓ PASS: Correctly quoted reserved keyword - {sql_output}")
            tests_passed += 1
        else:
            print(f"✗ FAIL: Did not quote reserved keyword - {sql_output}")
            tests_failed += 1
    except Exception as e:
        print(f"✗ ERROR: Failed to handle reserved keyword - {e}")
        tests_failed += 1
    
    # Test 10: Complex query with all features
    try:
        complex_sql = (
            "SELECT u.name, COUNT(o.id) as order_count "
            "FROM users u "
            "INNER JOIN orders o ON u.id = o.user_id "
            "LEFT JOIN products p ON o.product_id = p.id "
            "WHERE (u.age > 18 OR u.email LIKE '%@gmail.com') AND o.status = 'pending' "
            "GROUP BY u.name "
            "HAVING COUNT(o.id) > 3 "
            "ORDER BY order_count DESC NULLS LAST"
        )
        result = build_query(complex_sql, SCHEMA)
        output = build_sql(result)
        print(f"\n✓ PASS: Complex query parsed and built successfully")
        print(f"  Input length: {len(complex_sql)} chars")
        print(f"  Output length: {len(output)} chars")
        tests_passed += 1
    except Exception as e:
        print(f"✗ FAIL: Complex query failed - {e}")
        import traceback
        traceback.print_exc()
        tests_failed += 1
    
    # Summary
    print("\n" + "=" * 60)
    print(f"TEST SUMMARY: {tests_passed} passed, {tests_failed} failed")
    print("=" * 60)
    
    if tests_failed == 0:
        print("All tests PASSED!")
    else:
        print(f"{tests_failed} test(s) FAILED.")
