--
-- PostgreSQL database dump
--

\restrict upVhzqGgG5VeWqcpYVGSK55fLiTq3lCXcjc9Y5uetuP9BIJfDekWLW9z3z7nxeM

-- Dumped from database version 16.13 (Ubuntu 16.13-1.pgdg24.04+1)
-- Dumped by pg_dump version 16.13 (Ubuntu 16.13-1.pgdg24.04+1)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: vector; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;


--
-- Name: EXTENSION vector; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION vector IS 'vector data type and ivfflat and hnsw access methods';


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


--
-- Name: annotation_comments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.annotation_comments (
    id uuid NOT NULL,
    annotation_id uuid NOT NULL,
    role character varying(30),
    author character varying(100),
    content text NOT NULL,
    meta json,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: annotations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.annotations (
    id uuid NOT NULL,
    book_id uuid NOT NULL,
    chapter_index integer NOT NULL,
    anchor_text text NOT NULL,
    start_offset integer,
    end_offset integer,
    note text,
    source character varying(20),
    embedding public.vector(1024),
    embedding_model character varying(100),
    meta json,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: app_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.app_settings (
    key character varying(100) NOT NULL,
    value text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: app_settings_bg_backup_20260515; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.app_settings_bg_backup_20260515 (
    key character varying(100),
    value text,
    created_at timestamp with time zone,
    updated_at timestamp with time zone
);


--
-- Name: app_settings_bg_backup_20260515_retry; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.app_settings_bg_backup_20260515_retry (
    key character varying(100),
    value text,
    created_at timestamp with time zone,
    updated_at timestamp with time zone
);


--
-- Name: artifact_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.artifact_versions (
    id uuid NOT NULL,
    artifact_id uuid NOT NULL,
    version integer NOT NULL,
    filename character varying(511) NOT NULL,
    word_count integer DEFAULT 0 NOT NULL,
    line_count integer DEFAULT 0 NOT NULL,
    size_bytes integer DEFAULT 0 NOT NULL,
    created_by character varying(16) DEFAULT 'ai'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: artifacts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.artifacts (
    id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    base_name character varying(255) NOT NULL,
    extension character varying(32) DEFAULT ''::character varying NOT NULL,
    current_version integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: book_chapters; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.book_chapters (
    id uuid NOT NULL,
    book_id uuid NOT NULL,
    chapter_index integer NOT NULL,
    title character varying(500),
    content text NOT NULL,
    char_count integer,
    preread_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: books; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.books (
    id uuid NOT NULL,
    title character varying(500) NOT NULL,
    author character varying(255),
    format character varying(20) NOT NULL,
    source_filename character varying(500),
    total_chapters integer,
    current_chapter integer,
    tags json,
    meta json,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    max_progress double precision DEFAULT 0 NOT NULL
);


--
-- Name: conversation_attachments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.conversation_attachments (
    id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    filename character varying(255) NOT NULL,
    file_type character varying(50),
    content_text text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    uploaded_at_turn integer,
    image_path character varying(255)
);


--
-- Name: conversation_file_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.conversation_file_links (
    id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    file_id uuid NOT NULL,
    is_active boolean DEFAULT true,
    created_at timestamp with time zone DEFAULT now(),
    activated_at_turn integer
);


--
-- Name: conversations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.conversations (
    id uuid NOT NULL,
    title character varying(255),
    project_id uuid,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    summary text,
    carryover_context text,
    pinned boolean DEFAULT false,
    archived boolean DEFAULT false,
    embedding public.vector(1024),
    embedding_model character varying(100)
);


--
-- Name: daily_signals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.daily_signals (
    id uuid NOT NULL,
    signal_date date NOT NULL,
    screen_time_minutes integer,
    pickup_count integer,
    sleep_minutes integer,
    step_count integer,
    active_minutes integer,
    resting_heart_rate double precision,
    raw_payload json,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    app_usage jsonb DEFAULT '[]'::jsonb NOT NULL,
    weather jsonb DEFAULT '{}'::jsonb NOT NULL,
    clothing_guide text,
    weather_updated_at timestamp with time zone,
    clothing_guide_generated_at timestamp with time zone,
    collected_at timestamp with time zone,
    device_timezone character varying(64)
);


--
-- Name: diary; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.diary (
    id uuid NOT NULL,
    title character varying(255),
    content text NOT NULL,
    mood character varying(50),
    mood_score double precision,
    embedding public.vector(1024),
    tags json,
    date timestamp with time zone,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    entry_type character varying(20) DEFAULT 'daily'::character varying,
    period_start timestamp with time zone,
    period_end timestamp with time zone,
    locked boolean DEFAULT false,
    embedding_model character varying(100)
);


--
-- Name: diary_generation_tasks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.diary_generation_tasks (
    id uuid NOT NULL,
    client_key character varying(255) NOT NULL,
    entry_type character varying(20) NOT NULL,
    "offset" integer DEFAULT 0 NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    entry json,
    error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone
);


--
-- Name: diary_material_cache; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.diary_material_cache (
    cache_key text NOT NULL,
    entry_type text NOT NULL,
    conversation_id uuid,
    period_start timestamp with time zone NOT NULL,
    period_end timestamp with time zone NOT NULL,
    message_count integer DEFAULT 0 NOT NULL,
    raw_chars integer DEFAULT 0 NOT NULL,
    material text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL
);


--
-- Name: draft_attachments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.draft_attachments (
    id uuid NOT NULL,
    draft_session_id uuid NOT NULL,
    filename character varying(255) NOT NULL,
    file_type character varying(50),
    content_text text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    image_path character varying(255)
);


--
-- Name: email_verifications; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.email_verifications (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    token_hash character varying(64) NOT NULL,
    purpose character varying(50) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: login_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.login_attempts (
    id uuid NOT NULL,
    email character varying(255) NOT NULL,
    ip character varying(100),
    success boolean DEFAULT false NOT NULL,
    attempted_at timestamp with time zone DEFAULT now()
);


--
-- Name: memories; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.memories (
    id uuid NOT NULL,
    content text NOT NULL,
    summary text,
    embedding public.vector(1024),
    category character varying(50),
    tags json,
    source_conversation_id uuid,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    heat double precision DEFAULT 1.0,
    locked boolean DEFAULT false,
    project_id uuid,
    mood_score double precision DEFAULT 0.5,
    source character varying(50) DEFAULT 'chat'::character varying,
    source_id character varying(255),
    valence double precision DEFAULT 0.5,
    arousal double precision DEFAULT 0.3,
    activation_count integer DEFAULT 0,
    last_active timestamp with time zone,
    content_updated_at timestamp with time zone,
    archived boolean DEFAULT false NOT NULL,
    archived_at timestamp with time zone,
    archive_reason character varying(80),
    embedding_model character varying(100)
);


--
-- Name: memory_consolidation_retries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.memory_consolidation_retries (
    scope_key text NOT NULL,
    project_id uuid,
    attempts integer DEFAULT 0 NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    next_retry_at timestamp with time zone,
    last_error text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: memory_sources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.memory_sources (
    id uuid NOT NULL,
    memory_id uuid NOT NULL,
    conversation_id uuid,
    source_message_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    source_type text DEFAULT 'chat'::text NOT NULL,
    quote text DEFAULT ''::text NOT NULL,
    context_before text DEFAULT ''::text NOT NULL,
    context_after text DEFAULT ''::text NOT NULL,
    context_text text DEFAULT ''::text NOT NULL,
    conversation_summary text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    derived_from_memory_id uuid,
    derived_from_memory_content text DEFAULT ''::text NOT NULL,
    anchor_message_id uuid,
    assistant_message_id uuid,
    capture_status text DEFAULT 'complete'::text NOT NULL,
    capture_error text DEFAULT ''::text NOT NULL,
    conversation_title text,
    embedding public.vector(1024),
    embedding_model character varying(100)
);


--
-- Name: messages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.messages (
    id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    role character varying(20) NOT NULL,
    content text NOT NULL,
    token_count integer,
    meta json,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: moment_comments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.moment_comments (
    id uuid NOT NULL,
    moment_id uuid NOT NULL,
    role character varying(30),
    author character varying(100),
    content text NOT NULL,
    meta json,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: moments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.moments (
    id uuid NOT NULL,
    content text NOT NULL,
    mood character varying(50),
    mood_score double precision,
    source_type character varying(50),
    source_id character varying(255),
    visibility character varying(30),
    meta json,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    sources_used jsonb DEFAULT '[]'::jsonb,
    assistant_liked_at timestamp with time zone,
    user_liked_at timestamp with time zone,
    scope character varying(30) DEFAULT 'daily'::character varying,
    project_id uuid,
    archived boolean DEFAULT false NOT NULL,
    archived_at timestamp with time zone,
    archive_reason character varying(80),
    locked boolean DEFAULT false NOT NULL,
    locked_at timestamp with time zone,
    embedding public.vector(1024),
    embedding_model character varying(100)
);


--
-- Name: project_file_chunks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.project_file_chunks (
    id uuid NOT NULL,
    file_id uuid NOT NULL,
    chunk_index integer NOT NULL,
    content text NOT NULL,
    embedding public.vector(1024),
    created_at timestamp with time zone DEFAULT now(),
    embedding_model character varying(100)
);


--
-- Name: project_file_chunks_backup_20260515_162831; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.project_file_chunks_backup_20260515_162831 (
    id uuid,
    file_id uuid,
    chunk_index integer,
    content text,
    embedding public.vector(1024),
    created_at timestamp with time zone
);


--
-- Name: project_files; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.project_files (
    id uuid NOT NULL,
    project_id uuid NOT NULL,
    conversation_id uuid,
    filename character varying(255) NOT NULL,
    file_type character varying(50),
    content_text text NOT NULL,
    summary text,
    is_pinned boolean DEFAULT false,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: projects; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.projects (
    id uuid NOT NULL,
    name character varying(255) NOT NULL,
    description text,
    system_prompt text,
    color character varying(20),
    icon character varying(50),
    meta json,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: push_subscriptions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.push_subscriptions (
    id uuid NOT NULL,
    endpoint text NOT NULL,
    p256dh character varying(512) NOT NULL,
    auth character varying(256) NOT NULL,
    user_agent character varying(512),
    created_at timestamp with time zone NOT NULL
);


--
-- Name: sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sessions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    token_hash character varying(64) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    last_used_at timestamp with time zone,
    user_agent text,
    ip character varying(100)
);


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    email character varying(255) NOT NULL,
    password_hash text NOT NULL,
    email_verified_at timestamp with time zone,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: annotation_comments annotation_comments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.annotation_comments
    ADD CONSTRAINT annotation_comments_pkey PRIMARY KEY (id);


--
-- Name: annotations annotations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.annotations
    ADD CONSTRAINT annotations_pkey PRIMARY KEY (id);


--
-- Name: app_settings app_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.app_settings
    ADD CONSTRAINT app_settings_pkey PRIMARY KEY (key);


--
-- Name: artifact_versions artifact_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifact_versions
    ADD CONSTRAINT artifact_versions_pkey PRIMARY KEY (id);


--
-- Name: artifacts artifacts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_pkey PRIMARY KEY (id);


--
-- Name: book_chapters book_chapters_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.book_chapters
    ADD CONSTRAINT book_chapters_pkey PRIMARY KEY (id);


--
-- Name: books books_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.books
    ADD CONSTRAINT books_pkey PRIMARY KEY (id);


--
-- Name: conversation_attachments conversation_attachments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.conversation_attachments
    ADD CONSTRAINT conversation_attachments_pkey PRIMARY KEY (id);


--
-- Name: conversation_file_links conversation_file_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.conversation_file_links
    ADD CONSTRAINT conversation_file_links_pkey PRIMARY KEY (id);


--
-- Name: conversations conversations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_pkey PRIMARY KEY (id);


--
-- Name: daily_signals daily_signals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_signals
    ADD CONSTRAINT daily_signals_pkey PRIMARY KEY (id);


--
-- Name: diary_generation_tasks diary_generation_tasks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.diary_generation_tasks
    ADD CONSTRAINT diary_generation_tasks_pkey PRIMARY KEY (id);


--
-- Name: diary_material_cache diary_material_cache_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.diary_material_cache
    ADD CONSTRAINT diary_material_cache_pkey PRIMARY KEY (cache_key);


--
-- Name: diary diary_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.diary
    ADD CONSTRAINT diary_pkey PRIMARY KEY (id);


--
-- Name: draft_attachments draft_attachments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.draft_attachments
    ADD CONSTRAINT draft_attachments_pkey PRIMARY KEY (id);


--
-- Name: email_verifications email_verifications_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.email_verifications
    ADD CONSTRAINT email_verifications_pkey PRIMARY KEY (id);


--
-- Name: email_verifications email_verifications_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.email_verifications
    ADD CONSTRAINT email_verifications_token_hash_key UNIQUE (token_hash);


--
-- Name: login_attempts login_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.login_attempts
    ADD CONSTRAINT login_attempts_pkey PRIMARY KEY (id);


--
-- Name: memories memories_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memories
    ADD CONSTRAINT memories_pkey PRIMARY KEY (id);


--
-- Name: memory_consolidation_retries memory_consolidation_retries_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memory_consolidation_retries
    ADD CONSTRAINT memory_consolidation_retries_pkey PRIMARY KEY (scope_key);


--
-- Name: memory_sources memory_sources_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memory_sources
    ADD CONSTRAINT memory_sources_pkey PRIMARY KEY (id);


--
-- Name: messages messages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.messages
    ADD CONSTRAINT messages_pkey PRIMARY KEY (id);


--
-- Name: moment_comments moment_comments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.moment_comments
    ADD CONSTRAINT moment_comments_pkey PRIMARY KEY (id);


--
-- Name: moments moments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.moments
    ADD CONSTRAINT moments_pkey PRIMARY KEY (id);


--
-- Name: project_file_chunks project_file_chunks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.project_file_chunks
    ADD CONSTRAINT project_file_chunks_pkey PRIMARY KEY (id);


--
-- Name: project_files project_files_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.project_files
    ADD CONSTRAINT project_files_pkey PRIMARY KEY (id);


--
-- Name: projects projects_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.projects
    ADD CONSTRAINT projects_pkey PRIMARY KEY (id);


--
-- Name: push_subscriptions push_subscriptions_endpoint_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.push_subscriptions
    ADD CONSTRAINT push_subscriptions_endpoint_key UNIQUE (endpoint);


--
-- Name: push_subscriptions push_subscriptions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.push_subscriptions
    ADD CONSTRAINT push_subscriptions_pkey PRIMARY KEY (id);


--
-- Name: sessions sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sessions
    ADD CONSTRAINT sessions_pkey PRIMARY KEY (id);


--
-- Name: sessions sessions_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sessions
    ADD CONSTRAINT sessions_token_hash_key UNIQUE (token_hash);


--
-- Name: book_chapters uq_book_chapters_book_chapter; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.book_chapters
    ADD CONSTRAINT uq_book_chapters_book_chapter UNIQUE (book_id, chapter_index);


--
-- Name: daily_signals uq_daily_signals_signal_date; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_signals
    ADD CONSTRAINT uq_daily_signals_signal_date UNIQUE (signal_date);


--
-- Name: users users_email_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: idx_diary_material_cache_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_diary_material_cache_expires_at ON public.diary_material_cache USING btree (expires_at);


--
-- Name: ix_annotation_comments_annotation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_annotation_comments_annotation_id ON public.annotation_comments USING btree (annotation_id);


--
-- Name: ix_annotation_comments_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_annotation_comments_created_at ON public.annotation_comments USING btree (created_at);


--
-- Name: ix_annotations_book_chapter; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_annotations_book_chapter ON public.annotations USING btree (book_id, chapter_index);


--
-- Name: ix_annotations_book_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_annotations_book_id ON public.annotations USING btree (book_id);


--
-- Name: ix_annotations_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_annotations_source ON public.annotations USING btree (source);


--
-- Name: ix_artifact_versions_artifact_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifact_versions_artifact_id ON public.artifact_versions USING btree (artifact_id);


--
-- Name: ix_artifact_versions_artifact_version; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_artifact_versions_artifact_version ON public.artifact_versions USING btree (artifact_id, version);


--
-- Name: ix_artifacts_conversation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_conversation_id ON public.artifacts USING btree (conversation_id);


--
-- Name: ix_artifacts_updated_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_updated_at ON public.artifacts USING btree (updated_at);


--
-- Name: ix_book_chapters_book_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_book_chapters_book_id ON public.book_chapters USING btree (book_id);


--
-- Name: ix_books_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_books_created_at ON public.books USING btree (created_at);


--
-- Name: ix_conversation_attachments_conversation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_conversation_attachments_conversation_id ON public.conversation_attachments USING btree (conversation_id);


--
-- Name: ix_conversation_file_links_conversation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_conversation_file_links_conversation_id ON public.conversation_file_links USING btree (conversation_id);


--
-- Name: ix_conversation_file_links_file_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_conversation_file_links_file_id ON public.conversation_file_links USING btree (file_id);


--
-- Name: ix_conversations_archived; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_conversations_archived ON public.conversations USING btree (archived);


--
-- Name: ix_conversations_pinned; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_conversations_pinned ON public.conversations USING btree (pinned);


--
-- Name: ix_daily_signals_signal_date; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_daily_signals_signal_date ON public.daily_signals USING btree (signal_date);


--
-- Name: ix_diary_entry_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_diary_entry_type ON public.diary USING btree (entry_type);


--
-- Name: ix_diary_generation_tasks_client_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_diary_generation_tasks_client_key ON public.diary_generation_tasks USING btree (client_key);


--
-- Name: ix_diary_generation_tasks_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_diary_generation_tasks_created_at ON public.diary_generation_tasks USING btree (created_at);


--
-- Name: ix_diary_generation_tasks_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_diary_generation_tasks_status ON public.diary_generation_tasks USING btree (status);


--
-- Name: ix_diary_locked; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_diary_locked ON public.diary USING btree (locked);


--
-- Name: ix_diary_period_start; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_diary_period_start ON public.diary USING btree (period_start);


--
-- Name: ix_draft_attachments_draft_session_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_draft_attachments_draft_session_id ON public.draft_attachments USING btree (draft_session_id);


--
-- Name: ix_email_verifications_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_verifications_expires_at ON public.email_verifications USING btree (expires_at);


--
-- Name: ix_email_verifications_token_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_verifications_token_hash ON public.email_verifications USING btree (token_hash);


--
-- Name: ix_email_verifications_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_email_verifications_user_id ON public.email_verifications USING btree (user_id);


--
-- Name: ix_login_attempts_attempted_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_login_attempts_attempted_at ON public.login_attempts USING btree (attempted_at);


--
-- Name: ix_login_attempts_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_login_attempts_email ON public.login_attempts USING btree (email);


--
-- Name: ix_login_attempts_ip; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_login_attempts_ip ON public.login_attempts USING btree (ip);


--
-- Name: ix_memories_archived; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memories_archived ON public.memories USING btree (archived);


--
-- Name: ix_memories_category; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memories_category ON public.memories USING btree (category);


--
-- Name: ix_memories_heat; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memories_heat ON public.memories USING btree (heat);


--
-- Name: ix_memories_last_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memories_last_active ON public.memories USING btree (last_active);


--
-- Name: ix_memories_locked; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memories_locked ON public.memories USING btree (locked);


--
-- Name: ix_memories_project_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memories_project_id ON public.memories USING btree (project_id);


--
-- Name: ix_memories_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memories_source ON public.memories USING btree (source);


--
-- Name: ix_memory_consolidation_retries_due; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memory_consolidation_retries_due ON public.memory_consolidation_retries USING btree (status, next_retry_at);


--
-- Name: ix_memory_sources_conversation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memory_sources_conversation_id ON public.memory_sources USING btree (conversation_id);


--
-- Name: ix_memory_sources_derived_from_memory_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memory_sources_derived_from_memory_id ON public.memory_sources USING btree (derived_from_memory_id);


--
-- Name: ix_memory_sources_memory_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memory_sources_memory_id ON public.memory_sources USING btree (memory_id);


--
-- Name: ix_memory_sources_pending_capture; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_memory_sources_pending_capture ON public.memory_sources USING btree (conversation_id, anchor_message_id) WHERE (capture_status = 'pending_assistant'::text);


--
-- Name: ix_moment_comments_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moment_comments_created_at ON public.moment_comments USING btree (created_at);


--
-- Name: ix_moment_comments_moment_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moment_comments_moment_id ON public.moment_comments USING btree (moment_id);


--
-- Name: ix_moments_archived; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moments_archived ON public.moments USING btree (archived);


--
-- Name: ix_moments_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moments_created_at ON public.moments USING btree (created_at);


--
-- Name: ix_moments_locked; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moments_locked ON public.moments USING btree (locked);


--
-- Name: ix_moments_project_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moments_project_id ON public.moments USING btree (project_id);


--
-- Name: ix_moments_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moments_scope ON public.moments USING btree (scope);


--
-- Name: ix_moments_source_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moments_source_type ON public.moments USING btree (source_type);


--
-- Name: ix_moments_visibility; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_moments_visibility ON public.moments USING btree (visibility);


--
-- Name: ix_project_file_chunks_file_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_project_file_chunks_file_id ON public.project_file_chunks USING btree (file_id);


--
-- Name: ix_project_files_is_pinned; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_project_files_is_pinned ON public.project_files USING btree (is_pinned);


--
-- Name: ix_project_files_project_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_project_files_project_id ON public.project_files USING btree (project_id);


--
-- Name: ix_sessions_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sessions_expires_at ON public.sessions USING btree (expires_at);


--
-- Name: ix_sessions_token_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sessions_token_hash ON public.sessions USING btree (token_hash);


--
-- Name: ix_sessions_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sessions_user_id ON public.sessions USING btree (user_id);


--
-- Name: ix_users_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_email ON public.users USING btree (email);


--
-- Name: annotation_comments annotation_comments_annotation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.annotation_comments
    ADD CONSTRAINT annotation_comments_annotation_id_fkey FOREIGN KEY (annotation_id) REFERENCES public.annotations(id) ON DELETE CASCADE;


--
-- Name: annotations annotations_book_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.annotations
    ADD CONSTRAINT annotations_book_id_fkey FOREIGN KEY (book_id) REFERENCES public.books(id) ON DELETE CASCADE;


--
-- Name: artifact_versions artifact_versions_artifact_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifact_versions
    ADD CONSTRAINT artifact_versions_artifact_id_fkey FOREIGN KEY (artifact_id) REFERENCES public.artifacts(id) ON DELETE CASCADE;


--
-- Name: artifacts artifacts_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;


--
-- Name: book_chapters book_chapters_book_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.book_chapters
    ADD CONSTRAINT book_chapters_book_id_fkey FOREIGN KEY (book_id) REFERENCES public.books(id) ON DELETE CASCADE;


--
-- Name: conversation_attachments conversation_attachments_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.conversation_attachments
    ADD CONSTRAINT conversation_attachments_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;


--
-- Name: conversation_file_links conversation_file_links_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.conversation_file_links
    ADD CONSTRAINT conversation_file_links_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;


--
-- Name: conversation_file_links conversation_file_links_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.conversation_file_links
    ADD CONSTRAINT conversation_file_links_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.project_files(id) ON DELETE CASCADE;


--
-- Name: conversations conversations_project_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_project_id_fkey FOREIGN KEY (project_id) REFERENCES public.projects(id) ON DELETE SET NULL;


--
-- Name: email_verifications email_verifications_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.email_verifications
    ADD CONSTRAINT email_verifications_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: memory_consolidation_retries memory_consolidation_retries_project_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memory_consolidation_retries
    ADD CONSTRAINT memory_consolidation_retries_project_id_fkey FOREIGN KEY (project_id) REFERENCES public.projects(id) ON DELETE CASCADE;


--
-- Name: memory_sources memory_sources_anchor_message_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memory_sources
    ADD CONSTRAINT memory_sources_anchor_message_id_fkey FOREIGN KEY (anchor_message_id) REFERENCES public.messages(id) ON DELETE SET NULL;


--
-- Name: memory_sources memory_sources_assistant_message_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memory_sources
    ADD CONSTRAINT memory_sources_assistant_message_id_fkey FOREIGN KEY (assistant_message_id) REFERENCES public.messages(id) ON DELETE SET NULL;


--
-- Name: memory_sources memory_sources_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memory_sources
    ADD CONSTRAINT memory_sources_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE SET NULL;


--
-- Name: memory_sources memory_sources_memory_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.memory_sources
    ADD CONSTRAINT memory_sources_memory_id_fkey FOREIGN KEY (memory_id) REFERENCES public.memories(id) ON DELETE CASCADE;


--
-- Name: messages messages_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.messages
    ADD CONSTRAINT messages_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE CASCADE;


--
-- Name: moment_comments moment_comments_moment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.moment_comments
    ADD CONSTRAINT moment_comments_moment_id_fkey FOREIGN KEY (moment_id) REFERENCES public.moments(id) ON DELETE CASCADE;


--
-- Name: moments moments_project_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.moments
    ADD CONSTRAINT moments_project_id_fkey FOREIGN KEY (project_id) REFERENCES public.projects(id) ON DELETE SET NULL;


--
-- Name: project_file_chunks project_file_chunks_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.project_file_chunks
    ADD CONSTRAINT project_file_chunks_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.project_files(id) ON DELETE CASCADE;


--
-- Name: project_files project_files_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.project_files
    ADD CONSTRAINT project_files_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.conversations(id) ON DELETE SET NULL;


--
-- Name: project_files project_files_project_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.project_files
    ADD CONSTRAINT project_files_project_id_fkey FOREIGN KEY (project_id) REFERENCES public.projects(id) ON DELETE CASCADE;


--
-- Name: sessions sessions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sessions
    ADD CONSTRAINT sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

\unrestrict upVhzqGgG5VeWqcpYVGSK55fLiTq3lCXcjc9Y5uetuP9BIJfDekWLW9z3z7nxeM

