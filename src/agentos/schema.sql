CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS users (
    seq BIGSERIAL UNIQUE NOT NULL,
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    username TEXT UNIQUE NOT NULL,
    password TEXT NOT NULL,
    locale TEXT NOT NULL DEFAULT 'en'
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    "user" TEXT NOT NULL REFERENCES users(id),
    expires DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS routers (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    owner TEXT NOT NULL REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS agents (
    seq BIGSERIAL UNIQUE NOT NULL,
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    owner TEXT NOT NULL REFERENCES users(id),
    display_name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_catalog_revisions (
    ws TEXT PRIMARY KEY REFERENCES workspaces(id),
    revision BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS versions (
    agent TEXT NOT NULL REFERENCES agents(id),
    version INTEGER NOT NULL,
    name TEXT NOT NULL,
    instructions TEXT NOT NULL,
    system_tools JSONB,
    tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    model TEXT NOT NULL,
    PRIMARY KEY (agent, version)
);
ALTER TABLE versions ADD COLUMN IF NOT EXISTS system_tools JSONB;
ALTER TABLE versions ADD COLUMN IF NOT EXISTS approval_policy TEXT NOT NULL DEFAULT 'none'
    CHECK (approval_policy IN ('none', 'external_writes', 'sandbox_and_writes'));

CREATE TABLE IF NOT EXISTS version_delegates (
    agent TEXT NOT NULL,
    version INTEGER NOT NULL,
    delegate TEXT NOT NULL REFERENCES agents(id),
    PRIMARY KEY (agent, version, delegate),
    FOREIGN KEY (agent, version) REFERENCES versions(agent, version),
    CHECK (agent != delegate)
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    thread_id TEXT UNIQUE NOT NULL,
    router_id TEXT NOT NULL REFERENCES routers(id),
    ws TEXT NOT NULL REFERENCES workspaces(id),
    owner TEXT NOT NULL REFERENCES users(id),
    agent_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    model TEXT NOT NULL,
    title TEXT NOT NULL,
    title_revision INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    question_id TEXT,
    created DOUBLE PRECISION NOT NULL,
    rubric TEXT,
    attachments_mount_prefix TEXT,
    generated_mount_prefix TEXT,
    shared_mount_prefix TEXT,
    human_turn_epoch BIGINT NOT NULL DEFAULT 0,
    FOREIGN KEY (agent_id, version) REFERENCES versions(agent, version)
);
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS title_revision INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS attachments_mount_prefix TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS generated_mount_prefix TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS shared_mount_prefix TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS human_turn_epoch BIGINT NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS task_agents (
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    version INTEGER NOT NULL,
    handle TEXT NOT NULL,
    role_in_task TEXT NOT NULL DEFAULT 'peer'
        CHECK (role_in_task IN ('peer', 'lead', 'teammate')),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    added_by TEXT REFERENCES users(id),
    created DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (task, agent_id),
    UNIQUE (task, handle),
    FOREIGN KEY (agent_id, version) REFERENCES versions(agent, version)
);
CREATE INDEX IF NOT EXISTS idx_task_agents_task_active ON task_agents (task, active, created);

CREATE TABLE IF NOT EXISTS task_members (
    member TEXT NOT NULL REFERENCES users(id),
    task TEXT NOT NULL REFERENCES tasks(id),
    PRIMARY KEY (member, task)
);

CREATE TABLE IF NOT EXISTS runs (
    seq BIGSERIAL PRIMARY KEY,
    id TEXT UNIQUE NOT NULL,
    task TEXT NOT NULL REFERENCES tasks(id),
    ws TEXT NOT NULL REFERENCES workspaces(id),
    author TEXT NOT NULL REFERENCES users(id),
    request_id TEXT NOT NULL,
    input TEXT NOT NULL,
    state TEXT NOT NULL,
    lease TEXT,
    lease_until DOUBLE PRECISION,
    reasoning_effort TEXT,
    mode TEXT NOT NULL DEFAULT 'normal',
    attempts INTEGER NOT NULL DEFAULT 0,
    first_started_at DOUBLE PRECISION,
    question_id TEXT,
    answered_interrupt_id TEXT,
    rubric TEXT,
    has_rubric BOOLEAN NOT NULL DEFAULT FALSE,
    error_code TEXT,
    failed_checkpoint_ref JSONB,
    resumed_from_run TEXT REFERENCES runs(id),
    requests_logged BOOLEAN NOT NULL DEFAULT TRUE,
    trace_id TEXT,
    committed_lease TEXT,
    queued_at DOUBLE PRECISION,
    UNIQUE (author, request_id)
);

ALTER TABLE runs ADD COLUMN IF NOT EXISTS trace_id TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS committed_lease TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS queued_at DOUBLE PRECISION;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS watchdog_summary JSONB;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS attachment_ids JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS included_in_run TEXT REFERENCES runs(id);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS active_checkpoint_ref JSONB;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS sleep_seconds_reserved INTEGER NOT NULL DEFAULT 0
    CHECK (sleep_seconds_reserved >= 0 AND sleep_seconds_reserved <= 15);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS image_calls_reserved INTEGER NOT NULL DEFAULT 0
    CHECK (image_calls_reserved >= 0);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS resume_payload JSONB;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS agent_id TEXT REFERENCES agents(id);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS version INTEGER;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS initiating_user TEXT REFERENCES users(id);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS trigger_kind TEXT NOT NULL DEFAULT 'direct';
ALTER TABLE runs ADD COLUMN IF NOT EXISTS triggered_by_agent TEXT REFERENCES agents(id);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS parent_run TEXT REFERENCES runs(id);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS hop_index INTEGER NOT NULL DEFAULT 0
    CHECK (hop_index >= 0);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS human_turn_epoch BIGINT NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS batch_id TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS stage_index INTEGER NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS work_item_id TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS snapshot_msg_seq BIGINT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS target_agents JSONB;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS execution_mode TEXT NOT NULL DEFAULT 'act'
    CHECK (execution_mode IN ('act', 'plan'));

CREATE INDEX IF NOT EXISTS runs_ready ON runs (state, seq);
CREATE INDEX IF NOT EXISTS runs_task ON runs (task, seq);
CREATE INDEX IF NOT EXISTS idx_runs_ws_watchdog ON runs (ws, seq DESC) WHERE watchdog_summary IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_runs_included_in_run ON runs (included_in_run) WHERE included_in_run IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_runs_task_agent_state ON runs (task, agent_id, state, seq);
CREATE INDEX IF NOT EXISTS idx_runs_batch_stage ON runs (batch_id, stage_index, seq) WHERE batch_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS run_model_requests (
    run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0 CHECK (count >= 0),
    PRIMARY KEY (run, model)
);

CREATE TABLE IF NOT EXISTS messages (
    seq BIGSERIAL PRIMARY KEY,
    task TEXT NOT NULL REFERENCES tasks(id),
    run TEXT NOT NULL REFERENCES runs(id),
    role TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'message' CHECK (kind IN ('message', 'progress')),
    text TEXT NOT NULL,
    created DOUBLE PRECISION,
    time_source TEXT NOT NULL DEFAULT 'sent',
    unverified BOOLEAN NOT NULL DEFAULT FALSE,
    failure_error TEXT,
    rubric_result JSONB,
    consumed_by_run TEXT REFERENCES runs(id)
);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'message'
    CHECK (kind IN ('message', 'progress'));
ALTER TABLE messages ADD COLUMN IF NOT EXISTS consumed_by_run TEXT REFERENCES runs(id);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS speaker_agent TEXT REFERENCES agents(id);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS speaker_user TEXT REFERENCES users(id);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS visibility_scope TEXT NOT NULL DEFAULT 'public'
    CHECK (visibility_scope IN ('public', 'direct', 'team_internal'));
ALTER TABLE messages ADD COLUMN IF NOT EXISTS recipient_agent TEXT REFERENCES agents(id);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS handoff_targets JSONB;

CREATE INDEX IF NOT EXISTS idx_messages_task_seq ON messages (task, seq);
CREATE INDEX IF NOT EXISTS idx_messages_run ON messages (run);

CREATE OR REPLACE FUNCTION stamp_message_created() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.created IS NULL THEN
        NEW.created := ROUND(EXTRACT(EPOCH FROM clock_timestamp())::numeric, 3)::double precision;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS stamp_message ON messages;
CREATE TRIGGER stamp_message BEFORE INSERT ON messages
    FOR EACH ROW EXECUTE FUNCTION stamp_message_created();

CREATE TABLE IF NOT EXISTS thread_checkpoints (
    task TEXT NOT NULL REFERENCES tasks(id),
    agent_id TEXT NOT NULL REFERENCES agents(id),
    checkpoint_ref JSONB NOT NULL,
    interrupt_id TEXT,
    input_seq BIGINT NOT NULL REFERENCES messages(seq),
    question_id TEXT,
    question_options JSONB,
    pending_questions JSONB,
    PRIMARY KEY (task, agent_id)
);

DO $$
DECLARE
    pk_name TEXT;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'thread_checkpoints'
          AND column_name = 'agent_id'
    ) THEN
        ALTER TABLE thread_checkpoints ADD COLUMN agent_id TEXT REFERENCES agents(id);
        UPDATE thread_checkpoints tc
           SET agent_id = t.agent_id
          FROM tasks t
         WHERE t.id = tc.task AND tc.agent_id IS NULL;
        ALTER TABLE thread_checkpoints ALTER COLUMN agent_id SET NOT NULL;
        SELECT c.conname INTO pk_name
          FROM pg_constraint c
          JOIN pg_class r ON r.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = r.relnamespace
         WHERE n.nspname = current_schema()
           AND r.relname = 'thread_checkpoints'
           AND c.contype = 'p'
         LIMIT 1;
        IF pk_name IS NOT NULL THEN
            EXECUTE format('ALTER TABLE thread_checkpoints DROP CONSTRAINT %I', pk_name);
        END IF;
        ALTER TABLE thread_checkpoints ADD PRIMARY KEY (task, agent_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS model_connections (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    current_revision BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_connection_revisions (
    revision BIGSERIAL PRIMARY KEY,
    connection TEXT NOT NULL REFERENCES model_connections(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'chat'
        CONSTRAINT model_connection_revisions_kind_check
        CHECK (kind IN ('chat', 'image', 'decision')),
    protocol TEXT NOT NULL DEFAULT 'openai'
        CONSTRAINT model_connection_revisions_protocol_check
        CHECK (protocol IN ('openai', 'anthropic', 'gemini')),
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    secret BYTEA,
    context_window INTEGER NOT NULL DEFAULT 128000,
    input_media JSONB NOT NULL DEFAULT '[]'::jsonb
);
ALTER TABLE model_connection_revisions ADD COLUMN IF NOT EXISTS input_media JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE model_connection_revisions ADD COLUMN IF NOT EXISTS protocol TEXT NOT NULL DEFAULT 'openai';
ALTER TABLE model_connection_revisions ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'chat';

DO $$
DECLARE
    mcr_oid OID := to_regclass(format('%I.model_connection_revisions', current_schema()));
    legacy_kind_con RECORD;
BEGIN
    IF mcr_oid IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1
              FROM pg_constraint c
             WHERE c.conrelid = mcr_oid
               AND c.conname = 'model_connection_revisions_protocol_check'
        ) THEN
            ALTER TABLE model_connection_revisions
                ADD CONSTRAINT model_connection_revisions_protocol_check
                CHECK (protocol IN ('openai', 'anthropic', 'gemini'));
        END IF;
        FOR legacy_kind_con IN
            SELECT c.conname
              FROM pg_constraint c
              JOIN pg_attribute a
                ON a.attrelid = c.conrelid
               AND a.attname = 'kind'
               AND NOT a.attisdropped
             WHERE c.conrelid = mcr_oid
               AND c.contype = 'c'
               AND a.attnum = ANY(c.conkey)
               AND (
                   c.conname != 'model_connection_revisions_kind_check'
                   OR pg_get_constraintdef(c.oid) NOT LIKE '%decision%'
                   OR pg_get_constraintdef(c.oid) NOT LIKE '%embedding%'
               )
        LOOP
            EXECUTE format(
                'ALTER TABLE model_connection_revisions DROP CONSTRAINT %I',
                legacy_kind_con.conname
            );
        END LOOP;
        IF NOT EXISTS (
            SELECT 1
              FROM pg_constraint c
             WHERE c.conrelid = mcr_oid
               AND c.conname = 'model_connection_revisions_kind_check'
        ) THEN
            ALTER TABLE model_connection_revisions
                ADD CONSTRAINT model_connection_revisions_kind_check
                CHECK (kind IN ('chat', 'image', 'decision', 'embedding'));
        END IF;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS workspace_model_defaults (
    ws TEXT PRIMARY KEY REFERENCES workspaces(id),
    connection TEXT NOT NULL REFERENCES model_connections(id)
);

CREATE TABLE IF NOT EXISTS workspace_decision_defaults (
    ws TEXT PRIMARY KEY REFERENCES workspaces(id),
    connection TEXT NOT NULL REFERENCES model_connections(id)
);

CREATE TABLE IF NOT EXISTS workspace_embedding_defaults (
    ws TEXT PRIMARY KEY REFERENCES workspaces(id),
    connection TEXT NOT NULL REFERENCES model_connections(id)
);

CREATE TABLE IF NOT EXISTS version_model_connections (
    agent TEXT NOT NULL,
    version INTEGER NOT NULL,
    connection TEXT NOT NULL REFERENCES model_connections(id),
    PRIMARY KEY (agent, version),
    FOREIGN KEY (agent, version) REFERENCES versions(agent, version)
);

CREATE TABLE IF NOT EXISTS run_model_bindings (
    run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,
    revision BIGINT REFERENCES model_connection_revisions(revision),
    model TEXT NOT NULL,
    PRIMARY KEY (run, stage)
);

CREATE TABLE IF NOT EXISTS model_revision_prices (
    revision BIGINT PRIMARY KEY REFERENCES model_connection_revisions(revision),
    input_rate DOUBLE PRECISION,
    cached_rate DOUBLE PRECISION,
    output_rate DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS version_reasoning_policy (
    agent TEXT NOT NULL,
    version INTEGER NOT NULL,
    api_compatibility TEXT NOT NULL DEFAULT 'openai',
    reasoning_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    fallback_connection TEXT REFERENCES model_connections(id),
    image_connection TEXT REFERENCES model_connections(id),
    max_image_calls INTEGER NOT NULL DEFAULT 8
        CONSTRAINT version_reasoning_policy_max_image_calls_check
        CHECK (max_image_calls >= 1 AND max_image_calls <= 32),
    max_input_tokens INTEGER NOT NULL DEFAULT 2000000,
    max_model_calls INTEGER NOT NULL DEFAULT 80,
    max_run_seconds INTEGER NOT NULL DEFAULT 1800,
    watchdog_mode TEXT NOT NULL DEFAULT 'inherit'
        CHECK (watchdog_mode IN ('inherit', 'observe', 'nudge', 'enforce')),
    PRIMARY KEY (agent, version),
    FOREIGN KEY (agent, version) REFERENCES versions(agent, version)
);
ALTER TABLE version_reasoning_policy ADD COLUMN IF NOT EXISTS watchdog_mode TEXT NOT NULL DEFAULT 'inherit'
    CHECK (watchdog_mode IN ('inherit', 'observe', 'nudge', 'enforce'));
ALTER TABLE version_reasoning_policy ADD COLUMN IF NOT EXISTS image_connection TEXT REFERENCES model_connections(id);
ALTER TABLE version_reasoning_policy ADD COLUMN IF NOT EXISTS max_image_calls INTEGER NOT NULL DEFAULT 8;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
          FROM pg_constraint c
          JOIN pg_class r ON r.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = r.relnamespace
         WHERE n.nspname = current_schema()
           AND r.relname = 'version_reasoning_policy'
           AND c.conname = 'version_reasoning_policy_max_image_calls_check'
    ) THEN
        ALTER TABLE version_reasoning_policy
            ADD CONSTRAINT version_reasoning_policy_max_image_calls_check
            CHECK (max_image_calls >= 1 AND max_image_calls <= 32);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS model_cooldowns (
    scope TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    until DOUBLE PRECISION NOT NULL,
    ws TEXT,
    revision BIGINT,
    connection_id TEXT,
    connection_name TEXT,
    model TEXT
);

ALTER TABLE model_cooldowns ADD COLUMN IF NOT EXISTS ws TEXT;
ALTER TABLE model_cooldowns ADD COLUMN IF NOT EXISTS revision BIGINT;
ALTER TABLE model_cooldowns ADD COLUMN IF NOT EXISTS connection_id TEXT;
ALTER TABLE model_cooldowns ADD COLUMN IF NOT EXISTS connection_name TEXT;
ALTER TABLE model_cooldowns ADD COLUMN IF NOT EXISTS model TEXT;

CREATE TABLE IF NOT EXISTS tool_calls (
    seq BIGSERIAL PRIMARY KEY,
    run TEXT NOT NULL REFERENCES runs(id),
    name TEXT NOT NULL,
    args JSONB NOT NULL,
    result JSONB NOT NULL,
    status TEXT NOT NULL,
    model_turn TEXT,
    call_id TEXT,
    framework BOOLEAN NOT NULL DEFAULT FALSE,
    server_name TEXT,
    remote_name TEXT
);

CREATE INDEX IF NOT EXISTS idx_tool_calls_run_seq ON tool_calls (run, seq);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tool_calls_turn_call
    ON tool_calls (run, model_turn, call_id)
    WHERE model_turn IS NOT NULL AND call_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS model_calls (
    seq BIGSERIAL UNIQUE NOT NULL,
    id TEXT NOT NULL,
    run TEXT NOT NULL REFERENCES runs(id),
    model TEXT NOT NULL,
    input INTEGER,
    output INTEGER,
    cached_input INTEGER,
    price_revision BIGINT REFERENCES model_connection_revisions(revision),
    PRIMARY KEY (run, id)
);

CREATE INDEX IF NOT EXISTS idx_model_calls_run_seq ON model_calls (run, seq);

CREATE TABLE IF NOT EXISTS pending_routes (
    run TEXT PRIMARY KEY REFERENCES runs(id),
    task TEXT NOT NULL REFERENCES tasks(id),
    candidates JSONB NOT NULL,
    route_scope TEXT NOT NULL DEFAULT 'task_assign'
        CHECK (route_scope IN ('task_assign', 'thread_turn')),
    message_seq BIGINT REFERENCES messages(seq)
);
ALTER TABLE pending_routes ADD COLUMN IF NOT EXISTS route_scope TEXT NOT NULL DEFAULT 'task_assign'
    CHECK (route_scope IN ('task_assign', 'thread_turn'));
ALTER TABLE pending_routes ADD COLUMN IF NOT EXISTS message_seq BIGINT REFERENCES messages(seq);

DO $$
DECLARE
    con_name TEXT;
BEGIN
    FOR con_name IN
        SELECT c.conname
          FROM pg_constraint c
          JOIN pg_class r ON r.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = r.relnamespace
          JOIN pg_attribute a ON a.attrelid = r.oid AND a.attnum = ANY(c.conkey)
         WHERE n.nspname = current_schema()
           AND r.relname = 'pending_routes'
           AND c.contype = 'u'
           AND array_length(c.conkey, 1) = 1
           AND a.attname = 'task'
    LOOP
        EXECUTE format('ALTER TABLE pending_routes DROP CONSTRAINT %I', con_name);
    END LOOP;
END $$;

CREATE INDEX IF NOT EXISTS idx_pending_routes_task ON pending_routes (task);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_routes_task_assign
    ON pending_routes (task)
    WHERE route_scope = 'task_assign';

CREATE SEQUENCE IF NOT EXISTS run_events_seq_seq;

CREATE TABLE IF NOT EXISTS run_events (
    seq BIGINT NOT NULL DEFAULT nextval('run_events_seq_seq'),
    run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    created DOUBLE PRECISION NOT NULL,
    kind TEXT NOT NULL,
    data JSONB NOT NULL,
    PRIMARY KEY (created, seq)
) PARTITION BY RANGE (created);

DO $$
BEGIN
    IF pg_get_serial_sequence('run_events', 'seq') IS NULL THEN
        ALTER SEQUENCE run_events_seq_seq OWNED BY run_events.seq;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS events_by_run ON run_events (run, seq);
CREATE INDEX IF NOT EXISTS idx_run_events_run_kind_seq ON run_events (run, kind, seq);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = current_schema()
          AND p.proname = 'mark_run_unlogged_on_queued_delete'
    ) THEN
        CREATE FUNCTION mark_run_unlogged_on_queued_delete() RETURNS TRIGGER AS $fn$
        BEGIN
            IF OLD.kind = 'queued' THEN
                UPDATE runs SET requests_logged = FALSE WHERE id = OLD.run;
            END IF;
            RETURN OLD;
        END;
        $fn$ LANGUAGE plpgsql;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema()
          AND c.relname = 'run_events'
          AND t.tgname = 'on_queued_event_deleted'
    ) THEN
        CREATE TRIGGER on_queued_event_deleted AFTER DELETE ON run_events
            FOR EACH ROW EXECUTE FUNCTION mark_run_unlogged_on_queued_delete();
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS delegation_batches (
    dispatch_run TEXT PRIMARY KEY REFERENCES runs(id),
    parent_task TEXT NOT NULL REFERENCES tasks(id),
    synthesis_run TEXT UNIQUE REFERENCES runs(id)
);

CREATE INDEX IF NOT EXISTS delegation_by_parent ON delegation_batches (parent_task);

CREATE TABLE IF NOT EXISTS delegation_questions (
    question_id TEXT PRIMARY KEY,
    batch TEXT NOT NULL REFERENCES delegation_batches(dispatch_run),
    interrupt_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    options JSONB NOT NULL DEFAULT '[]'::jsonb,
    reply_run TEXT UNIQUE REFERENCES runs(id),
    UNIQUE (batch, position)
);

CREATE TABLE IF NOT EXISTS delegated_tasks (
    child_task TEXT PRIMARY KEY REFERENCES tasks(id),
    batch TEXT NOT NULL REFERENCES delegation_batches(dispatch_run),
    position INTEGER NOT NULL,
    outcome_run TEXT REFERENCES runs(id),
    UNIQUE (batch, position)
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema()
          AND c.relname = 'delegation_links'
    ) THEN
        EXECUTE $v$
            CREATE VIEW delegation_links AS
                SELECT d.child_task, b.parent_task, d.batch, d.position
                  FROM delegated_tasks d
                  JOIN delegation_batches b ON b.dispatch_run = d.batch
        $v$;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema()
          AND c.relname = 'effective_task_members'
    ) THEN
        EXECUTE $v$
            CREATE VIEW effective_task_members AS
                SELECT member, task FROM task_members
                UNION ALL
                SELECT m.member, l.child_task
                  FROM delegation_links l
                  JOIN task_members m ON m.task = l.parent_task
        $v$;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS plugin_wheels (
    seq BIGSERIAL UNIQUE NOT NULL,
    digest TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    version TEXT NOT NULL,
    filename TEXT NOT NULL,
    content BYTEA NOT NULL,
    manifest JSONB,
    published BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS plugin_workers (
    worker_id TEXT PRIMARY KEY,
    instance TEXT NOT NULL,
    phase TEXT NOT NULL,
    last_seen DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS plugin_instances (
    worker_id TEXT NOT NULL REFERENCES plugin_workers(worker_id),
    instance TEXT NOT NULL,
    PRIMARY KEY (worker_id, instance)
);

CREATE TABLE IF NOT EXISTS plugin_installs (
    seq BIGSERIAL UNIQUE NOT NULL,
    digest TEXT NOT NULL REFERENCES plugin_wheels(digest),
    worker_id TEXT NOT NULL,
    instance TEXT NOT NULL,
    target BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    attempt INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (digest, worker_id, instance),
    FOREIGN KEY (worker_id, instance) REFERENCES plugin_instances(worker_id, instance)
);

CREATE TABLE IF NOT EXISTS plugin_tools (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL REFERENCES plugin_wheels(digest),
    definition JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS event_channels (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    provider TEXT NOT NULL,
    name TEXT NOT NULL,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    trigger_handle TEXT NOT NULL,
    events JSONB NOT NULL,
    repositories JSONB NOT NULL,
    secret BYTEA NOT NULL,
    secret_revision TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL CHECK (interval_seconds > 0),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    error TEXT,
    next_due DOUBLE PRECISION NOT NULL,
    last_sync DOUBLE PRECISION,
    lease TEXT,
    lease_until DOUBLE PRECISION,
    created DOUBLE PRECISION NOT NULL,
    UNIQUE (ws, name)
);

CREATE INDEX IF NOT EXISTS event_channels_due ON event_channels (enabled, error, next_due);

CREATE TABLE IF NOT EXISTS channel_cursors (
    channel TEXT NOT NULL REFERENCES event_channels(id) ON DELETE CASCADE,
    repo TEXT NOT NULL,
    feed TEXT NOT NULL,
    baseline_ts DOUBLE PRECISION NOT NULL,
    cursor_ts DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (channel, repo, feed)
);

CREATE INDEX IF NOT EXISTS idx_channel_cursors_channel ON channel_cursors (channel);

CREATE TABLE IF NOT EXISTS channel_threads (
    ws TEXT NOT NULL REFERENCES workspaces(id),
    provider TEXT NOT NULL,
    repo TEXT NOT NULL,
    item_number INTEGER NOT NULL,
    item_kind TEXT NOT NULL,
    task TEXT UNIQUE NOT NULL REFERENCES tasks(id),
    created DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (ws, provider, repo, item_number)
);
ALTER TABLE channel_threads ADD COLUMN IF NOT EXISTS github_state TEXT
    CHECK (github_state IN ('open', 'closed', 'merged'));
ALTER TABLE channel_threads ADD COLUMN IF NOT EXISTS github_updated_at DOUBLE PRECISION;
ALTER TABLE channel_threads ADD COLUMN IF NOT EXISTS github_refresh_after DOUBLE PRECISION DEFAULT 0;

CREATE TABLE IF NOT EXISTS channel_events (
    seq BIGSERIAL UNIQUE NOT NULL,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    provider TEXT NOT NULL,
    repo TEXT NOT NULL,
    event_key TEXT NOT NULL,
    deferred_task TEXT REFERENCES tasks(id),
    deferred_author TEXT REFERENCES users(id),
    deferred_prompt TEXT,
    created DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (ws, provider, repo, event_key)
);

CREATE INDEX IF NOT EXISTS channel_events_deferred
    ON channel_events (deferred_task, created, seq)
    WHERE deferred_prompt IS NOT NULL;

CREATE TABLE IF NOT EXISTS mcp_servers (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    auth TEXT NOT NULL,
    github BOOLEAN NOT NULL DEFAULT FALSE,
    client_id TEXT,
    client_secret BYTEA,
    callback TEXT,
    shared_secret BYTEA,
    shared_revision TEXT,
    supports_resources BOOLEAN NOT NULL DEFAULT FALSE,
    resource_identity_gen INTEGER NOT NULL DEFAULT 1,
    deleted BOOLEAN NOT NULL DEFAULT FALSE
);
ALTER TABLE mcp_servers ADD COLUMN IF NOT EXISTS supports_resources BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE mcp_servers ADD COLUMN IF NOT EXISTS resource_identity_gen INTEGER NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS mcp_server_resources (
    id TEXT PRIMARY KEY,
    server TEXT NOT NULL REFERENCES mcp_servers(id),
    identity_gen INTEGER NOT NULL CHECK (identity_gen >= 1),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created DOUBLE PRECISION NOT NULL,
    UNIQUE (server, identity_gen)
);
CREATE INDEX IF NOT EXISTS idx_mcp_server_resources_server ON mcp_server_resources (server, active);

CREATE UNIQUE INDEX IF NOT EXISTS mcp_servers_active_name
    ON mcp_servers (ws, name)
    WHERE NOT deleted;

CREATE TABLE IF NOT EXISTS mcp_server_guidance (
    server TEXT PRIMARY KEY REFERENCES mcp_servers(id),
    instructions TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_oauth_settings (
    server TEXT PRIMARY KEY REFERENCES mcp_servers(id),
    issuer TEXT NOT NULL,
    scope TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_tools (
    id TEXT PRIMARY KEY,
    server TEXT NOT NULL REFERENCES mcp_servers(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    schema JSONB NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    read_only BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (server, name)
);

CREATE TABLE IF NOT EXISTS mcp_credentials (
    server TEXT NOT NULL REFERENCES mcp_servers(id),
    member TEXT NOT NULL REFERENCES users(id),
    secret BYTEA NOT NULL,
    revision TEXT NOT NULL,
    PRIMARY KEY (server, member)
);

CREATE TABLE IF NOT EXISTS mcp_accounts (
    server TEXT NOT NULL,
    member TEXT NOT NULL,
    login TEXT NOT NULL,
    PRIMARY KEY (server, member),
    FOREIGN KEY (server, member) REFERENCES mcp_credentials(server, member) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mcp_consents (
    state TEXT PRIMARY KEY,
    server TEXT NOT NULL REFERENCES mcp_servers(id),
    member TEXT NOT NULL REFERENCES users(id),
    verifier BYTEA NOT NULL,
    token_url TEXT NOT NULL,
    resource TEXT NOT NULL,
    thread TEXT NOT NULL,
    question TEXT,
    expires DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_view_choices (
    member TEXT NOT NULL REFERENCES users(id),
    thread TEXT NOT NULL,
    server TEXT NOT NULL REFERENCES mcp_servers(id),
    PRIMARY KEY (member, thread, server)
);

CREATE TABLE IF NOT EXISTS mcp_waits (
    seq BIGSERIAL UNIQUE NOT NULL,
    question TEXT PRIMARY KEY,
    task TEXT NOT NULL REFERENCES tasks(id),
    server TEXT NOT NULL REFERENCES mcp_servers(id),
    member TEXT NOT NULL REFERENCES users(id),
    invalidated BOOLEAN NOT NULL DEFAULT FALSE,
    agent_id TEXT REFERENCES agents(id),
    run TEXT REFERENCES runs(id)
);
ALTER TABLE mcp_waits ADD COLUMN IF NOT EXISTS agent_id TEXT REFERENCES agents(id);
ALTER TABLE mcp_waits ADD COLUMN IF NOT EXISTS run TEXT REFERENCES runs(id);

DO $$
BEGIN
    UPDATE mcp_waits w
       SET agent_id = t.agent_id
      FROM tasks t
     WHERE t.id = w.task AND w.agent_id IS NULL;
    UPDATE mcp_waits w
       SET run = (
           SELECT r.id
             FROM runs r
            WHERE r.task = w.task
              AND (r.question_id = w.question OR r.state = 'waiting')
            ORDER BY (r.question_id = w.question) DESC, r.seq DESC
            LIMIT 1
       )
     WHERE w.run IS NULL;
END $$;

CREATE INDEX IF NOT EXISTS idx_mcp_waits_task ON mcp_waits (task);

CREATE TABLE IF NOT EXISTS mcp_catalog_revision (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_releases (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    description TEXT NOT NULL,
    digest TEXT NOT NULL,
    files JSONB NOT NULL,
    UNIQUE (ws, name, version),
    UNIQUE (ws, digest)
);

CREATE TABLE IF NOT EXISTS version_skills (
    agent TEXT NOT NULL,
    version INTEGER NOT NULL,
    release TEXT NOT NULL REFERENCES skill_releases(id),
    PRIMARY KEY (agent, version, release),
    FOREIGN KEY (agent, version) REFERENCES versions(agent, version)
);

CREATE TABLE IF NOT EXISTS task_delegate_versions (
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    parent_agent TEXT NOT NULL REFERENCES agents(id),
    delegate TEXT NOT NULL REFERENCES agents(id),
    version INTEGER NOT NULL,
    subagent_name TEXT,
    PRIMARY KEY (task, parent_agent, delegate),
    FOREIGN KEY (delegate, version) REFERENCES versions(agent, version)
);

DO $$
DECLARE
    pk_name TEXT;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'task_delegate_versions'
          AND column_name = 'parent_agent'
    ) THEN
        ALTER TABLE task_delegate_versions ADD COLUMN parent_agent TEXT REFERENCES agents(id);
        UPDATE task_delegate_versions tdv
           SET parent_agent = t.agent_id
          FROM tasks t
         WHERE t.id = tdv.task AND tdv.parent_agent IS NULL;
        ALTER TABLE task_delegate_versions ALTER COLUMN parent_agent SET NOT NULL;
        SELECT c.conname INTO pk_name
          FROM pg_constraint c
          JOIN pg_class r ON r.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = r.relnamespace
         WHERE n.nspname = current_schema()
           AND r.relname = 'task_delegate_versions'
           AND c.contype = 'p'
         LIMIT 1;
        IF pk_name IS NOT NULL THEN
            EXECUTE format('ALTER TABLE task_delegate_versions DROP CONSTRAINT %I', pk_name);
        END IF;
        ALTER TABLE task_delegate_versions ADD PRIMARY KEY (task, parent_agent, delegate);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS pending_tool_writes (
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    call_key TEXT NOT NULL,
    run TEXT NOT NULL REFERENCES runs(id),
    tool TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    state TEXT NOT NULL,
    result_json JSONB,
    updated_at DOUBLE PRECISION NOT NULL,
    args_hash TEXT,
    PRIMARY KEY (task, call_key)
);

CREATE INDEX IF NOT EXISTS idx_pending_tool_writes_task ON pending_tool_writes (task);

CREATE TABLE IF NOT EXISTS observability_secrets (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    fernet_key BYTEA NOT NULL
);

CREATE TABLE IF NOT EXISTS worker_heartbeats (
    worker_id TEXT NOT NULL,
    instance TEXT NOT NULL,
    hostname TEXT NOT NULL,
    pid INTEGER NOT NULL,
    managed BOOLEAN NOT NULL DEFAULT FALSE,
    state TEXT NOT NULL,
    active_run TEXT,
    started_at DOUBLE PRECISION NOT NULL,
    last_seen DOUBLE PRECISION NOT NULL,
    watchdog_mode TEXT NOT NULL DEFAULT 'enforce'
        CHECK (watchdog_mode IN ('observe', 'nudge', 'enforce')),
    PRIMARY KEY (worker_id, instance)
);
ALTER TABLE worker_heartbeats ADD COLUMN IF NOT EXISTS watchdog_mode TEXT NOT NULL DEFAULT 'enforce'
    CHECK (watchdog_mode IN ('observe', 'nudge', 'enforce'));
ALTER TABLE worker_heartbeats ALTER COLUMN watchdog_mode SET DEFAULT 'enforce';

CREATE INDEX IF NOT EXISTS idx_worker_heartbeats_last_seen ON worker_heartbeats (last_seen);

CREATE TABLE IF NOT EXISTS trace_spans (
    created DOUBLE PRECISION NOT NULL,
    span_id TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    parent_span_id TEXT,
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    attempt INTEGER NOT NULL DEFAULT 1,
    lease TEXT NOT NULL,
    operation TEXT NOT NULL,
    stage TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    started_at DOUBLE PRECISION NOT NULL,
    ended_at DOUBLE PRECISION,
    duration_ms INTEGER,
    has_payload BOOLEAN NOT NULL DEFAULT FALSE,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (created, span_id)
) PARTITION BY RANGE (created);

CREATE INDEX IF NOT EXISTS idx_trace_spans_run_started ON trace_spans (run, started_at);
CREATE INDEX IF NOT EXISTS idx_trace_spans_task_started ON trace_spans (task, started_at);
CREATE INDEX IF NOT EXISTS idx_trace_spans_trace_id ON trace_spans (trace_id);

CREATE TABLE IF NOT EXISTS trace_payloads (
    created DOUBLE PRECISION NOT NULL,
    span_id TEXT NOT NULL,
    run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL DEFAULT 1,
    lease TEXT NOT NULL,
    prior_message_count INTEGER NOT NULL DEFAULT 0,
    input_delta JSONB,
    reasoning_content TEXT,
    content TEXT,
    tool_args JSONB,
    tool_result JSONB,
    error_detail JSONB,
    truncated BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (created, span_id)
) PARTITION BY RANGE (created);

ALTER TABLE trace_payloads ADD COLUMN IF NOT EXISTS error_detail JSONB;

CREATE INDEX IF NOT EXISTS idx_trace_payloads_run ON trace_payloads (run);

CREATE TABLE IF NOT EXISTS thread_files (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id),
    creator TEXT NOT NULL REFERENCES users(id),
    task TEXT REFERENCES tasks(id) ON DELETE CASCADE,
    run TEXT REFERENCES runs(id) ON DELETE CASCADE,
    message_seq BIGINT REFERENCES messages(seq) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('upload', 'generated', 'export')),
    scope TEXT NOT NULL DEFAULT 'main',
    digest TEXT NOT NULL,
    display_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    suffix TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    page_count INTEGER,
    size_bytes INTEGER NOT NULL,
    created DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION,
    content BYTEA NOT NULL,
    CONSTRAINT thread_files_size_bytes_role_check CHECK (
        size_bytes >= 0
        AND (
            (role = 'upload' AND size_bytes <= 5242880)
            OR (role IN ('generated', 'export') AND size_bytes <= 15728640)
        )
    )
);

DO $$
DECLARE
    tf_oid OID := to_regclass(format('%I.thread_files', current_schema()));
    legacy_con RECORD;
BEGIN
    IF tf_oid IS NOT NULL THEN
        FOR legacy_con IN
            SELECT c.conname
              FROM pg_constraint c
              JOIN pg_attribute a
                ON a.attrelid = c.conrelid
               AND a.attname = 'size_bytes'
               AND NOT a.attisdropped
             WHERE c.conrelid = tf_oid
               AND c.contype = 'c'
               AND c.conname != 'thread_files_size_bytes_role_check'
               AND a.attnum = ANY(c.conkey)
        LOOP
            EXECUTE format('ALTER TABLE thread_files DROP CONSTRAINT %I', legacy_con.conname);
        END LOOP;
        IF NOT EXISTS (
            SELECT 1
              FROM pg_constraint c
             WHERE c.conrelid = tf_oid
               AND c.conname = 'thread_files_size_bytes_role_check'
        ) THEN
            ALTER TABLE thread_files
                ADD CONSTRAINT thread_files_size_bytes_role_check CHECK (
                    size_bytes >= 0
                    AND (
                        (role = 'upload' AND size_bytes <= 5242880)
                        OR (role IN ('generated', 'export') AND size_bytes <= 15728640)
                    )
                );
        END IF;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_thread_files_owner_staged
    ON thread_files (ws, creator, created)
    WHERE task IS NULL;
CREATE INDEX IF NOT EXISTS idx_thread_files_unbound_expiry
    ON thread_files (expires_at, id)
    WHERE task IS NULL;
CREATE INDEX IF NOT EXISTS idx_thread_files_task_message
    ON thread_files (task, message_seq, id)
    WHERE task IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_thread_files_task_scope
    ON thread_files (task, scope, role, id)
    WHERE task IS NOT NULL;

CREATE TABLE IF NOT EXISTS tool_effects (
    run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    effect_key TEXT NOT NULL,
    tool TEXT NOT NULL,
    scope TEXT NOT NULL,
    model_turn TEXT,
    call_id TEXT,
    result_json JSONB NOT NULL,
    wake_at DOUBLE PRECISION,
    created DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (run, effect_key)
);

CREATE INDEX IF NOT EXISTS idx_tool_effects_run ON tool_effects (run, created);

CREATE TABLE IF NOT EXISTS task_work_items (
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    stage_index INTEGER NOT NULL,
    ordinal INTEGER NOT NULL,
    assignee_agent TEXT REFERENCES agents(id),
    bound_model_snapshot JSONB,
    depends_on JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL CHECK (
        status IN (
            'planning', 'pending', 'queued', 'running', 'waiting',
            'completed', 'failed', 'cancelled'
        )
    ),
    cancel_reason TEXT,
    trigger_kind TEXT NOT NULL,
    prompt TEXT NOT NULL,
    attachment_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    reasoning_effort TEXT,
    rubric TEXT,
    initiating_user TEXT NOT NULL REFERENCES users(id),
    created_by_agent TEXT REFERENCES agents(id),
    hop_index INTEGER NOT NULL DEFAULT 0 CHECK (hop_index >= 0),
    human_turn_epoch BIGINT NOT NULL DEFAULT 0,
    snapshot_msg_seq BIGINT,
    run_id TEXT REFERENCES runs(id),
    created DOUBLE PRECISION NOT NULL
);
ALTER TABLE task_work_items ADD COLUMN IF NOT EXISTS execution_mode TEXT NOT NULL DEFAULT 'act'
    CHECK (execution_mode IN ('act', 'plan'));

CREATE INDEX IF NOT EXISTS idx_task_work_items_task_batch
    ON task_work_items (task, batch_id, stage_index, ordinal);
CREATE INDEX IF NOT EXISTS idx_task_work_items_run
    ON task_work_items (run_id)
    WHERE run_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS store (
    prefix TEXT NOT NULL,
    key TEXT NOT NULL,
    value JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (prefix, key)
);

CREATE INDEX IF NOT EXISTS idx_store_prefix ON store USING btree (prefix text_pattern_ops);

-- The logical origin spans answers and safe retries. Only automatic segments
-- share the budget. Never inherit either from a peer's parent_run.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS origin_run_id TEXT REFERENCES runs(id);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS budget_owner TEXT REFERENCES runs(id);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS peer_resume BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS cancel_checkpoint JSONB;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS active_seconds DOUBLE PRECISION NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS active_since DOUBLE PRECISION;
WITH RECURSIVE lineage AS (
    SELECT id, task, id AS root FROM runs WHERE resumed_from_run IS NULL
    UNION ALL
    SELECT r.id, r.task, l.root FROM lineage l
    JOIN runs r ON r.task = l.task AND r.resumed_from_run = l.id
)
UPDATE runs r SET origin_run_id = l.root, budget_owner = r.id
FROM lineage l WHERE r.id = l.id AND r.origin_run_id IS NULL;
UPDATE runs SET origin_run_id = id, budget_owner = id WHERE origin_run_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_run_origin ON runs(task, origin_run_id, seq);
CREATE INDEX IF NOT EXISTS idx_run_budget ON runs(budget_owner);
CREATE UNIQUE INDEX IF NOT EXISTS idx_peer_resume ON runs(resumed_from_run) WHERE peer_resume;
CREATE OR REPLACE FUNCTION set_run_origin() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.resumed_from_run IS NOT NULL THEN
        SELECT origin_run_id, CASE WHEN NEW.peer_resume THEN budget_owner ELSE NEW.id END
          INTO NEW.origin_run_id, NEW.budget_owner FROM runs
          WHERE id = NEW.resumed_from_run AND task = NEW.task;
    END IF;
    NEW.origin_run_id := COALESCE(NEW.origin_run_id, NEW.id);
    NEW.budget_owner := COALESCE(NEW.budget_owner, NEW.id);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS assign_run_origin ON runs;
CREATE TRIGGER assign_run_origin BEFORE INSERT ON runs
    FOR EACH ROW EXECUTE FUNCTION set_run_origin();

CREATE TABLE IF NOT EXISTS peer_barriers (
    run TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    checkpoint_ref JSONB NOT NULL,
    answers JSONB NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','sealed','cancelled')),
    successor TEXT UNIQUE REFERENCES runs(id)
);
ALTER TABLE peer_barriers ADD COLUMN IF NOT EXISTS call_order TEXT[] NOT NULL DEFAULT '{}';
CREATE INDEX IF NOT EXISTS idx_peer_open ON peer_barriers(task) WHERE status = 'open';
CREATE TABLE IF NOT EXISTS peer_batches (
    batch_id TEXT PRIMARY KEY,
    caller TEXT NOT NULL REFERENCES peer_barriers(run) ON DELETE CASCADE,
    interrupt_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    model_turn TEXT NOT NULL,
    mode TEXT NOT NULL,
    error_code TEXT,
    UNIQUE(caller, interrupt_id),
    UNIQUE(caller, model_turn, call_id)
);
ALTER TABLE task_work_items ADD COLUMN IF NOT EXISTS peer_outcome JSONB;
CREATE TABLE IF NOT EXISTS barrier_requests (
    ws TEXT NOT NULL REFERENCES workspaces(id),
    author TEXT NOT NULL REFERENCES users(id),
    request_digest TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    caller TEXT NOT NULL REFERENCES peer_barriers(run) ON DELETE CASCADE,
    question TEXT NOT NULL,
    message_seq BIGINT REFERENCES messages(seq),
    PRIMARY KEY(ws, author, request_digest),
    UNIQUE(caller, question)
);

CREATE TABLE IF NOT EXISTS checkpoint_write_journal (
    seq BIGSERIAL UNIQUE NOT NULL,
    thread_id TEXT NOT NULL,
    lease TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL,
    checkpoint_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    existed BOOLEAN NOT NULL,
    channel TEXT,
    type TEXT,
    blob BYTEA,
    task_path TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (thread_id, lease, checkpoint_ns, checkpoint_id, task_id, idx)
);
CREATE INDEX IF NOT EXISTS idx_checkpoint_write_journal_thread_seq
    ON checkpoint_write_journal (thread_id, seq DESC);

CREATE TABLE IF NOT EXISTS login_throttles (
    throttle_key TEXT PRIMARY KEY,
    failures INTEGER NOT NULL DEFAULT 0,
    window_started DOUBLE PRECISION NOT NULL,
    locked_until DOUBLE PRECISION NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS memory_entries (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    scope TEXT NOT NULL CHECK (scope IN ('user', 'agent', 'workspace')),
    scope_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    topic TEXT NOT NULL DEFAULT 'general',
    content TEXT NOT NULL,
    search_tsv TSVECTOR NOT NULL,
    embedding REAL[],
    embedding_model TEXT,
    source_task TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    source_run TEXT REFERENCES runs(id) ON DELETE SET NULL,
    author_user TEXT REFERENCES users(id) ON DELETE SET NULL,
    created DOUBLE PRECISION NOT NULL,
    updated DOUBLE PRECISION NOT NULL,
    UNIQUE (ws, scope, scope_id, file_path, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_memory_entries_scope_updated
    ON memory_entries (ws, scope, scope_id, updated DESC);
CREATE INDEX IF NOT EXISTS idx_memory_entries_tsv
    ON memory_entries USING GIN (search_tsv);

CREATE TABLE IF NOT EXISTS message_search_index (
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    seq BIGINT NOT NULL REFERENCES messages(seq) ON DELETE CASCADE,
    ws TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    search_tsv TSVECTOR NOT NULL,
    embedding REAL[],
    embedding_model TEXT,
    updated DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (task, seq)
);
CREATE INDEX IF NOT EXISTS idx_message_search_index_ws_task
    ON message_search_index (ws, task, seq DESC);
CREATE INDEX IF NOT EXISTS idx_message_search_index_tsv
    ON message_search_index USING GIN (search_tsv);

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS is_eval BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_tasks_ws_non_eval
    ON tasks (ws, created DESC)
    WHERE NOT is_eval;

CREATE TABLE IF NOT EXISTS agent_rollouts (
    ws TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    agent TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    stable_version INTEGER NOT NULL,
    candidate_version INTEGER,
    canary_bps INTEGER NOT NULL DEFAULT 0 CHECK (canary_bps >= 0 AND canary_bps <= 10000),
    auto_rollback BOOLEAN NOT NULL DEFAULT TRUE,
    last_rollback_reason TEXT,
    last_rollback_version INTEGER,
    last_rollback_at DOUBLE PRECISION,
    updated DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (ws, agent),
    FOREIGN KEY (agent, stable_version) REFERENCES versions(agent, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS eval_suites (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    slug TEXT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'custom' CHECK (source IN ('seed', 'custom', 'harvested')),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created DOUBLE PRECISION NOT NULL,
    updated DOUBLE PRECISION NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_eval_suites_ws_slug
    ON eval_suites (ws, slug)
    WHERE slug IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_eval_suites_ws_updated
    ON eval_suites (ws, updated DESC);

CREATE TABLE IF NOT EXISTS eval_cases (
    id TEXT PRIMARY KEY,
    suite_id TEXT NOT NULL REFERENCES eval_suites(id) ON DELETE CASCADE,
    ws TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    slug TEXT,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    execution_mode TEXT NOT NULL DEFAULT 'act' CHECK (execution_mode IN ('act', 'plan')),
    rubric TEXT NOT NULL DEFAULT '',
    assertions JSONB NOT NULL DEFAULT '{}'::jsonb,
    seed_files JSONB NOT NULL DEFAULT '[]'::jsonb,
    recorded_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_task TEXT,
    source_run TEXT,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created DOUBLE PRECISION NOT NULL,
    updated DOUBLE PRECISION NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_eval_cases_suite_slug
    ON eval_cases (suite_id, slug)
    WHERE slug IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_eval_cases_suite_created
    ON eval_cases (suite_id, created ASC);

CREATE TABLE IF NOT EXISTS eval_runs (
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    suite_id TEXT REFERENCES eval_suites(id) ON DELETE SET NULL,
    suite_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    trials_k INTEGER NOT NULL DEFAULT 1 CHECK (trials_k >= 1 AND trials_k <= 5),
    tool_mode TEXT NOT NULL DEFAULT 'live' CHECK (tool_mode IN ('live', 'recorded')),
    target_a JSONB NOT NULL,
    target_b JSONB,
    case_snapshots JSONB NOT NULL DEFAULT '[]'::jsonb,
    summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT,
    lease TEXT,
    lease_until DOUBLE PRECISION,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created DOUBLE PRECISION NOT NULL,
    completed_at DOUBLE PRECISION
);
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS case_snapshots JSONB NOT NULL DEFAULT '[]'::jsonb;
CREATE INDEX IF NOT EXISTS idx_eval_runs_ws_created
    ON eval_runs (ws, created DESC);
CREATE INDEX IF NOT EXISTS idx_eval_runs_queue
    ON eval_runs (status, lease_until, created ASC);

CREATE TABLE IF NOT EXISTS eval_case_results (
    id TEXT PRIMARY KEY,
    eval_run TEXT NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
    case_id TEXT NOT NULL,
    case_title TEXT NOT NULL,
    case_digest TEXT NOT NULL DEFAULT '',
    variant TEXT NOT NULL CHECK (variant IN ('a', 'b')),
    trial_index INTEGER NOT NULL CHECK (trial_index >= 1 AND trial_index <= 5),
    passed BOOLEAN NOT NULL,
    hard_passed BOOLEAN NOT NULL,
    rubric_score DOUBLE PRECISION,
    judge_source TEXT NOT NULL DEFAULT 'assertions',
    judge_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    reply_excerpt TEXT NOT NULL DEFAULT '',
    called_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    assertion_details JSONB NOT NULL DEFAULT '[]'::jsonb,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
    created DOUBLE PRECISION NOT NULL,
    UNIQUE (eval_run, case_id, variant, trial_index)
);
ALTER TABLE eval_case_results ADD COLUMN IF NOT EXISTS case_digest TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_eval_case_results_run
    ON eval_case_results (eval_run, created ASC);

CREATE TABLE IF NOT EXISTS agentos_schema_migrations (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    ddl_digest TEXT NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL
);

CREATE OR REPLACE FUNCTION agentos_notify_workspace_commit() RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify(
        'agentos_rev_' || substr(encode(sha256(current_schema()::bytea), 'hex'), 1, 16),
        TG_TABLE_NAME
    );
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE TRIGGER trg_agentos_rev_run_events
    AFTER INSERT OR UPDATE OR DELETE ON run_events
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_sessions
    AFTER INSERT OR UPDATE OR DELETE ON sessions
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_agent_catalog
    AFTER INSERT OR UPDATE OR DELETE ON agent_catalog_revisions
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_event_channels
    AFTER INSERT OR UPDATE OR DELETE ON event_channels
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_channel_threads
    AFTER INSERT OR UPDATE OR DELETE ON channel_threads
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_tasks
    AFTER INSERT OR UPDATE OR DELETE ON tasks
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_task_members
    AFTER INSERT OR UPDATE OR DELETE ON task_members
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_task_agents
    AFTER INSERT OR UPDATE OR DELETE ON task_agents
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_delegated_tasks
    AFTER INSERT OR UPDATE OR DELETE ON delegated_tasks
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_plugin_wheels
    AFTER INSERT OR UPDATE OR DELETE ON plugin_wheels
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_mcp_catalog
    AFTER INSERT OR UPDATE OR DELETE ON mcp_catalog_revision
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_agent_rollouts
    AFTER INSERT OR UPDATE OR DELETE ON agent_rollouts
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_eval_suites
    AFTER INSERT OR UPDATE OR DELETE ON eval_suites
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_eval_cases
    AFTER INSERT OR UPDATE OR DELETE ON eval_cases
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_eval_runs
    AFTER INSERT OR UPDATE OR DELETE ON eval_runs
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_eval_case_results
    AFTER INSERT OR UPDATE OR DELETE ON eval_case_results
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
