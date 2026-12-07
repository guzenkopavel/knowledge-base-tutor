-- Schema generated from Payload 3.94.2 collections; apply through the service migrator.
CREATE SCHEMA agent_payload;



CREATE TYPE agent_payload.enum_persona_cards_visibility AS ENUM (
    'tenant',
    'private'
);





CREATE TABLE agent_payload.payload_kv (
    id integer NOT NULL,
    key character varying NOT NULL,
    data jsonb NOT NULL
);



CREATE SEQUENCE agent_payload.payload_kv_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.payload_kv_id_seq OWNED BY agent_payload.payload_kv.id;



CREATE TABLE agent_payload.payload_locked_documents (
    id integer NOT NULL,
    global_slug character varying,
    updated_at timestamp(3) with time zone DEFAULT now() NOT NULL,
    created_at timestamp(3) with time zone DEFAULT now() NOT NULL
);



CREATE SEQUENCE agent_payload.payload_locked_documents_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.payload_locked_documents_id_seq OWNED BY agent_payload.payload_locked_documents.id;



CREATE TABLE agent_payload.payload_locked_documents_rels (
    id integer NOT NULL,
    "order" integer,
    parent_id integer NOT NULL,
    path character varying NOT NULL,
    persona_cards_id integer,
    persona_variants_id integer,
    users_id integer
);



CREATE SEQUENCE agent_payload.payload_locked_documents_rels_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.payload_locked_documents_rels_id_seq OWNED BY agent_payload.payload_locked_documents_rels.id;



CREATE TABLE agent_payload.payload_migrations (
    id integer NOT NULL,
    name character varying,
    batch numeric,
    updated_at timestamp(3) with time zone DEFAULT now() NOT NULL,
    created_at timestamp(3) with time zone DEFAULT now() NOT NULL
);



CREATE SEQUENCE agent_payload.payload_migrations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.payload_migrations_id_seq OWNED BY agent_payload.payload_migrations.id;



CREATE TABLE agent_payload.payload_preferences (
    id integer NOT NULL,
    key character varying,
    value jsonb,
    updated_at timestamp(3) with time zone DEFAULT now() NOT NULL,
    created_at timestamp(3) with time zone DEFAULT now() NOT NULL
);



CREATE SEQUENCE agent_payload.payload_preferences_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.payload_preferences_id_seq OWNED BY agent_payload.payload_preferences.id;



CREATE TABLE agent_payload.payload_preferences_rels (
    id integer NOT NULL,
    "order" integer,
    parent_id integer NOT NULL,
    path character varying NOT NULL,
    users_id integer
);



CREATE SEQUENCE agent_payload.payload_preferences_rels_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.payload_preferences_rels_id_seq OWNED BY agent_payload.payload_preferences_rels.id;



CREATE TABLE agent_payload.persona_cards (
    id integer NOT NULL,
    app character varying NOT NULL,
    tenant character varying NOT NULL,
    persona character varying NOT NULL,
    author character varying NOT NULL,
    visibility agent_payload.enum_persona_cards_visibility NOT NULL,
    revision numeric NOT NULL,
    card jsonb NOT NULL,
    updated_at timestamp(3) with time zone DEFAULT now() NOT NULL,
    created_at timestamp(3) with time zone DEFAULT now() NOT NULL
);



CREATE SEQUENCE agent_payload.persona_cards_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.persona_cards_id_seq OWNED BY agent_payload.persona_cards.id;



CREATE TABLE agent_payload.persona_variants (
    id integer NOT NULL,
    app character varying NOT NULL,
    tenant character varying NOT NULL,
    persona character varying NOT NULL,
    owner character varying NOT NULL,
    variant character varying NOT NULL,
    revision numeric NOT NULL,
    base_revision numeric NOT NULL,
    overrides jsonb NOT NULL,
    updated_at timestamp(3) with time zone DEFAULT now() NOT NULL,
    created_at timestamp(3) with time zone DEFAULT now() NOT NULL
);



CREATE SEQUENCE agent_payload.persona_variants_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.persona_variants_id_seq OWNED BY agent_payload.persona_variants.id;



CREATE TABLE agent_payload.users (
    id integer NOT NULL,
    updated_at timestamp(3) with time zone DEFAULT now() NOT NULL,
    created_at timestamp(3) with time zone DEFAULT now() NOT NULL,
    email character varying NOT NULL,
    reset_password_token character varying,
    reset_password_expiration timestamp(3) with time zone,
    salt character varying,
    hash character varying,
    reset_password_requested_at timestamp(3) with time zone,
    login_attempts numeric DEFAULT 0,
    lock_until timestamp(3) with time zone
);



CREATE SEQUENCE agent_payload.users_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE agent_payload.users_id_seq OWNED BY agent_payload.users.id;



CREATE TABLE agent_payload.users_sessions (
    _order integer NOT NULL,
    _parent_id integer NOT NULL,
    id character varying NOT NULL,
    created_at timestamp(3) with time zone,
    expires_at timestamp(3) with time zone NOT NULL
);



ALTER TABLE ONLY agent_payload.payload_kv ALTER COLUMN id SET DEFAULT nextval('agent_payload.payload_kv_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.payload_locked_documents ALTER COLUMN id SET DEFAULT nextval('agent_payload.payload_locked_documents_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.payload_locked_documents_rels ALTER COLUMN id SET DEFAULT nextval('agent_payload.payload_locked_documents_rels_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.payload_migrations ALTER COLUMN id SET DEFAULT nextval('agent_payload.payload_migrations_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.payload_preferences ALTER COLUMN id SET DEFAULT nextval('agent_payload.payload_preferences_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.payload_preferences_rels ALTER COLUMN id SET DEFAULT nextval('agent_payload.payload_preferences_rels_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.persona_cards ALTER COLUMN id SET DEFAULT nextval('agent_payload.persona_cards_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.persona_variants ALTER COLUMN id SET DEFAULT nextval('agent_payload.persona_variants_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.users ALTER COLUMN id SET DEFAULT nextval('agent_payload.users_id_seq'::regclass);



ALTER TABLE ONLY agent_payload.payload_kv
    ADD CONSTRAINT payload_kv_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.payload_locked_documents
    ADD CONSTRAINT payload_locked_documents_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.payload_locked_documents_rels
    ADD CONSTRAINT payload_locked_documents_rels_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.payload_migrations
    ADD CONSTRAINT payload_migrations_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.payload_preferences
    ADD CONSTRAINT payload_preferences_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.payload_preferences_rels
    ADD CONSTRAINT payload_preferences_rels_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.persona_cards
    ADD CONSTRAINT persona_cards_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.persona_variants
    ADD CONSTRAINT persona_variants_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);



ALTER TABLE ONLY agent_payload.users_sessions
    ADD CONSTRAINT users_sessions_pkey PRIMARY KEY (id);



CREATE UNIQUE INDEX app_tenant_persona_owner_variant_revision_idx ON agent_payload.persona_variants USING btree (app, tenant, persona, owner, variant, revision);



CREATE UNIQUE INDEX app_tenant_persona_revision_idx ON agent_payload.persona_cards USING btree (app, tenant, persona, revision);



CREATE UNIQUE INDEX payload_kv_key_idx ON agent_payload.payload_kv USING btree (key);



CREATE INDEX payload_locked_documents_created_at_idx ON agent_payload.payload_locked_documents USING btree (created_at);



CREATE INDEX payload_locked_documents_global_slug_idx ON agent_payload.payload_locked_documents USING btree (global_slug);



CREATE INDEX payload_locked_documents_rels_order_idx ON agent_payload.payload_locked_documents_rels USING btree ("order");



CREATE INDEX payload_locked_documents_rels_parent_idx ON agent_payload.payload_locked_documents_rels USING btree (parent_id);



CREATE INDEX payload_locked_documents_rels_path_idx ON agent_payload.payload_locked_documents_rels USING btree (path);



CREATE INDEX payload_locked_documents_rels_persona_cards_id_idx ON agent_payload.payload_locked_documents_rels USING btree (persona_cards_id);



CREATE INDEX payload_locked_documents_rels_persona_variants_id_idx ON agent_payload.payload_locked_documents_rels USING btree (persona_variants_id);



CREATE INDEX payload_locked_documents_rels_users_id_idx ON agent_payload.payload_locked_documents_rels USING btree (users_id);



CREATE INDEX payload_locked_documents_updated_at_idx ON agent_payload.payload_locked_documents USING btree (updated_at);



CREATE INDEX payload_migrations_created_at_idx ON agent_payload.payload_migrations USING btree (created_at);



CREATE INDEX payload_migrations_updated_at_idx ON agent_payload.payload_migrations USING btree (updated_at);



CREATE INDEX payload_preferences_created_at_idx ON agent_payload.payload_preferences USING btree (created_at);



CREATE INDEX payload_preferences_key_idx ON agent_payload.payload_preferences USING btree (key);



CREATE INDEX payload_preferences_rels_order_idx ON agent_payload.payload_preferences_rels USING btree ("order");



CREATE INDEX payload_preferences_rels_parent_idx ON agent_payload.payload_preferences_rels USING btree (parent_id);



CREATE INDEX payload_preferences_rels_path_idx ON agent_payload.payload_preferences_rels USING btree (path);



CREATE INDEX payload_preferences_rels_users_id_idx ON agent_payload.payload_preferences_rels USING btree (users_id);



CREATE INDEX payload_preferences_updated_at_idx ON agent_payload.payload_preferences USING btree (updated_at);



CREATE INDEX persona_cards_created_at_idx ON agent_payload.persona_cards USING btree (created_at);



CREATE INDEX persona_cards_updated_at_idx ON agent_payload.persona_cards USING btree (updated_at);



CREATE INDEX persona_variants_created_at_idx ON agent_payload.persona_variants USING btree (created_at);



CREATE INDEX persona_variants_updated_at_idx ON agent_payload.persona_variants USING btree (updated_at);



CREATE INDEX users_created_at_idx ON agent_payload.users USING btree (created_at);



CREATE UNIQUE INDEX users_email_idx ON agent_payload.users USING btree (email);



CREATE INDEX users_sessions_order_idx ON agent_payload.users_sessions USING btree (_order);



CREATE INDEX users_sessions_parent_id_idx ON agent_payload.users_sessions USING btree (_parent_id);



CREATE INDEX users_updated_at_idx ON agent_payload.users USING btree (updated_at);



ALTER TABLE ONLY agent_payload.payload_locked_documents_rels
    ADD CONSTRAINT payload_locked_documents_rels_parent_fk FOREIGN KEY (parent_id) REFERENCES agent_payload.payload_locked_documents(id) ON DELETE CASCADE;



ALTER TABLE ONLY agent_payload.payload_locked_documents_rels
    ADD CONSTRAINT payload_locked_documents_rels_persona_cards_fk FOREIGN KEY (persona_cards_id) REFERENCES agent_payload.persona_cards(id) ON DELETE CASCADE;



ALTER TABLE ONLY agent_payload.payload_locked_documents_rels
    ADD CONSTRAINT payload_locked_documents_rels_persona_variants_fk FOREIGN KEY (persona_variants_id) REFERENCES agent_payload.persona_variants(id) ON DELETE CASCADE;



ALTER TABLE ONLY agent_payload.payload_locked_documents_rels
    ADD CONSTRAINT payload_locked_documents_rels_users_fk FOREIGN KEY (users_id) REFERENCES agent_payload.users(id) ON DELETE CASCADE;



ALTER TABLE ONLY agent_payload.payload_preferences_rels
    ADD CONSTRAINT payload_preferences_rels_parent_fk FOREIGN KEY (parent_id) REFERENCES agent_payload.payload_preferences(id) ON DELETE CASCADE;



ALTER TABLE ONLY agent_payload.payload_preferences_rels
    ADD CONSTRAINT payload_preferences_rels_users_fk FOREIGN KEY (users_id) REFERENCES agent_payload.users(id) ON DELETE CASCADE;



ALTER TABLE ONLY agent_payload.users_sessions
    ADD CONSTRAINT users_sessions_parent_id_fk FOREIGN KEY (_parent_id) REFERENCES agent_payload.users(id) ON DELETE CASCADE;
