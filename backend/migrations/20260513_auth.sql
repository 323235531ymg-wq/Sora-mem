CREATE TABLE IF NOT EXISTS users (
    id uuid PRIMARY KEY,
    email varchar(255) NOT NULL UNIQUE,
    password_hash text NOT NULL,
    email_verified_at timestamptz NULL,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_users_email ON users (email);

CREATE TABLE IF NOT EXISTS sessions (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash varchar(64) NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    created_at timestamptz DEFAULT now(),
    last_used_at timestamptz NULL,
    user_agent text NULL,
    ip varchar(100) NULL
);

CREATE INDEX IF NOT EXISTS ix_sessions_user_id ON sessions (user_id);
CREATE INDEX IF NOT EXISTS ix_sessions_token_hash ON sessions (token_hash);
CREATE INDEX IF NOT EXISTS ix_sessions_expires_at ON sessions (expires_at);

CREATE TABLE IF NOT EXISTS email_verifications (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash varchar(64) NOT NULL UNIQUE,
    purpose varchar(50) NOT NULL,
    expires_at timestamptz NOT NULL,
    used_at timestamptz NULL,
    created_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_email_verifications_user_id ON email_verifications (user_id);
CREATE INDEX IF NOT EXISTS ix_email_verifications_token_hash ON email_verifications (token_hash);
CREATE INDEX IF NOT EXISTS ix_email_verifications_expires_at ON email_verifications (expires_at);

CREATE TABLE IF NOT EXISTS login_attempts (
    id uuid PRIMARY KEY,
    email varchar(255) NOT NULL,
    ip varchar(100) NULL,
    success boolean NOT NULL DEFAULT false,
    attempted_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_login_attempts_email ON login_attempts (email);
CREATE INDEX IF NOT EXISTS ix_login_attempts_ip ON login_attempts (ip);
CREATE INDEX IF NOT EXISTS ix_login_attempts_attempted_at ON login_attempts (attempted_at);
