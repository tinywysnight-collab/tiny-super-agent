PRAGMA journal_mode=WAL;
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en');
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user TEXT NOT NULL REFERENCES users, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS routers(id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, owner TEXT NOT NULL REFERENCES users);
CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, owner TEXT NOT NULL REFERENCES users, display_name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_catalog_revisions(ws TEXT PRIMARY KEY REFERENCES workspaces, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS versions(agent TEXT NOT NULL REFERENCES agents, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, tools TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(agent,version));
CREATE TABLE IF NOT EXISTS version_delegates(
    agent TEXT NOT NULL, version INTEGER NOT NULL, delegate TEXT NOT NULL REFERENCES agents,
    PRIMARY KEY(agent,version,delegate), FOREIGN KEY(agent,version) REFERENCES versions(agent,version),
    CHECK(agent!=delegate)
);
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, router_id TEXT NOT NULL REFERENCES routers, ws TEXT NOT NULL REFERENCES workspaces, owner TEXT NOT NULL REFERENCES users, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL, rubric TEXT, FOREIGN KEY(agent_id,version) REFERENCES versions(agent,version));
CREATE TABLE IF NOT EXISTS task_members(member TEXT NOT NULL REFERENCES users, task TEXT NOT NULL REFERENCES tasks, PRIMARY KEY(member,task));
CREATE VIEW IF NOT EXISTS delegation_links AS
    SELECT d.child_task,b.parent_task,d.batch,d.position
      FROM delegated_tasks d JOIN delegation_batches b ON b.dispatch_run=d.batch;
CREATE VIEW IF NOT EXISTS effective_task_members AS
    SELECT member,task FROM task_members
    UNION ALL SELECT m.member,l.child_task FROM delegation_links l JOIN task_members m ON m.task=l.parent_task;
CREATE TABLE IF NOT EXISTS runs(seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL REFERENCES tasks, ws TEXT NOT NULL REFERENCES workspaces, author TEXT NOT NULL REFERENCES users, request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until REAL, reasoning_effort TEXT, mode TEXT NOT NULL DEFAULT 'normal', UNIQUE(author,request_id));
CREATE TABLE IF NOT EXISTS messages(seq INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks, run TEXT NOT NULL REFERENCES runs(id), role TEXT NOT NULL, text TEXT NOT NULL, created REAL, time_source TEXT NOT NULL DEFAULT 'sent');
CREATE TABLE IF NOT EXISTS thread_checkpoints(
    task TEXT PRIMARY KEY REFERENCES tasks, checkpoint_ref TEXT NOT NULL,
    interrupt_id TEXT, input_seq INTEGER NOT NULL REFERENCES messages(seq)
);
CREATE TABLE IF NOT EXISTS tool_calls(seq INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), name TEXT NOT NULL, args TEXT NOT NULL, result TEXT NOT NULL, status TEXT NOT NULL, model_turn TEXT, call_id TEXT, framework INTEGER NOT NULL DEFAULT 0, server_name TEXT, remote_name TEXT);
CREATE TABLE IF NOT EXISTS model_calls(id TEXT NOT NULL, run TEXT NOT NULL REFERENCES runs(id), model TEXT NOT NULL, input INTEGER, output INTEGER, PRIMARY KEY(run,id));
CREATE TABLE IF NOT EXISTS pending_routes(run TEXT PRIMARY KEY REFERENCES runs(id), task TEXT UNIQUE NOT NULL REFERENCES tasks(id), candidates TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_by_run ON run_events(run,seq);
CREATE INDEX IF NOT EXISTS runs_ready ON runs(state,seq);
CREATE INDEX IF NOT EXISTS runs_task ON runs(task,seq);
CREATE TABLE IF NOT EXISTS delegation_batches(
    dispatch_run TEXT PRIMARY KEY REFERENCES runs(id),
    parent_task TEXT NOT NULL REFERENCES tasks(id),
    synthesis_run TEXT UNIQUE REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS delegation_by_parent ON delegation_batches(parent_task);
CREATE TABLE IF NOT EXISTS delegation_questions(
    question_id TEXT PRIMARY KEY,
    batch TEXT NOT NULL REFERENCES delegation_batches(dispatch_run),
    interrupt_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    options TEXT NOT NULL,
    reply_run TEXT UNIQUE REFERENCES runs(id),
    UNIQUE(batch,position)
);
CREATE TABLE IF NOT EXISTS delegated_tasks(
    child_task TEXT PRIMARY KEY REFERENCES tasks(id),
    batch TEXT NOT NULL REFERENCES delegation_batches(dispatch_run),
    position INTEGER NOT NULL,
    outcome_run TEXT REFERENCES runs(id),
    UNIQUE(batch,position)
);
CREATE TABLE IF NOT EXISTS plugin_wheels(
    digest TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, version TEXT NOT NULL, filename TEXT NOT NULL,
    content BLOB NOT NULL, manifest TEXT, published INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS plugin_workers(
    worker_id TEXT PRIMARY KEY, instance TEXT NOT NULL, phase TEXT NOT NULL, last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plugin_instances(
    worker_id TEXT NOT NULL REFERENCES plugin_workers, instance TEXT NOT NULL,
    PRIMARY KEY(worker_id,instance)
);
CREATE TABLE IF NOT EXISTS plugin_installs(
    digest TEXT NOT NULL REFERENCES plugin_wheels, worker_id TEXT NOT NULL, instance TEXT NOT NULL,
    target INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending', error TEXT,
    attempt INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(digest,worker_id,instance), FOREIGN KEY(worker_id,instance) REFERENCES plugin_instances
);
CREATE TABLE IF NOT EXISTS plugin_tools(
    id TEXT PRIMARY KEY, digest TEXT NOT NULL REFERENCES plugin_wheels, definition TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_channels(
    id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces,
    provider TEXT NOT NULL, name TEXT NOT NULL,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    trigger_handle TEXT NOT NULL, events TEXT NOT NULL, repositories TEXT NOT NULL,
    secret BLOB NOT NULL, secret_revision TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL CHECK(interval_seconds>0),
    enabled INTEGER NOT NULL DEFAULT 1, error TEXT,
    next_due REAL NOT NULL, last_sync REAL,
    lease TEXT, lease_until REAL, created REAL NOT NULL,
    UNIQUE(ws,name)
);
CREATE INDEX IF NOT EXISTS event_channels_due ON event_channels(enabled,error,next_due);
CREATE TABLE IF NOT EXISTS channel_cursors(
    channel TEXT NOT NULL REFERENCES event_channels(id) ON DELETE CASCADE,
    repo TEXT NOT NULL, feed TEXT NOT NULL,
    baseline_ts REAL NOT NULL, cursor_ts REAL NOT NULL,
    PRIMARY KEY(channel,repo,feed)
);
CREATE TABLE IF NOT EXISTS channel_threads(
    ws TEXT NOT NULL REFERENCES workspaces, provider TEXT NOT NULL,
    repo TEXT NOT NULL, item_number INTEGER NOT NULL, item_kind TEXT NOT NULL,
    task TEXT UNIQUE NOT NULL REFERENCES tasks(id), created REAL NOT NULL,
    PRIMARY KEY(ws,provider,repo,item_number)
);
CREATE TABLE IF NOT EXISTS channel_events(
    ws TEXT NOT NULL REFERENCES workspaces, provider TEXT NOT NULL,
    repo TEXT NOT NULL, event_key TEXT NOT NULL,
    deferred_task TEXT REFERENCES tasks(id),
    deferred_author TEXT REFERENCES users(id),
    deferred_prompt TEXT, created REAL NOT NULL,
    PRIMARY KEY(ws,provider,repo,event_key)
);
CREATE INDEX IF NOT EXISTS channel_events_deferred
    ON channel_events(deferred_task,created) WHERE deferred_prompt IS NOT NULL;
CREATE TABLE IF NOT EXISTS mcp_servers(
    id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, name TEXT NOT NULL,
    url TEXT NOT NULL, auth TEXT NOT NULL, github INTEGER NOT NULL,
    client_id TEXT, client_secret BLOB, callback TEXT,
    shared_secret BLOB, shared_revision TEXT, deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mcp_server_guidance(
    server TEXT PRIMARY KEY REFERENCES mcp_servers, instructions TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_oauth_settings(
    server TEXT PRIMARY KEY REFERENCES mcp_servers, issuer TEXT NOT NULL, scope TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_tools(
    id TEXT PRIMARY KEY, server TEXT NOT NULL REFERENCES mcp_servers, name TEXT NOT NULL,
    description TEXT NOT NULL, schema TEXT NOT NULL, active INTEGER NOT NULL,
    read_only INTEGER NOT NULL DEFAULT 0,
    UNIQUE(server,name)
);
CREATE TABLE IF NOT EXISTS mcp_credentials(
    server TEXT NOT NULL REFERENCES mcp_servers, member TEXT NOT NULL REFERENCES users,
    secret BLOB NOT NULL, revision TEXT NOT NULL, PRIMARY KEY(server,member)
);
CREATE TABLE IF NOT EXISTS mcp_accounts(
    server TEXT NOT NULL, member TEXT NOT NULL, login TEXT NOT NULL, PRIMARY KEY(server,member),
    FOREIGN KEY(server,member) REFERENCES mcp_credentials(server,member) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS mcp_consents(
    state TEXT PRIMARY KEY, server TEXT NOT NULL REFERENCES mcp_servers,
    member TEXT NOT NULL REFERENCES users, verifier BLOB NOT NULL, token_url TEXT NOT NULL,
    resource TEXT NOT NULL, thread TEXT NOT NULL, question TEXT, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_view_choices(
    member TEXT NOT NULL REFERENCES users, thread TEXT NOT NULL, server TEXT NOT NULL REFERENCES mcp_servers,
    PRIMARY KEY(member,thread,server)
);
CREATE TABLE IF NOT EXISTS mcp_waits(
    question TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks,
    server TEXT NOT NULL REFERENCES mcp_servers, member TEXT NOT NULL REFERENCES users,
    invalidated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mcp_catalog_revision(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS skill_releases (
    id TEXT PRIMARY KEY, ws TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL,
    description TEXT NOT NULL, digest TEXT NOT NULL, files TEXT NOT NULL,
    UNIQUE(ws, name, version), UNIQUE(ws, digest)
);
CREATE TABLE IF NOT EXISTS version_skills (
    agent TEXT NOT NULL, version INTEGER NOT NULL, release TEXT NOT NULL REFERENCES skill_releases(id),
    PRIMARY KEY(agent, version, release), FOREIGN KEY(agent,version) REFERENCES versions(agent,version)
);
COMMIT;

CREATE TABLE IF NOT EXISTS model_connections(
    id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, current_revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS model_connection_revisions(
    revision INTEGER PRIMARY KEY, connection TEXT NOT NULL REFERENCES model_connections,
    name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL, secret BLOB,
    context_window INTEGER NOT NULL DEFAULT 128000
);
CREATE TABLE IF NOT EXISTS workspace_model_defaults(
    ws TEXT PRIMARY KEY REFERENCES workspaces, connection TEXT NOT NULL REFERENCES model_connections
);
CREATE TABLE IF NOT EXISTS version_model_connections(
    agent TEXT NOT NULL, version INTEGER NOT NULL, connection TEXT NOT NULL REFERENCES model_connections,
    PRIMARY KEY(agent,version), FOREIGN KEY(agent,version) REFERENCES versions
);
CREATE TABLE IF NOT EXISTS run_model_bindings(
    run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, stage TEXT NOT NULL, revision INTEGER REFERENCES model_connection_revisions,
    model TEXT NOT NULL, PRIMARY KEY(run,stage)
);

CREATE TABLE IF NOT EXISTS model_revision_prices(
    revision INTEGER PRIMARY KEY REFERENCES model_connection_revisions(revision),
    input_rate REAL, cached_rate REAL, output_rate REAL
);

CREATE TABLE IF NOT EXISTS version_reasoning_policy(
    agent TEXT NOT NULL,
    version INTEGER NOT NULL,
    api_compatibility TEXT NOT NULL DEFAULT 'openai',
    reasoning_enabled INTEGER NOT NULL DEFAULT 0,
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    fallback_connection TEXT REFERENCES model_connections(id),
    max_input_tokens INTEGER NOT NULL DEFAULT 2000000,
    max_model_calls INTEGER NOT NULL DEFAULT 80,
    max_run_seconds INTEGER NOT NULL DEFAULT 1800,
    PRIMARY KEY(agent,version),
    FOREIGN KEY(agent,version) REFERENCES versions(agent,version)
);

CREATE TABLE IF NOT EXISTS model_cooldowns(
    scope TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    until REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS task_delegate_versions(
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    delegate TEXT NOT NULL REFERENCES agents(id),
    version INTEGER NOT NULL,
    subagent_name TEXT,
    PRIMARY KEY(task,delegate),
    FOREIGN KEY(delegate,version) REFERENCES versions(agent,version)
);

CREATE TABLE IF NOT EXISTS pending_tool_writes(
    task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    call_key TEXT NOT NULL,
    run TEXT NOT NULL REFERENCES runs(id),
    tool TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    state TEXT NOT NULL,
    result_json TEXT,
    updated_at REAL NOT NULL,
    args_hash TEXT,
    PRIMARY KEY(task,call_key)
);
