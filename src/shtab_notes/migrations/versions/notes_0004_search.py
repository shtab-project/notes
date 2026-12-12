"""Index Markdown without changing note contents."""

from alembic import op

revision = "notes_0004_search"
down_revision = "notes_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().dialect.name != "postgresql":
        return
    op.execute(r"""
        CREATE FUNCTION notes_clean(text) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
          SELECT regexp_replace($1, '!\[Фото\]\(photo:[a-f0-9-]{36}\)', ' ', 'g')
        $$
    """)
    op.execute(r"""
        CREATE FUNCTION notes_tags(text) RETURNS text[]
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
          SELECT ARRAY(SELECT DISTINCT lower(m[2]) FROM regexp_matches(
            regexp_replace($1, '```.*?(```|$)|`[^`\n]*`', ' ', 'gs'),
            '(^|[[:space:](])#([[:alnum:]_-]+(/[[:alnum:]_-]+)*)', 'g') m)
        $$
    """)
    op.execute("""
        CREATE FUNCTION notes_words(text) RETURNS tsvector
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
          SELECT to_tsvector('russian', $1) || to_tsvector('english', $1)
        $$
    """)
    op.execute("""
        CREATE FUNCTION notes_vector(text,text,text) RETURNS tsvector
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
          SELECT setweight(public.notes_words($1),'A')
              || setweight(public.notes_words(array_to_string(public.notes_tags($3),' ')),'B')
              || setweight(public.notes_words($2),'C')
              || setweight(public.notes_words(public.notes_clean($3)),'D')
        $$
    """)
    op.execute("""
        CREATE FUNCTION notes_text(text,text,text) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
          SELECT $1 || chr(10) || $2 || chr(10) || public.notes_clean($3)
        $$
    """)
    op.execute("""
        ALTER TABLE notes_entries
        ADD COLUMN search_vector tsvector GENERATED ALWAYS AS (notes_vector(title,folder,body)) STORED,
        ADD COLUMN search_tags text[] GENERATED ALWAYS AS (notes_tags(body)) STORED
    """)
    op.execute(
        "CREATE INDEX ix_notes_search_vector ON notes_entries USING gin (search_vector)"
    )
    op.execute(
        "CREATE INDEX ix_notes_search_tags ON notes_entries USING gin (search_tags)"
    )
    op.execute("""
        DO $$ BEGIN
          CREATE EXTENSION IF NOT EXISTS pg_trgm;
          CREATE INDEX ix_notes_search_parts ON notes_entries USING gin
              (notes_text(title,folder,body) gin_trgm_ops);
        EXCEPTION WHEN insufficient_privilege OR undefined_file OR feature_not_supported OR undefined_object THEN
          RAISE NOTICE 'Substring search will use ILIKE without pg_trgm';
        END $$
    """)


def downgrade() -> None:
    if op.get_context().dialect.name != "postgresql":
        return
    for name in ("parts", "tags", "vector"):
        op.execute(f"DROP INDEX IF EXISTS ix_notes_search_{name}")
    op.execute(
        "ALTER TABLE notes_entries DROP COLUMN search_vector, DROP COLUMN search_tags"
    )
    for signature in (
        "vector(text,text,text)",
        "text(text,text,text)",
        "words(text)",
        "tags(text)",
        "clean(text)",
    ):
        op.execute(f"DROP FUNCTION notes_{signature}")
