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
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, router_id TEXT NOT NULL REFERENCES routers, ws TEXT NOT NULL REFERENCES workspaces, owner TEXT NOT NULL REFERENCES users, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL, FOREIGN KEY(agent_id,version) REFERENCES versions(agent,version));
CREATE TABLE IF NOT EXISTS task_members(member TEXT NOT NULL REFERENCES users, task TEXT NOT NULL REFERENCES tasks, PRIMARY KEY(member,task));
CREATE VIEW IF NOT EXISTS delegation_links AS
    SELECT d.child_task,b.parent_task,d.batch,d.position
      FROM delegated_tasks d JOIN delegation_batches b ON b.dispatch_run=d.batch;
CREATE VIEW IF NOT EXISTS effective_task_members AS
    SELECT member,task FROM task_members
    UNION ALL SELECT m.member,l.child_task FROM delegation_links l JOIN task_members m ON m.task=l.parent_task;
CREATE TABLE IF NOT EXISTS runs(seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL REFERENCES tasks, ws TEXT NOT NULL REFERENCES workspaces, author TEXT NOT NULL REFERENCES users, request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until REAL, UNIQUE(author,request_id));
CREATE TABLE IF NOT EXISTS messages(seq INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks, run TEXT NOT NULL REFERENCES runs(id), role TEXT NOT NULL, text TEXT NOT NULL, created REAL, time_source TEXT NOT NULL DEFAULT 'sent');
CREATE TABLE IF NOT EXISTS thread_checkpoints(
    task TEXT PRIMARY KEY REFERENCES tasks, checkpoint_ref TEXT NOT NULL,
    interrupt_id TEXT, input_seq INTEGER NOT NULL REFERENCES messages(seq)
);
CREATE TABLE IF NOT EXISTS tool_calls(seq INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), name TEXT NOT NULL, args TEXT NOT NULL, result TEXT NOT NULL, status TEXT NOT NULL, model_turn TEXT, call_id TEXT, framework INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS delegated_readme_findings(
    receipt INTEGER PRIMARY KEY REFERENCES tool_calls(seq), finding TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_cooldowns(
    scope TEXT PRIMARY KEY, reason TEXT NOT NULL, until REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS model_calls(id TEXT NOT NULL, run TEXT NOT NULL REFERENCES runs(id), model TEXT NOT NULL, input INTEGER, output INTEGER, PRIMARY KEY(run,id));
CREATE TABLE IF NOT EXISTS pending_routes(run TEXT PRIMARY KEY REFERENCES runs(id), task TEXT UNIQUE NOT NULL REFERENCES tasks(id), candidates TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_by_run ON run_events(run,seq);
CREATE INDEX IF NOT EXISTS tool_calls_by_run ON tool_calls(run,name,status);
CREATE INDEX IF NOT EXISTS runs_ready ON runs(state,seq);
CREATE INDEX IF NOT EXISTS runs_task ON runs(task,seq);
CREATE TABLE IF NOT EXISTS delegation_batches(
    dispatch_run TEXT PRIMARY KEY REFERENCES runs(id),
    parent_task TEXT NOT NULL REFERENCES tasks(id),
    synthesis_run TEXT UNIQUE REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS delegation_by_parent ON delegation_batches(parent_task);
CREATE TABLE IF NOT EXISTS workflow_definitions(
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES workspaces,
    name_key TEXT NOT NULL,
    current_revision INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(ws, name_key)
);
CREATE TABLE IF NOT EXISTS workflow_definition_revisions(
    definition TEXT NOT NULL REFERENCES workflow_definitions,
    revision INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    type TEXT NOT NULL,
    configuration TEXT NOT NULL,
    author TEXT NOT NULL REFERENCES users,
    created REAL NOT NULL,
    PRIMARY KEY(definition, revision)
);
CREATE TABLE IF NOT EXISTS workflow_launches(
    task TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    run TEXT UNIQUE NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    definition TEXT NOT NULL,
    revision INTEGER NOT NULL,
    method TEXT NOT NULL,
    original TEXT NOT NULL,
    FOREIGN KEY(definition,revision) REFERENCES workflow_definition_revisions(definition,revision)
);
CREATE VIEW IF NOT EXISTS workflow_launch_history AS
    SELECT l.task,l.run,l.original,
           json_object('id',l.definition,'name',r.name,'revision',l.revision,'method',l.method) AS identity
      FROM workflow_launches l JOIN workflow_definition_revisions r
        ON r.definition=l.definition AND r.revision=l.revision;
CREATE TABLE IF NOT EXISTS review_workflows(
    batch TEXT PRIMARY KEY REFERENCES delegation_batches(dispatch_run)
);
CREATE TABLE IF NOT EXISTS review_node_instructions(
    task TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    instructions TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_verification_criteria(
    task TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    origin_run TEXT UNIQUE NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    criteria TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_harness_policy(
    run TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL, trigger TEXT, sources TEXT NOT NULL,
    candidate TEXT
);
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
CREATE TABLE IF NOT EXISTS github_sync_connections(
    ws TEXT NOT NULL REFERENCES workspaces, member TEXT NOT NULL REFERENCES users,
    credential BLOB NOT NULL, PRIMARY KEY(ws,member)
);
CREATE TABLE IF NOT EXISTS pr_tracks(
    id INTEGER PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces,
    router TEXT NOT NULL REFERENCES routers, task TEXT NOT NULL REFERENCES tasks,
    source_run TEXT NOT NULL REFERENCES runs(id), publisher TEXT NOT NULL REFERENCES users,
    sync_owner TEXT NOT NULL REFERENCES users, repo TEXT NOT NULL, number INTEGER NOT NULL,
    interval_minutes INTEGER NOT NULL CHECK(interval_minutes>0), next_due REAL NOT NULL,
    pause TEXT, lease TEXT, lease_until REAL, last_sync REAL,
    UNIQUE(ws,router,repo,number)
);
CREATE INDEX IF NOT EXISTS pr_tracks_due ON pr_tracks(pause,next_due);
CREATE TABLE IF NOT EXISTS pr_comment_cursors(
    track INTEGER NOT NULL REFERENCES pr_tracks, feed TEXT NOT NULL,
    updated_at REAL NOT NULL, PRIMARY KEY(track,feed)
);
CREATE TABLE IF NOT EXISTS pr_seen(
    track INTEGER NOT NULL REFERENCES pr_tracks, identity TEXT NOT NULL, PRIMARY KEY(track,identity)
);
CREATE TABLE IF NOT EXISTS mcp_servers(
    id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, name TEXT NOT NULL,
    url TEXT NOT NULL, auth TEXT NOT NULL, github INTEGER NOT NULL,
    client_id TEXT, client_secret BLOB, callback TEXT, UNIQUE(ws,name)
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
    UNIQUE(server,name)
);
CREATE TABLE IF NOT EXISTS mcp_readonly_tools(
    tool TEXT PRIMARY KEY REFERENCES mcp_tools(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS mcp_read_scopes(
    receipt INTEGER PRIMARY KEY REFERENCES tool_calls(seq) ON DELETE CASCADE,
    member TEXT NOT NULL REFERENCES users, revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_annotation_sync(
    server TEXT PRIMARY KEY REFERENCES mcp_servers(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS mcp_credentials(
    server TEXT NOT NULL REFERENCES mcp_servers ON DELETE CASCADE, member TEXT NOT NULL REFERENCES users,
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
    server TEXT NOT NULL REFERENCES mcp_servers, member TEXT NOT NULL REFERENCES users
);
CREATE TABLE IF NOT EXISTS pr_actions(
    message INTEGER PRIMARY KEY REFERENCES messages(seq),
    track INTEGER NOT NULL REFERENCES pr_tracks, state TEXT NOT NULL,
    destination TEXT, approver TEXT REFERENCES users, run TEXT REFERENCES runs(id)
);
CREATE TABLE IF NOT EXISTS pr_approval_runs(
    run TEXT PRIMARY KEY REFERENCES runs(id), action INTEGER NOT NULL REFERENCES pr_actions(message)
);
CREATE TABLE IF NOT EXISTS mcp_catalog_revision(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pr_publications (
    action INTEGER PRIMARY KEY REFERENCES pr_actions(message)
);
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
    name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL, secret BLOB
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

CREATE TABLE IF NOT EXISTS model_context_windows(
    revision INTEGER PRIMARY KEY REFERENCES model_connection_revisions(revision), tokens INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS version_model_policy(
    agent TEXT NOT NULL, version INTEGER NOT NULL, fallback TEXT REFERENCES model_connections,
    PRIMARY KEY(agent,version), FOREIGN KEY(agent,version) REFERENCES versions
);
CREATE TABLE IF NOT EXISTS version_reasoning_policy(
    agent TEXT NOT NULL, version INTEGER NOT NULL,
    reasoning_enabled INTEGER NOT NULL DEFAULT 0,
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    api_compatibility TEXT NOT NULL DEFAULT 'openai',
    PRIMARY KEY(agent,version), FOREIGN KEY(agent,version) REFERENCES versions(agent,version)
);
CREATE TABLE IF NOT EXISTS run_reasoning_overrides(
    run TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    reasoning_effort TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_revision_prices(
    revision INTEGER PRIMARY KEY REFERENCES model_connection_revisions(revision),
    input_rate REAL, cached_rate REAL, output_rate REAL
);

CREATE TABLE IF NOT EXISTS pr_publication_attempts(
    marker TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks ON DELETE CASCADE,
    server TEXT NOT NULL REFERENCES mcp_servers ON DELETE CASCADE, member TEXT NOT NULL REFERENCES users,
    repo TEXT NOT NULL, number INTEGER NOT NULL, action INTEGER REFERENCES pr_actions ON DELETE CASCADE,
    body_digest TEXT, dispatch_key TEXT, binding TEXT, confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_unresolved_publication
ON pr_publication_attempts(task,server,member,repo,number) WHERE confirmed=0;

CREATE TABLE IF NOT EXISTS pending_tool_writes(
    id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks ON DELETE CASCADE,
    tool TEXT NOT NULL, arguments_digest TEXT NOT NULL, dispatch_key TEXT, UNIQUE(task,tool,arguments_digest)
);

CREATE TABLE IF NOT EXISTS agent_harness_limits(
    agent TEXT NOT NULL, version INTEGER NOT NULL, limits TEXT NOT NULL,
    PRIMARY KEY(agent,version), FOREIGN KEY(agent,version) REFERENCES versions(agent,version)
);
CREATE TABLE IF NOT EXISTS tool_dispatch_results(
    dispatch_key TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    result TEXT NOT NULL, binding TEXT
);
CREATE TABLE IF NOT EXISTS context_batches(
    batch TEXT PRIMARY KEY REFERENCES delegation_batches(dispatch_run) ON DELETE CASCADE,
    child_limit INTEGER NOT NULL CHECK(child_limit>0)
);
