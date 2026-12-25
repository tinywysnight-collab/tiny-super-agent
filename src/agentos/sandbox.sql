-- Schema generation 2. Run after the generation-1 base tables and lineage trigger.
CREATE UNIQUE INDEX IF NOT EXISTS sandbox_task_scope ON tasks(ws,id);
CREATE UNIQUE INDEX IF NOT EXISTS sandbox_agent_scope ON agents(ws,id);
CREATE UNIQUE INDEX IF NOT EXISTS sandbox_run_scope ON runs(ws,task,id);

CREATE TABLE IF NOT EXISTS sandbox_profiles (
    id text PRIMARY KEY, ws text NOT NULL REFERENCES workspaces(id),
    revision bigint NOT NULL, image text NOT NULL, network text NOT NULL
        CHECK (network IN ('packages','approved_https')),
    cache_ip inet NOT NULL, certificate text NOT NULL,
    enabled boolean NOT NULL DEFAULT true, revoked boolean NOT NULL DEFAULT false,
    created double precision NOT NULL,
    UNIQUE(ws,revision), UNIQUE(ws,id)
);
ALTER TABLE versions ADD COLUMN IF NOT EXISTS sandbox_profile text REFERENCES sandbox_profiles(id);
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS sandbox_choices jsonb;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS sandbox_revision bigint NOT NULL DEFAULT 0;

-- Pre-roster threads retain their own pinned primary, never a removed peer.
CREATE OR REPLACE VIEW sandbox_roster AS
    SELECT task, agent_id, version FROM task_agents WHERE active
    UNION ALL
    SELECT id, agent_id, version FROM tasks t
      WHERE NOT EXISTS (SELECT 1 FROM task_agents WHERE task=t.id);

CREATE TABLE IF NOT EXISTS sandbox_workspaces (
    id text PRIMARY KEY, ws text NOT NULL, task text NOT NULL,
    profile text NOT NULL, dedicated_agent text, prefix text NOT NULL,
    revision bigint NOT NULL DEFAULT 1, generation bigint NOT NULL DEFAULT 0,
    fence bigint NOT NULL DEFAULT 0, holder text, deadline double precision,
    state text NOT NULL DEFAULT 'idle' CHECK (state IN
        ('idle','creating','live','stopping','quarantined','missing','deleting','deleted')),
    reaper text, reap_until double precision, reset_at double precision, expires double precision, failure text,
    skills jsonb NOT NULL DEFAULT '[]', sources jsonb NOT NULL DEFAULT '[]',
    created double precision NOT NULL,
    FOREIGN KEY(ws,task) REFERENCES tasks(ws,id),
    FOREIGN KEY(ws,profile) REFERENCES sandbox_profiles(ws,id),
    FOREIGN KEY(ws,dedicated_agent) REFERENCES agents(ws,id),
    UNIQUE(ws,task,id), UNIQUE(task,id)
);
CREATE TABLE IF NOT EXISTS sandbox_assignments (
    ws text NOT NULL, task text NOT NULL, agent text NOT NULL, version integer NOT NULL,
    project text NOT NULL, prefix text, PRIMARY KEY(task,agent),
    FOREIGN KEY(ws,task,project) REFERENCES sandbox_workspaces(ws,task,id),
    FOREIGN KEY(ws,agent) REFERENCES agents(ws,id),
    FOREIGN KEY(agent,version) REFERENCES versions(agent,version)
);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS sandbox_target text;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='runs'::regclass
                   AND conname='sandbox_run_target') THEN
        ALTER TABLE runs ADD CONSTRAINT sandbox_run_target FOREIGN KEY(ws,task,sandbox_target)
            REFERENCES sandbox_workspaces(ws,task,id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS sandbox_instances (
    project text NOT NULL REFERENCES sandbox_workspaces(id), generation bigint NOT NULL,
    correlation text UNIQUE NOT NULL, provider_id text UNIQUE, state text NOT NULL,
    expires double precision, PRIMARY KEY(project,generation)
);
CREATE UNIQUE INDEX IF NOT EXISTS sandbox_active_instance ON sandbox_instances(project)
    WHERE state <> 'stopped';
CREATE TABLE IF NOT EXISTS sandbox_volumes (
    name text PRIMARY KEY, project text NOT NULL REFERENCES sandbox_workspaces(id),
    namespace text NOT NULL, generation bigint NOT NULL, uid text UNIQUE,
    purpose text NOT NULL CHECK (purpose IN ('primary','skills','baseline','scratch')),
    state text NOT NULL, correlation text UNIQUE NOT NULL,
    attachments jsonb NOT NULL DEFAULT '[]', failure text, UNIQUE(project,generation,purpose)
);
CREATE UNIQUE INDEX IF NOT EXISTS sandbox_one_primary ON sandbox_volumes(project)
    WHERE purpose='primary';
CREATE TABLE IF NOT EXISTS sandbox_operations (
    id text PRIMARY KEY, ws text NOT NULL, task text NOT NULL, project text NOT NULL,
    origin text NOT NULL, run text NOT NULL, agent text NOT NULL, scope text NOT NULL,
    turn text NOT NULL, call text NOT NULL, child text NOT NULL,
    digest text NOT NULL, generation bigint NOT NULL, fence bigint NOT NULL,
    attempt integer NOT NULL, provider_op text, outcome jsonb, created double precision NOT NULL,
    state text NOT NULL CHECK(state IN
        ('reserved','dispatched','completed','failed','unknown','acknowledged')),
    acknowledged_by text REFERENCES users(id), acknowledged_at double precision,
    FOREIGN KEY(ws,task,project) REFERENCES sandbox_workspaces(ws,task,id),
    FOREIGN KEY(ws,task,origin) REFERENCES runs(ws,task,id),
    FOREIGN KEY(ws,task,run) REFERENCES runs(ws,task,id),
    FOREIGN KEY(ws,agent) REFERENCES agents(ws,id),
    UNIQUE(origin,agent,scope,turn,call,child)
);
CREATE INDEX IF NOT EXISTS sandbox_open_operations ON sandbox_operations(project,state);
CREATE TABLE IF NOT EXISTS sandbox_revisions (
    id text PRIMARY KEY, project text NOT NULL REFERENCES sandbox_workspaces(id),
    revision bigint NOT NULL, author text NOT NULL REFERENCES users(id),
    manifest jsonb NOT NULL, created double precision NOT NULL
);
CREATE TABLE IF NOT EXISTS sandbox_controls (
    task text NOT NULL REFERENCES tasks(id), actor text NOT NULL REFERENCES users(id),
    request_id text NOT NULL, digest text NOT NULL, result jsonb NOT NULL,
    PRIMARY KEY(task,actor,request_id)
);

CREATE OR REPLACE FUNCTION sandbox_admission() RETURNS trigger AS $$
BEGIN
    IF NEW.resumed_from_run IS NOT NULL THEN
        SELECT sandbox_target INTO NEW.sandbox_target FROM runs
            WHERE task=NEW.task AND id=NEW.resumed_from_run;
    ELSIF current_setting('agentos.sandbox_enabled',true)='on'
          AND NEW.agent_id IS NOT NULL AND NEW.mode <> 'stage_plan' THEN
        SELECT s.id INTO NEW.sandbox_target
          FROM sandbox_assignments a
          JOIN sandbox_workspaces s ON s.id=a.project
          JOIN sandbox_profiles p ON p.id=s.profile
          JOIN versions v ON v.agent=a.agent AND v.version=a.version
          WHERE a.task=NEW.task AND a.ws=NEW.ws AND a.agent=NEW.agent_id
            AND a.version=NEW.version AND v.sandbox_profile=p.id
            AND p.enabled AND NOT p.revoked AND s.state NOT IN ('deleting','deleted');
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE OR REPLACE TRIGGER sandbox_target_on_insert BEFORE INSERT ON runs
    FOR EACH ROW EXECUTE FUNCTION sandbox_admission();

CREATE TABLE IF NOT EXISTS sandbox_reads (
    origin text NOT NULL REFERENCES runs(id), agent text NOT NULL REFERENCES agents(id),
    scope text NOT NULL, path text NOT NULL, revision bigint, digest text NOT NULL,
    PRIMARY KEY(origin,agent,scope,path)
);

CREATE TABLE IF NOT EXISTS sandbox_captures (
    id text PRIMARY KEY, project text NOT NULL REFERENCES sandbox_workspaces(id),
    author text NOT NULL REFERENCES users(id), paths jsonb NOT NULL,
    fence bigint NOT NULL, status text NOT NULL, created double precision NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS sandbox_active_capture ON sandbox_captures(project)
    WHERE status='pending';
CREATE TABLE IF NOT EXISTS sandbox_seeds (
    project text PRIMARY KEY REFERENCES sandbox_workspaces(id),
    source text NOT NULL REFERENCES sandbox_revisions(id),
    author text NOT NULL REFERENCES users(id),
    baseline boolean NOT NULL, installed boolean NOT NULL DEFAULT false,
    manifest jsonb NOT NULL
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

CREATE OR REPLACE TRIGGER trg_agentos_rev_sandbox_profiles
    AFTER INSERT OR UPDATE OR DELETE ON sandbox_profiles
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_sandbox_workspaces
    AFTER INSERT OR UPDATE OR DELETE ON sandbox_workspaces
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_sandbox_assignments
    AFTER INSERT OR UPDATE OR DELETE ON sandbox_assignments
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_sandbox_operations
    AFTER INSERT OR UPDATE OR DELETE ON sandbox_operations
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_sandbox_volumes
    AFTER INSERT OR UPDATE OR DELETE ON sandbox_volumes
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_sandbox_seeds
    AFTER INSERT OR UPDATE OR DELETE ON sandbox_seeds
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
CREATE OR REPLACE TRIGGER trg_agentos_rev_sandbox_captures
    AFTER INSERT OR UPDATE OR DELETE ON sandbox_captures
    FOR EACH STATEMENT EXECUTE FUNCTION agentos_notify_workspace_commit();
