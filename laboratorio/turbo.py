"""LABORATORIO: a mesma consulta nao e escrita duas vezes.

Medido em 25/12: numa partida simulada o bot faz perto de 80 consultas por jogada, e o tempo quase nao
esta no SQLite (que e em memoria): dois tercos dele o Django gasta ESCREVENDO o SQL, sempre os mesmos
cinquenta textos, com ids diferentes. Aqui o texto pronto fica guardado e so os valores mudam.

Vale so para a conexao do banco a parte (sandbox.py): nenhum remendo no Django, a mesa ao vivo nao passa
por aqui. O resultado nao muda, so o caminho ate ele:
    - a consulta so usa o texto guardado quando TUDO nela (tabelas, condicoes, ordem, limite, colunas) e
      igual; o que nao for simples (subconsulta, chave de JSON, funcao) segue pelo Django de sempre;
    - na primeira vez que um texto aparece, os valores separados aqui sao comparados com os do Django: se
      um nao bater, aquele tipo de consulta nunca e guardado;
    - com CHECK ligado (testes), TODA consulta e escrita dos dois jeitos e comparada.
"""
import uuid

from django.core.exceptions import EmptyResultSet
from django.db.models.expressions import Col
from django.db.models.lookups import Exact, GreaterThan, GreaterThanOrEqual, In, IsNull, LessThan, LessThanOrEqual, Lookup
from django.db.models.sql.compiler import SQLCompiler
from django.db.models.sql.datastructures import BaseTable, Join
from django.db.models.sql.query import Query
from django.db.models.sql.where import WhereNode

CHECK = False
_SIMPLE = (GreaterThan, GreaterThanOrEqual, LessThan, LessThanOrEqual)


class _Unknown(Exception):
    """Consulta que este arquivo nao sabe descrever: segue pelo Django."""


def _column(expression):
    if type(expression) is not Col:
        raise _Unknown
    return (expression.alias, id(expression.target), id(expression.output_field))


def _condition(node, compiler, params):
    """Descricao de uma condicao, com os valores postos em `params` na ordem em que o SQL os pede."""
    if type(node) is WhereNode:
        return (node.connector, node.negated, tuple([_condition(child, compiler, params) for child in node.children]))
    if not isinstance(node, Lookup) or node.bilateral_transforms:
        raise _Unknown
    column = _column(node.lhs)
    value = node.rhs
    if hasattr(value, 'as_sql') or hasattr(value, 'resolve_expression'):
        raise _Unknown
    kind = type(node)
    if isinstance(node, IsNull) or (isinstance(node, Exact) and isinstance(value, bool)):
        return (kind, column, value)
    if isinstance(node, In):
        text, values = node.process_rhs(compiler, compiler.connection)
        params.extend(values)
        return (kind, column, text)
    if isinstance(node, Exact) or isinstance(node, _SIMPLE):
        text, values = node.process_rhs(compiler, compiler.connection)
        params.extend(values)
        return (kind, column, text)
    raise _Unknown


def _joins(query):
    out = []
    for alias, join in query.alias_map.items():
        used = query.alias_refcount[alias] > 0
        if type(join) is BaseTable:
            out.append((alias, used, join.table_name))
        elif type(join) is Join and join.filtered_relation is None:
            out.append((alias, used, join.table_name, join.parent_alias, join.join_type, id(join.join_field), join.nullable))
        else:
            raise _Unknown
    return tuple(out)


def _frozen(value):
    if isinstance(value, dict):
        return tuple([(key, _frozen(inner)) for key, inner in value.items()])
    return value


def describe(compiler):
    """(descricao, valores) da consulta, ou _Unknown."""
    query = compiler.query
    if (type(query) is not Query or query.combinator or query.extra or query.extra_tables or query.extra_order_by or query.distinct_fields
            or query.explain_info or query.subquery or query._filtered_relations):
        raise _Unknown
    params = []
    mask = query.annotation_select_mask
    return (
        query.model, _joins(query), _condition(query.where, compiler, params), tuple([_column(col) for col in query.select]),
        query.values_select, query.default_cols, query.deferred_loading, _frozen(query.select_related), query.max_depth,
        tuple(query.annotations.items()), None if mask is None else frozenset(mask), query.group_by, query.order_by,
        query.default_ordering, query.standard_ordering, query.distinct, query.low_mark, query.high_mark,
    ), params


def _shape(info):
    """De que modelos e colunas a linha e feita (sem as funcoes, que o Django cria de novo a cada consulta)."""
    return info and (info['model'], tuple(info['select_fields']), info.get('field'),
                     tuple([_shape(inner) for inner in info.get('related_klass_infos', ())]))


class Known:
    __slots__ = ('sql', 'select', 'klass_info', 'annotation_col_map', 'col_count', 'has_extra_select', 'converters')


class FastCompiler(SQLCompiler):
    texts = {}           # descricao -> Known, ou None quando os valores nao bateram
    known = None

    def as_sql(self, with_limits=True, with_col_aliases=False):
        if not with_limits or with_col_aliases:
            return super().as_sql(with_limits, with_col_aliases)
        try:
            key, params = describe(self)
            known = self.texts.get(key, self)
        except (_Unknown, EmptyResultSet, TypeError, ValueError):       # TypeError: alguma parte nao serve de chave
            return super().as_sql(with_limits, with_col_aliases)
        if known is self:
            return self._learn(key, params)
        if known is None:
            return super().as_sql(with_limits, with_col_aliases)
        if CHECK:
            sql, real = super().as_sql(with_limits, with_col_aliases)
            if (sql, list(real), _shape(self.klass_info), self.annotation_col_map, self.col_count, self.has_extra_select) != (
                    known.sql, params, _shape(known.klass_info), known.annotation_col_map, known.col_count, known.has_extra_select):
                raise AssertionError('texto guardado diferente do Django:\n%s %s\n%s %s' % (known.sql, params, sql, real))
        self.known = known
        self.select, self.klass_info, self.annotation_col_map = known.select, known.klass_info, known.annotation_col_map
        self.col_count, self.has_extra_select = known.col_count, known.has_extra_select
        return known.sql, tuple(params)

    def _learn(self, key, params):
        sql, real = super().as_sql()
        if len(self.texts) > 2000:       # nunca aconteceu (sao umas noventa): so para nao crescer sem fim
            self.texts.clear()
        if list(real) != params:
            self.texts[key] = None
            return sql, real
        known = self.texts[key] = Known()
        known.sql, known.select, known.klass_info, known.annotation_col_map = sql, self.select, self.klass_info, self.annotation_col_map
        known.col_count, known.has_extra_select, known.converters = self.col_count, self.has_extra_select, None
        return sql, real

    def get_converters(self, expressions):
        known = self.known
        if known is None:
            return super().get_converters(expressions)
        if known.converters is None:
            known.converters = super().get_converters(expressions)
        return known.converters


_uuids = {}


def _uuid(value, expression, connection):
    """O mesmo id vira o mesmo objeto (UUID nao muda depois de criado)."""
    if value is None:
        return None
    made = _uuids.get(value)
    if made is None:
        if len(_uuids) > 50000:
            _uuids.clear()
        made = _uuids[value] = uuid.UUID(value)
    return made


def install(connection):
    """Liga o atalho nesta conexao (a do banco a parte).

    Os textos sao aprendidos de novo a cada partida (uns noventa, poucos milissegundos): guardar de uma para outra
    prendia na memoria a conexao inteira da partida que ensinou cada um, 10 MB por partida."""
    FastCompiler.texts = {}
    _uuids.clear()
    ops = connection.ops
    ordinary = ops.compiler
    ops.compiler = lambda name: FastCompiler if name == 'SQLCompiler' else ordinary(name)
    ops.convert_uuidfield_value = _uuid
