"""Match authorized profile values using Memory's Russian text search."""


def matching_indices(connection, query, texts):
    if query is None:
        return set()
    from services.memory.lexical_query import has_websearch_constraints, lexical_query
    query=lexical_query(query)
    terms=query.casefold().split()
    if not terms or not texts:
        return set()
    # Keep exact substring behavior for identifiers and legacy clients while
    # adding PostgreSQL stemming and websearch operators used for episodes.
    # A literal fallback must not override websearch exclusion or phrase
    # semantics: e.g. the text "альт -скрипка" contains both literal terms
    # but must not satisfy the query "альт -скрипка".
    has_operators = has_websearch_constraints(query)
    found = (set() if has_operators else
             {i for i,text in enumerate(texts) if all(term in text.casefold() for term in terms)})
    with connection.transaction():
        rows=connection.execute('''SELECT ord-1 FROM unnest(%s::text[]) WITH ORDINALITY AS p(value,ord)
          WHERE to_tsvector('russian'::regconfig,p.value) @@ websearch_to_tsquery('russian'::regconfig,%s)''',
          (texts,query)).fetchall()
    found.update(row[0] for row in rows)
    return found
