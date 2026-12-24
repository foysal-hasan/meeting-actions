"""Meeting actions: transcripts, and the actions and decisions found in them, visible only to their organization."""

from alembic import op

revision = "meeting_actions_01"
down_revision = "0001"

TABLES = ("meeting_actions_meetings", "meeting_actions_items")


def upgrade() -> None:
    op.execute("""
    CREATE TABLE meeting_actions_meetings (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        title text NOT NULL,
        meeting_date date NOT NULL,
        transcript text NOT NULL,
        attendees text[] NOT NULL,
        participants text[] NOT NULL DEFAULT '{}',
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        error text,
        ai_status text NOT NULL DEFAULT 'none' CHECK (ai_status IN ('none', 'working', 'ready', 'failed')),
        ai_run int NOT NULL DEFAULT 0,
        ai_error text,
        rejected text[] NOT NULL DEFAULT '{}',
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON meeting_actions_meetings (org_id, id DESC);
    CREATE TABLE meeting_actions_items (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        meeting_id uuid NOT NULL REFERENCES meeting_actions_meetings ON DELETE CASCADE,
        kind text NOT NULL CHECK (kind IN ('action', 'decision')),
        text text NOT NULL,
        quote text NOT NULL,
        line int NOT NULL,
        owner text,
        due date,
        due_phrase text NOT NULL,
        status text NOT NULL CHECK (status IN ('open', 'confirmed', 'declined', 'done', 'dismissed')),
        notes text[] NOT NULL,
        source text NOT NULL CHECK (source IN ('rules', 'ai', 'ai+rules')),
        revision int NOT NULL DEFAULT 0,
        edited_by text
    );
    CREATE INDEX ON meeting_actions_items (org_id);
    CREATE INDEX ON meeting_actions_items (meeting_id, line, id);
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
