-- OAuth authorization codes the remote server has exchanged for tokens. A code is a sealed
-- record the server keeps nowhere else, so this table is what makes it usable once
-- (RFC 6749 4.1.2). Only a hash is kept; the code itself is a credential until it expires.
CREATE TABLE oauth_code_used (
    code_hash TEXT PRIMARY KEY,
    used_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TRIGGER oauth_code_used_append_only
    BEFORE UPDATE OR DELETE ON oauth_code_used
    FOR EACH ROW EXECUTE FUNCTION refuse_mutation();
CREATE TRIGGER oauth_code_used_no_truncate
    BEFORE TRUNCATE ON oauth_code_used
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_mutation();
