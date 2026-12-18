"""初始迁移：pgvector 扩展、字典数据与全部业务表（P3-01）。

依据《数据库设计》v1.5（含 2026-12-18 T-11 日期口径修订：market_seed_data 约束为 data_deadline <= collected_at）
第 2 章 DDL 与第 8.1 节迁移规则，按外键依赖顺序组装，
不使用 autogenerate（扩展、触发器函数、部分索引与复合约束无法可靠自动识别）。
当前迁移不创建 IVFFlat 索引（设计 8.1 节）；降级会删除全部表，执行前必须备份。
"""

# ruff: noqa: E501 —— 迁移内 SQL 按设计文档原文保留换行与长度
from __future__ import annotations

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    """CREATE EXTENSION IF NOT EXISTS vector""",
    """CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql""",
    """CREATE TABLE craft_types (
    code        VARCHAR(50) PRIMARY KEY,
    name_zh     VARCHAR(50) NOT NULL,
    name_en     VARCHAR(50) NOT NULL,
    sort_order  INTEGER     NOT NULL DEFAULT 0 CHECK (sort_order >= 0),
    is_active   BOOLEAN     NOT NULL DEFAULT TRUE
)""",
    """CREATE TABLE craft_sub_types (
    code        VARCHAR(50) PRIMARY KEY,
    craft_code  VARCHAR(50) NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    name_zh     VARCHAR(50) NOT NULL,
    name_en     VARCHAR(50) NOT NULL,
    description TEXT,
    features    TEXT,
    sort_order  INTEGER     NOT NULL DEFAULT 0 CHECK (sort_order >= 0),
    is_active   BOOLEAN     NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_craft_sub_types_code_craft UNIQUE (code, craft_code)
)""",
    """CREATE INDEX idx_craft_sub_types_craft
    ON craft_sub_types(craft_code, sort_order)""",
    """CREATE TABLE style_tags (
    code        VARCHAR(50) PRIMARY KEY,
    craft_code  VARCHAR(50) NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    name_zh     VARCHAR(50) NOT NULL,
    name_en     VARCHAR(50) NOT NULL,
    description TEXT,
    sort_order  INTEGER     NOT NULL DEFAULT 0 CHECK (sort_order >= 0),
    is_active   BOOLEAN     NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_style_tags_code_craft UNIQUE (code, craft_code)
)""",
    """CREATE INDEX idx_style_tags_craft
    ON style_tags(craft_code, sort_order)""",
    """INSERT INTO craft_types (code, name_zh, name_en, sort_order) VALUES
('ceramic', '陶瓷', 'Ceramic', 1),
('embroidery', '刺绣', 'Embroidery', 2),
('general', '综合与通识', 'General', 3)
ON CONFLICT (code) DO NOTHING""",
    """INSERT INTO craft_sub_types (code, craft_code, name_zh, name_en, sort_order) VALUES
('blue_and_white', 'ceramic', '青花瓷', 'Blue and White', 1),
('famille_rose', 'ceramic', '粉彩瓷', 'Famille Rose', 2),
('underglaze_red', 'ceramic', '釉里红', 'Underglaze Red', 3),
('ru_ware', 'ceramic', '汝窑瓷', 'Ru Ware', 4),
('ge_ware', 'ceramic', '哥窑瓷', 'Ge Ware', 5),
('ding_ware', 'ceramic', '定窑瓷', 'Ding Ware', 6),
('su_xiu', 'embroidery', '苏绣', 'Su Xiu', 1),
('xiang_xiu', 'embroidery', '湘绣', 'Xiang Xiu', 2),
('shu_xiu', 'embroidery', '蜀绣', 'Shu Xiu', 3),
('yue_xiu', 'embroidery', '粤绣', 'Yue Xiu', 4)
ON CONFLICT (code) DO NOTHING""",
    """INSERT INTO style_tags (code, craft_code, name_zh, name_en, sort_order) VALUES
('traditional_pattern', 'ceramic', '传统纹样', 'Traditional Pattern', 1),
('modern_minimalist', 'ceramic', '现代简约', 'Modern Minimalist', 2),
('antique_replica', 'ceramic', '仿古复原', 'Antique Replica', 3),
('artistic_innovation', 'ceramic', '艺术创新', 'Artistic Innovation', 4),
('functional_ware', 'ceramic', '实用器皿', 'Functional Ware', 5),
('realistic_delicate', 'embroidery', '写实细腻', 'Realistic Delicate', 1),
('freehand_abstract', 'embroidery', '写意抽象', 'Freehand Abstract', 2),
('traditional_theme', 'embroidery', '传统题材', 'Traditional Theme', 3),
('modern_theme', 'embroidery', '现代题材', 'Modern Theme', 4),
('double_sided', 'embroidery', '双面绣', 'Double Sided', 5)
ON CONFLICT (code) DO NOTHING""",
    """CREATE TABLE users (
    id              SERIAL PRIMARY KEY,
    username        VARCHAR(50)  UNIQUE NOT NULL,
    email           VARCHAR(100) UNIQUE,
    phone           VARCHAR(20)  UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    role            VARCHAR(20)  NOT NULL DEFAULT 'buyer'
                    CHECK (role IN ('admin', 'inheritor', 'buyer')),
    avatar_url      VARCHAR(500),
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    is_verified     BOOLEAN      NOT NULL DEFAULT FALSE,
    token_version   INTEGER      NOT NULL DEFAULT 0 CHECK (token_version >= 0),
    last_login_at   TIMESTAMPTZ,
    disabled_at     TIMESTAMPTZ,
    disable_reason  VARCHAR(500),
    created_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ   NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_users_role_active ON users(role) WHERE is_active = TRUE""",
    """CREATE TRIGGER trg_users_updated_at
BEFORE UPDATE ON users
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE inheritor_profiles (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER      UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    real_name       VARCHAR(50)  NOT NULL,
    craft_types     VARCHAR(50)[] NOT NULL DEFAULT '{}',
    sub_types       VARCHAR(50)[] NOT NULL DEFAULT '{}',
    region          VARCHAR(100),
    bio             TEXT,
    studio_name     VARCHAR(100),
    years_exp       INTEGER      CHECK (years_exp >= 0),
    awards          TEXT[]       NOT NULL DEFAULT '{}',
    cert_status     VARCHAR(20)  NOT NULL DEFAULT 'unverified'
                    CHECK (cert_status IN ('unverified', 'pending', 'verified')),
    is_certified    BOOLEAN      NOT NULL DEFAULT FALSE,
    cert_level      VARCHAR(50)
                    CHECK (cert_level IN ('national', 'provincial', 'municipal', 'county', 'none')),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT ck_inheritor_cert_consistent
        CHECK (is_certified = (cert_status = 'verified'))
)""",
    """CREATE INDEX idx_inheritor_craft ON inheritor_profiles USING GIN(craft_types)""",
    """CREATE INDEX idx_inheritor_sub_type ON inheritor_profiles USING GIN(sub_types)""",
    """CREATE INDEX idx_inheritor_cert_status ON inheritor_profiles(cert_status)
    WHERE cert_status <> 'unverified'""",
    """CREATE OR REPLACE FUNCTION validate_inheritor_crafts()
RETURNS TRIGGER AS $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM unnest(NEW.craft_types) AS requested(code)
        LEFT JOIN craft_types ct ON ct.code = requested.code
        WHERE ct.code IS NULL
    ) THEN
        RAISE EXCEPTION 'craft_types 包含未登记的工艺编码';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM unnest(NEW.sub_types) AS requested(code)
        LEFT JOIN craft_sub_types cst ON cst.code = requested.code
        LEFT JOIN craft_types ct
            ON ct.code = cst.craft_code
           AND ct.code = ANY(NEW.craft_types)
        WHERE cst.code IS NULL OR ct.code IS NULL
    ) THEN
        RAISE EXCEPTION 'sub_types 包含未登记编码，或子类不属于已选工艺';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql""",
    """CREATE TRIGGER trg_inheritor_profiles_validate_crafts
BEFORE INSERT OR UPDATE ON inheritor_profiles
FOR EACH ROW EXECUTE FUNCTION validate_inheritor_crafts()""",
    """CREATE TRIGGER trg_inheritor_profiles_updated_at
BEFORE UPDATE ON inheritor_profiles
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE buyer_profiles (
    id                 SERIAL PRIMARY KEY,
    user_id            INTEGER      UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    company_name       VARCHAR(100),
    buyer_type         VARCHAR(50)  NOT NULL DEFAULT 'other'
                       CHECK (buyer_type IN ('brand', 'platform', 'collector', 'designer', 'other')),
    interested_crafts  VARCHAR(50)[] NOT NULL DEFAULT '{}',
    budget_min         DECIMAL(12,2) CHECK (budget_min >= 0),
    budget_max         DECIMAL(12,2) CHECK (budget_max >= 0),
    bio                TEXT,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT ck_buyer_profiles_budget_range
        CHECK (budget_min IS NULL OR budget_max IS NULL OR budget_max >= budget_min)
)""",
    """CREATE INDEX idx_buyer_interested_crafts ON buyer_profiles USING GIN(interested_crafts)""",
    """CREATE OR REPLACE FUNCTION validate_buyer_interested_crafts()
RETURNS TRIGGER AS $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM unnest(NEW.interested_crafts) AS requested(code)
        LEFT JOIN craft_types ct ON ct.code = requested.code
        WHERE ct.code IS NULL
    ) THEN
        RAISE EXCEPTION 'interested_crafts 包含未登记的工艺编码';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql""",
    """CREATE TRIGGER trg_buyer_profiles_validate_crafts
BEFORE INSERT OR UPDATE ON buyer_profiles
FOR EACH ROW EXECUTE FUNCTION validate_buyer_interested_crafts()""",
    """CREATE TRIGGER trg_buyer_profiles_updated_at
BEFORE UPDATE ON buyer_profiles
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE works (
    id              SERIAL PRIMARY KEY,
    inheritor_id    INTEGER      NOT NULL REFERENCES inheritor_profiles(id) ON DELETE RESTRICT,
    title           VARCHAR(200) NOT NULL,
    description     TEXT,
    craft_type      VARCHAR(50)  NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    sub_type        VARCHAR(50),
    style_tags      VARCHAR(50)[] NOT NULL DEFAULT '{}',
    status          VARCHAR(20)  NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'analyzing', 'analyzed', 'matched', 'published', 'archived')),
    review_status   VARCHAR(20)  NOT NULL DEFAULT 'not_required'
                    CHECK (review_status IN ('not_required', 'pending', 'approved', 'rejected')),
    price_min       DECIMAL(12,2) CHECK (price_min >= 0),
    price_max       DECIMAL(12,2) CHECK (price_max >= 0),
    price           DECIMAL(12,2) CHECK (price >= 0),
    view_count      INTEGER      NOT NULL DEFAULT 0 CHECK (view_count >= 0),
    like_count      INTEGER      NOT NULL DEFAULT 0 CHECK (like_count >= 0),
    favorite_count  INTEGER      NOT NULL DEFAULT 0 CHECK (favorite_count >= 0),
    version         INTEGER      NOT NULL DEFAULT 1 CHECK (version >= 1),
    published_at    TIMESTAMPTZ,
    archived_at     TIMESTAMPTZ,
    deleted_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT fk_works_sub_type_craft
        FOREIGN KEY (sub_type, craft_type)
        REFERENCES craft_sub_types(code, craft_code) ON DELETE RESTRICT,
    CONSTRAINT ck_works_price_range
        CHECK (price_min IS NULL OR price_max IS NULL OR price_max >= price_min),
    CONSTRAINT ck_works_price_within_range
        CHECK (
            price IS NULL
            OR (
                (price_min IS NULL OR price >= price_min)
                AND (price_max IS NULL OR price <= price_max)
            )
        )
)""",
    """CREATE INDEX idx_works_inheritor_status
    ON works(inheritor_id, status, updated_at DESC) WHERE deleted_at IS NULL""",
    """CREATE INDEX idx_works_craft_status_created
    ON works(craft_type, sub_type, status, created_at DESC) WHERE deleted_at IS NULL""",
    """CREATE INDEX idx_works_published_created
    ON works(created_at DESC) WHERE status = 'published' AND deleted_at IS NULL""",
    """CREATE INDEX idx_works_published_at
    ON works(published_at DESC, id DESC) WHERE status = 'published' AND deleted_at IS NULL""",
    """CREATE INDEX idx_works_review_status_updated
    ON works(review_status, updated_at, id) WHERE review_status = 'pending' AND deleted_at IS NULL""",
    """CREATE INDEX idx_works_style_tags ON works USING GIN(style_tags)""",
    """CREATE OR REPLACE FUNCTION validate_work_style_tags()
RETURNS TRIGGER AS $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM unnest(NEW.style_tags) AS requested(code)
        LEFT JOIN style_tags st
            ON st.code = requested.code
           AND st.craft_code = NEW.craft_type
        WHERE st.code IS NULL
    ) THEN
        RAISE EXCEPTION 'style_tags 包含未登记编码，或标签不属于当前工艺';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql""",
    """CREATE TRIGGER trg_works_validate_style_tags
BEFORE INSERT OR UPDATE ON works
FOR EACH ROW EXECUTE FUNCTION validate_work_style_tags()""",
    """CREATE TRIGGER trg_works_updated_at
BEFORE UPDATE ON works
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE work_images (
    id              SERIAL PRIMARY KEY,
    owner_user_id   INTEGER      NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    work_id         INTEGER      REFERENCES works(id) ON DELETE CASCADE,
    purpose         VARCHAR(20)  NOT NULL DEFAULT 'work'
                    CHECK (purpose IN ('work', 'certification')),
    original_url    VARCHAR(500) NOT NULL,
    thumbnail_url   VARCHAR(500),
    analysis_url    VARCHAR(500),
    sort_order      INTEGER      NOT NULL DEFAULT 0 CHECK (sort_order >= 0),
    is_primary      BOOLEAN      NOT NULL DEFAULT FALSE,
    width           INTEGER      CHECK (width > 0),
    height          INTEGER      CHECK (height > 0),
    file_size       BIGINT       CHECK (file_size > 0),
    sha256          CHAR(64),
    expires_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uq_work_images_work_sort UNIQUE (work_id, sort_order),
    CONSTRAINT ck_work_images_binding
        CHECK (purpose = 'work' OR work_id IS NULL)
)""",
    """CREATE UNIQUE INDEX uq_work_images_primary
    ON work_images(work_id) WHERE work_id IS NOT NULL AND is_primary = TRUE""",
    """CREATE INDEX idx_work_images_owner_purpose
    ON work_images(owner_user_id, purpose, created_at DESC)""",
    """CREATE INDEX idx_work_images_expires
    ON work_images(expires_at) WHERE work_id IS NULL""",
    """CREATE TABLE knowledge_docs (
    id                       SERIAL PRIMARY KEY,
    craft_type               VARCHAR(50)  NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    sub_type                 VARCHAR(50),
    title                    TEXT         NOT NULL,
    content                  TEXT         NOT NULL,
    source                   VARCHAR(500),
    source_url               VARCHAR(500),
    doc_type                 VARCHAR(50)  NOT NULL DEFAULT 'technique'
                             CHECK (doc_type IN ('technique', 'history', 'market', 'policy', 'case')),
    embedding                vector(768),
    embedding_model          VARCHAR(100),
    embedding_model_version  VARCHAR(50),
    chunk_index              INTEGER      NOT NULL DEFAULT 0 CHECK (chunk_index >= 0),
    parent_doc_id            INTEGER      REFERENCES knowledge_docs(id) ON DELETE CASCADE,
    collected_at             TIMESTAMPTZ,
    index_status             VARCHAR(20)  NOT NULL DEFAULT 'queued'
                             CHECK (index_status IN ('queued', 'processing', 'indexed', 'failed')),
    created_at               TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT fk_knowledge_docs_sub_type_craft
        FOREIGN KEY (sub_type, craft_type)
        REFERENCES craft_sub_types(code, craft_code) ON DELETE RESTRICT,
    CONSTRAINT uq_knowledge_docs_parent_chunk UNIQUE (parent_doc_id, chunk_index),
    CONSTRAINT ck_knowledge_docs_hierarchy
        CHECK (
            (parent_doc_id IS NULL AND chunk_index = 0)
            OR (parent_doc_id IS NOT NULL AND parent_doc_id <> id)
        ),
    CONSTRAINT ck_knowledge_docs_chunk_embedding
        CHECK (parent_doc_id IS NULL OR embedding IS NOT NULL),
    CONSTRAINT ck_knowledge_docs_embedding_metadata
        CHECK (
            (embedding IS NULL AND embedding_model IS NULL AND embedding_model_version IS NULL)
            OR (embedding IS NOT NULL AND embedding_model IS NOT NULL AND embedding_model_version IS NOT NULL)
        )
)""",
    """CREATE INDEX idx_knowledge_craft_type
    ON knowledge_docs(craft_type, sub_type, doc_type)""",
    """CREATE INDEX idx_knowledge_index_status
    ON knowledge_docs(index_status) WHERE index_status <> 'indexed'""",
    """CREATE TABLE market_matches (
    id                SERIAL PRIMARY KEY,
    work_id           INTEGER      NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    buyer_id          INTEGER      NOT NULL REFERENCES buyer_profiles(id) ON DELETE CASCADE,
    match_score       DECIMAL(5,4) NOT NULL CHECK (match_score BETWEEN 0 AND 1),
    match_reason      TEXT,
    algorithm_version VARCHAR(50)  NOT NULL,
    data_deadline     DATE         NOT NULL,
    status            VARCHAR(20)  NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'viewed', 'interested', 'negotiating', 'deal', 'rejected')),
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uq_market_matches_work_buyer UNIQUE (work_id, buyer_id)
)""",
    """CREATE INDEX idx_market_matches_buyer_status
    ON market_matches(buyer_id, status, match_score DESC)""",
    """CREATE TRIGGER trg_market_matches_updated_at
BEFORE UPDATE ON market_matches
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE favorites (
    buyer_id    INTEGER     NOT NULL REFERENCES buyer_profiles(id) ON DELETE CASCADE,
    work_id     INTEGER     NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (buyer_id, work_id)
)""",
    """CREATE INDEX idx_favorites_work ON favorites(work_id)""",
    """CREATE TABLE follows (
    buyer_id      INTEGER     NOT NULL REFERENCES buyer_profiles(id) ON DELETE CASCADE,
    inheritor_id  INTEGER     NOT NULL REFERENCES inheritor_profiles(id) ON DELETE CASCADE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (buyer_id, inheritor_id)
)""",
    """CREATE INDEX idx_follows_inheritor ON follows(inheritor_id)""",
    """CREATE TABLE custom_requirements (
    id                 SERIAL PRIMARY KEY,
    buyer_id           INTEGER       NOT NULL REFERENCES buyer_profiles(id) ON DELETE CASCADE,
    title              VARCHAR(200)  NOT NULL,
    description        TEXT          NOT NULL,
    craft_type         VARCHAR(50)   NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    sub_type           VARCHAR(50),
    style_tags         VARCHAR(50)[] NOT NULL DEFAULT '{}',
    budget_min         DECIMAL(12,2) CHECK (budget_min >= 0),
    budget_max         DECIMAL(12,2) CHECK (budget_max >= 0),
    quantity           INTEGER       NOT NULL DEFAULT 1 CHECK (quantity > 0),
    delivery_deadline  DATE,
    contact_method     VARCHAR(20)
                       CHECK (contact_method IN ('phone', 'email', 'wechat', 'other')),
    contact_value      VARCHAR(100),
    selected_match_id  INTEGER,
    status             VARCHAR(20)   NOT NULL DEFAULT 'open'
                       CHECK (status IN ('open', 'matching', 'matched', 'connected', 'closed', 'cancelled')),
    created_at         TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT fk_custom_requirements_sub_type_craft
        FOREIGN KEY (sub_type, craft_type)
        REFERENCES craft_sub_types(code, craft_code) ON DELETE RESTRICT,
    CONSTRAINT ck_custom_requirements_budget_range
        CHECK (budget_min IS NULL OR budget_max IS NULL OR budget_max >= budget_min),
    CONSTRAINT ck_custom_requirements_contact
        CHECK (
            (contact_method IS NULL AND contact_value IS NULL)
            OR (contact_method IS NOT NULL AND contact_value IS NOT NULL)
        )
)""",
    """CREATE INDEX idx_custom_requirements_buyer_status
    ON custom_requirements(buyer_id, status, created_at DESC)""",
    """CREATE INDEX idx_custom_requirements_craft_status
    ON custom_requirements(craft_type, sub_type, status, created_at DESC)""",
    """CREATE TRIGGER trg_custom_requirements_updated_at
BEFORE UPDATE ON custom_requirements
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE connection_intentions (
    id                    SERIAL PRIMARY KEY,
    work_id               INTEGER       REFERENCES works(id) ON DELETE SET NULL,
    buyer_id              INTEGER       NOT NULL REFERENCES buyer_profiles(id) ON DELETE CASCADE,
    inheritor_id          INTEGER       NOT NULL REFERENCES inheritor_profiles(id) ON DELETE RESTRICT,
    match_id              INTEGER       REFERENCES market_matches(id) ON DELETE SET NULL,
    custom_request_id     INTEGER       REFERENCES custom_requirements(id) ON DELETE SET NULL,
    message               TEXT          NOT NULL,
    contact_method        VARCHAR(20)   NOT NULL
                          CHECK (contact_method IN ('phone', 'email', 'wechat', 'other')),
    contact_value         VARCHAR(100)  NOT NULL,
    quantity              INTEGER       CHECK (quantity BETWEEN 1 AND 100000),
    intended_price        DECIMAL(12,2) CHECK (intended_price >= 0),
    expected_delivery_at  DATE,
    expected_budget       DECIMAL(12,2) CHECK (expected_budget >= 0),
    status                VARCHAR(20)   NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'accepted', 'rejected', 'closed')),
    reject_reason         VARCHAR(500),
    result                TEXT,
    closed_at             TIMESTAMPTZ,
    created_at            TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT ck_connection_intentions_target
        CHECK (work_id IS NOT NULL OR custom_request_id IS NOT NULL),
    CONSTRAINT ck_connection_intentions_closed
        CHECK ((status = 'closed') = (closed_at IS NOT NULL))
)""",
    """CREATE UNIQUE INDEX uq_connection_intentions_work_buyer
    ON connection_intentions(work_id, buyer_id) WHERE work_id IS NOT NULL""",
    """CREATE UNIQUE INDEX uq_connection_intentions_custom_buyer
    ON connection_intentions(custom_request_id, buyer_id) WHERE custom_request_id IS NOT NULL""",
    """CREATE INDEX idx_connection_intentions_buyer_status
    ON connection_intentions(buyer_id, status, created_at DESC)""",
    """CREATE INDEX idx_connection_intentions_inheritor_status
    ON connection_intentions(inheritor_id, status, created_at DESC)""",
    """CREATE INDEX idx_connection_intentions_work_status
    ON connection_intentions(work_id, status, created_at DESC)""",
    """CREATE TRIGGER trg_connection_intentions_updated_at
BEFORE UPDATE ON connection_intentions
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE browsing_history (
    id                    BIGSERIAL PRIMARY KEY,
    buyer_id              INTEGER      NOT NULL REFERENCES buyer_profiles(id) ON DELETE CASCADE,
    work_id               INTEGER      NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    source                VARCHAR(50)  NOT NULL DEFAULT 'detail'
                          CHECK (source IN ('detail', 'search', 'recommendation', 'favorite', 'share')),
    view_duration_seconds INTEGER      NOT NULL DEFAULT 0 CHECK (view_duration_seconds >= 0),
    viewed_at             TIMESTAMPTZ  NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_browsing_history_buyer_time
    ON browsing_history(buyer_id, viewed_at DESC)""",
    """CREATE INDEX idx_browsing_history_work_time
    ON browsing_history(work_id, viewed_at DESC)""",
    """CREATE TABLE agent_sessions (
    id                   SERIAL PRIMARY KEY,
    user_id              INTEGER       NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    work_id              INTEGER       REFERENCES works(id) ON DELETE SET NULL,
    session_type         VARCHAR(50)   NOT NULL
                         CHECK (session_type IN ('analysis', 'market_match', 'copywriting', 'chat')),
    status               VARCHAR(20)   NOT NULL DEFAULT 'active'
                         CHECK (status IN ('active', 'paused', 'completed', 'failed', 'interrupted')),
    phase                VARCHAR(40)   NOT NULL DEFAULT 'queued'
                         CHECK (phase IN ('created', 'queued', 'preparing', 'analyzing',
                                          'waiting_craft_confirmation', 'searching', 'generating',
                                          'querying', 'matching', 'waiting_pricing_inputs',
                                          'pricing', 'confirming', 'copywriting', 'reviewing',
                                          'publishing', 'completed', 'failed')),
    resumable_phase      VARCHAR(40)
                         CHECK (resumable_phase IS NULL OR resumable_phase IN
                                ('created', 'queued', 'preparing', 'analyzing',
                                 'waiting_craft_confirmation', 'searching', 'generating',
                                 'querying', 'matching', 'waiting_pricing_inputs',
                                 'pricing', 'confirming', 'copywriting', 'reviewing',
                                 'publishing', 'completed', 'failed')),
    context              JSONB         NOT NULL DEFAULT '{}'::jsonb,
    current_step         VARCHAR(100),
    progress             DECIMAL(5,4)  NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
    last_message_preview VARCHAR(100),
    prompt_version       VARCHAR(50),
    total_tokens         INTEGER       NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    total_latency        DECIMAL(10,3) NOT NULL DEFAULT 0 CHECK (total_latency >= 0),
    created_at           TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ   NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_agent_sessions_user_time
    ON agent_sessions(user_id, created_at DESC)""",
    """CREATE INDEX idx_agent_sessions_work_status
    ON agent_sessions(work_id, status)""",
    """CREATE INDEX idx_agent_sessions_status_updated
    ON agent_sessions(status, updated_at)""",
    """CREATE TRIGGER trg_agent_sessions_updated_at
BEFORE UPDATE ON agent_sessions
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE agent_tool_calls (
    id            BIGSERIAL PRIMARY KEY,
    session_id    INTEGER       NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    tool_name     VARCHAR(100)  NOT NULL,
    tool_input    JSONB,
    tool_output   JSONB,
    status        VARCHAR(20)   NOT NULL
                  CHECK (status IN ('success', 'error', 'timeout')),
    error_message TEXT,
    latency       DECIMAL(8,3)  NOT NULL DEFAULT 0 CHECK (latency >= 0),
    tokens_used   INTEGER       NOT NULL DEFAULT 0 CHECK (tokens_used >= 0),
    estimated_cost DECIMAL(12,6) NOT NULL DEFAULT 0 CHECK (estimated_cost >= 0),
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_tool_calls_session_time
    ON agent_tool_calls(session_id, created_at)""",
    """CREATE INDEX idx_tool_calls_tool_status_time
    ON agent_tool_calls(tool_name, status, created_at DESC)""",
    """CREATE TABLE notifications (
    id          BIGSERIAL PRIMARY KEY,
    user_id     INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       VARCHAR(200) NOT NULL,
    content     TEXT,
    type        VARCHAR(50)  NOT NULL DEFAULT 'system'
                CHECK (type IN ('system', 'match', 'publish', 'message')),
    is_read     BOOLEAN      NOT NULL DEFAULT FALSE,
    read_at     TIMESTAMPTZ,
    link        VARCHAR(500),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT ck_notifications_read_consistent
        CHECK (is_read = (read_at IS NOT NULL))
)""",
    """CREATE INDEX idx_notifications_user_read_time
    ON notifications(user_id, is_read, created_at DESC)""",
    """CREATE TABLE market_seed_data (
    id             SERIAL PRIMARY KEY,
    craft_type     VARCHAR(50)   NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    sub_type       VARCHAR(50)   NOT NULL,
    style_tag      VARCHAR(50),
    price_min      DECIMAL(12,2) NOT NULL CHECK (price_min >= 0),
    price_max      DECIMAL(12,2) NOT NULL CHECK (price_max >= 0),
    channel        VARCHAR(30)   NOT NULL
                   CHECK (channel IN ('ecommerce', 'auction', 'cultural_brand', 'other')),
    source_url     VARCHAR(500)  NOT NULL,
    collected_at   DATE          NOT NULL,
    data_deadline  DATE          NOT NULL,
    created_at     TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT fk_market_seed_sub_type_craft
        FOREIGN KEY (sub_type, craft_type)
        REFERENCES craft_sub_types(code, craft_code) ON DELETE RESTRICT,
    CONSTRAINT fk_market_seed_style_tag_craft
        FOREIGN KEY (style_tag, craft_type)
        REFERENCES style_tags(code, craft_code) ON DELETE RESTRICT,
    CONSTRAINT ck_market_seed_price_range CHECK (price_max >= price_min),
    CONSTRAINT ck_market_seed_dates CHECK (data_deadline <= collected_at)
)""",
    """CREATE INDEX idx_market_seed_craft_sub
    ON market_seed_data(craft_type, sub_type, style_tag)""",
    """CREATE INDEX idx_market_seed_deadline ON market_seed_data(data_deadline)""",
    """CREATE TABLE market_snapshots (
    id                SERIAL PRIMARY KEY,
    craft_type        VARCHAR(50)   NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    sub_type          VARCHAR(50),
    style_tag         VARCHAR(50),
    time_range        VARCHAR(10)   NOT NULL DEFAULT '6m'
                      CHECK (time_range IN ('1m', '3m', '6m', '12m')),
    sample_count      INTEGER       NOT NULL DEFAULT 0 CHECK (sample_count >= 0),
    price_min         DECIMAL(12,2) CHECK (price_min >= 0),
    price_max         DECIMAL(12,2) CHECK (price_max >= 0),
    price_median      DECIMAL(12,2) CHECK (price_median >= 0),
    price_q1          DECIMAL(12,2) CHECK (price_q1 >= 0),
    price_q3          DECIMAL(12,2) CHECK (price_q3 >= 0),
    hot_styles        JSONB         NOT NULL DEFAULT '[]'::jsonb,
    demand_level      VARCHAR(20)   CHECK (demand_level IN ('high', 'medium', 'low')),
    sources           JSONB         NOT NULL DEFAULT '[]'::jsonb,
    data_deadline     DATE          NOT NULL,
    algorithm_version VARCHAR(50)   NOT NULL,
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT fk_market_snapshots_sub_type_craft
        FOREIGN KEY (sub_type, craft_type)
        REFERENCES craft_sub_types(code, craft_code) ON DELETE RESTRICT,
    CONSTRAINT ck_market_snapshots_price_range
        CHECK (price_min IS NULL OR price_max IS NULL OR price_max >= price_min)
)""",
    """CREATE INDEX idx_market_snapshots_query
    ON market_snapshots(craft_type, sub_type, time_range, created_at DESC)""",
    """CREATE TABLE certification_applications (
    id                   SERIAL PRIMARY KEY,
    user_id              INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status               VARCHAR(20)  NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending', 'approved', 'rejected')),
    cert_level           VARCHAR(20)
                         CHECK (cert_level IS NULL OR cert_level IN ('national', 'provincial', 'municipal', 'county', 'none')),
    certificate_no       VARCHAR(100),
    statement            TEXT,
    review_comment       TEXT,
    last_review_decision VARCHAR(20)
                         CHECK (last_review_decision IS NULL OR last_review_decision IN ('approved', 'rejected')),
    reviewed_by          INTEGER      REFERENCES users(id) ON DELETE SET NULL,
    submitted_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    reviewed_at          TIMESTAMPTZ,
    created_at           TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT ck_cert_applications_reviewed
        CHECK ((status = 'pending') = (reviewed_at IS NULL))
)""",
    """CREATE UNIQUE INDEX uq_cert_applications_pending
    ON certification_applications(user_id) WHERE status = 'pending'""",
    """CREATE INDEX idx_cert_applications_status_submitted
    ON certification_applications(status, submitted_at, id)""",
    """CREATE TRIGGER trg_cert_applications_updated_at
BEFORE UPDATE ON certification_applications
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE certification_materials (
    application_id INTEGER NOT NULL REFERENCES certification_applications(id) ON DELETE CASCADE,
    image_id       INTEGER NOT NULL REFERENCES work_images(id) ON DELETE RESTRICT,
    sort_order     INTEGER NOT NULL DEFAULT 0 CHECK (sort_order >= 0),
    PRIMARY KEY (application_id, image_id),
    CONSTRAINT uq_certification_materials_sort UNIQUE (application_id, sort_order)
)""",
    """CREATE TABLE pricing_suggestions (
    id               SERIAL PRIMARY KEY,
    work_id          INTEGER       NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    requested_by     INTEGER       NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    material_cost    DECIMAL(12,2) NOT NULL CHECK (material_cost >= 0),
    hours_spent      DECIMAL(10,2) NOT NULL CHECK (hours_spent >= 0),
    hourly_rate      DECIMAL(12,2) NOT NULL CHECK (hourly_rate >= 0),
    complexity_score DECIMAL(5,2)  CHECK (complexity_score BETWEEN 0 AND 100),
    suggested_min    DECIMAL(12,2) NOT NULL CHECK (suggested_min >= 0),
    suggested_max    DECIMAL(12,2) NOT NULL CHECK (suggested_max >= 0),
    suggested_price  DECIMAL(12,2) NOT NULL CHECK (suggested_price >= 0),
    pricing_logic    TEXT          NOT NULL,
    factors          JSONB         NOT NULL DEFAULT '[]'::jsonb,
    input_snapshot   JSONB         NOT NULL DEFAULT '{}'::jsonb,
    formula_version  VARCHAR(50)   NOT NULL DEFAULT 'pricing-v1',
    data_deadline    DATE          NOT NULL,
    disclaimer       VARCHAR(200)  NOT NULL DEFAULT '基于人工整理样本，非实时行情',
    created_at       TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT ck_pricing_suggestions_range
        CHECK (suggested_min <= suggested_price AND suggested_price <= suggested_max)
)""",
    """CREATE INDEX idx_pricing_suggestions_work_time
    ON pricing_suggestions(work_id, created_at DESC)""",
    """CREATE TABLE pricing_confirmations (
    id           SERIAL PRIMARY KEY,
    pricing_id   INTEGER       NOT NULL REFERENCES pricing_suggestions(id) ON DELETE RESTRICT,
    work_id      INTEGER       NOT NULL REFERENCES works(id) ON DELETE RESTRICT,
    price_min    DECIMAL(12,2) NOT NULL CHECK (price_min >= 0),
    price_max    DECIMAL(12,2) NOT NULL CHECK (price_max >= 0),
    currency     CHAR(3)       NOT NULL DEFAULT 'CNY',
    note         VARCHAR(1000),
    confirmed_by INTEGER       NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    confirmed_at TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT ck_pricing_confirmations_range CHECK (price_max >= price_min)
)""",
    """CREATE INDEX idx_pricing_confirmations_work_time
    ON pricing_confirmations(work_id, confirmed_at DESC)""",
    """CREATE TABLE copy_drafts (
    id            SERIAL PRIMARY KEY,
    work_id       INTEGER      NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    session_id    INTEGER      REFERENCES agent_sessions(id) ON DELETE SET NULL,
    content_type  VARCHAR(20)  NOT NULL CHECK (content_type IN ('ecommerce', 'social', 'exhibition')),
    title         VARCHAR(200) NOT NULL,
    content       TEXT         NOT NULL,
    tone          VARCHAR(50),
    status        VARCHAR(20)  NOT NULL DEFAULT 'draft'
                  CHECK (status IN ('draft', 'pending', 'approved', 'rejected', 'published')),
    review_status VARCHAR(20)  NOT NULL DEFAULT 'not_required'
                  CHECK (review_status IN ('not_required', 'pending', 'approved', 'rejected')),
    source        VARCHAR(20)  NOT NULL DEFAULT 'manual' CHECK (source IN ('agent', 'manual')),
    version       INTEGER      NOT NULL DEFAULT 1 CHECK (version >= 1),
    word_count    INTEGER      NOT NULL DEFAULT 0 CHECK (word_count >= 0),
    content_hash  CHAR(64),
    reject_reason VARCHAR(500),
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_copy_drafts_work_status
    ON copy_drafts(work_id, status, updated_at DESC)""",
    """CREATE INDEX idx_copy_drafts_review
    ON copy_drafts(review_status, updated_at, id) WHERE review_status = 'pending'""",
    """CREATE TRIGGER trg_copy_drafts_updated_at
BEFORE UPDATE ON copy_drafts
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE publish_records (
    id              SERIAL PRIMARY KEY,
    work_id         INTEGER      NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    draft_id        INTEGER      REFERENCES copy_drafts(id) ON DELETE SET NULL,
    platform        VARCHAR(50)  NOT NULL
                    CHECK (platform IN ('heritage_link', 'external_manual')),
    content_type    VARCHAR(50)  NOT NULL
                    CHECK (content_type IN ('ecommerce', 'social', 'exhibition')),
    title           VARCHAR(200) NOT NULL,
    content         TEXT         NOT NULL,
    content_version INTEGER      NOT NULL DEFAULT 1 CHECK (content_version >= 1),
    content_hash    CHAR(64),
    status          VARCHAR(20)  NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'pending', 'approved', 'published', 'failed', 'rejected')),
    review_status   VARCHAR(20)  NOT NULL DEFAULT 'not_required'
                    CHECK (review_status IN ('not_required', 'pending', 'approved', 'rejected')),
    confirmed_by    INTEGER      REFERENCES users(id) ON DELETE RESTRICT,
    published_url   VARCHAR(500),
    external_action VARCHAR(50)  CHECK (external_action IS NULL OR external_action = 'manual_copy'),
    failure_reason  TEXT,
    published_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT ck_publish_records_published_url
        CHECK (status <> 'published' OR published_url IS NOT NULL),
    CONSTRAINT ck_publish_records_external
        CHECK (platform <> 'external_manual' OR published_url IS NULL)
)""",
    """CREATE INDEX idx_publish_records_work_platform
    ON publish_records(work_id, platform, status, created_at DESC)""",
    """CREATE INDEX idx_publish_records_status_time
    ON publish_records(status, published_at DESC)""",
    """CREATE INDEX idx_publish_records_review
    ON publish_records(review_status, updated_at, id) WHERE review_status = 'pending'""",
    """CREATE TRIGGER trg_publish_records_updated_at
BEFORE UPDATE ON publish_records
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE intention_replies (
    id           SERIAL PRIMARY KEY,
    intention_id INTEGER     NOT NULL REFERENCES connection_intentions(id) ON DELETE CASCADE,
    sender_id    INTEGER     NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    sender_role  VARCHAR(20) NOT NULL CHECK (sender_role IN ('inheritor', 'buyer')),
    message      TEXT        NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_intention_replies_intention_time
    ON intention_replies(intention_id, created_at, id)""",
    """CREATE TABLE custom_request_matches (
    id                SERIAL PRIMARY KEY,
    custom_request_id INTEGER      NOT NULL REFERENCES custom_requirements(id) ON DELETE CASCADE,
    inheritor_id      INTEGER      NOT NULL REFERENCES inheritor_profiles(id) ON DELETE CASCADE,
    match_score       DECIMAL(5,4) NOT NULL CHECK (match_score BETWEEN 0 AND 1),
    match_reason      TEXT,
    status            VARCHAR(20)  NOT NULL DEFAULT 'proposed'
                      CHECK (status IN ('proposed', 'selected', 'declined')),
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uq_custom_request_matches_request_inheritor UNIQUE (custom_request_id, inheritor_id)
)""",
    """CREATE INDEX idx_custom_request_matches_score
    ON custom_request_matches(custom_request_id, match_score DESC, id DESC)""",
    """CREATE TABLE async_tasks (
    id               BIGSERIAL PRIMARY KEY,
    task_type        VARCHAR(50)  NOT NULL,
    status           VARCHAR(20)  NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    requester_id     INTEGER      NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    resource_type    VARCHAR(50),
    resource_id      INTEGER,
    payload          JSONB        NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key  VARCHAR(128),
    attempt_count    INTEGER      NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_attempts     INTEGER      NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    available_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    lease_expires_at TIMESTAMPTZ,
    heartbeat_at     TIMESTAMPTZ,
    worker_id        VARCHAR(100),
    error_code       VARCHAR(100),
    error_message    TEXT,
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ,
    version          INTEGER      NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ  NOT NULL DEFAULT now()
)""",
    """CREATE UNIQUE INDEX uq_async_tasks_idempotency
    ON async_tasks(requester_id, task_type, idempotency_key)
    WHERE idempotency_key IS NOT NULL""",
    """CREATE INDEX idx_async_tasks_status_available ON async_tasks(status, available_at)""",
    """CREATE INDEX idx_async_tasks_requester_time
    ON async_tasks(requester_id, created_at DESC)""",
    """CREATE INDEX idx_async_tasks_resource ON async_tasks(resource_type, resource_id)""",
    """CREATE TRIGGER trg_async_tasks_updated_at
BEFORE UPDATE ON async_tasks
FOR EACH ROW EXECUTE FUNCTION set_updated_at()""",
    """CREATE TABLE work_analysis (
    id                       SERIAL PRIMARY KEY,
    work_id                  INTEGER      UNIQUE NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    task_id                  BIGINT       REFERENCES async_tasks(id) ON DELETE SET NULL,
    analysis_version         VARCHAR(50)  NOT NULL,
    craft_type_pred          VARCHAR(50)  NOT NULL REFERENCES craft_types(code) ON DELETE RESTRICT,
    craft_confidence         DECIMAL(5,4) NOT NULL CHECK (craft_confidence BETWEEN 0 AND 1),
    sub_type_pred            VARCHAR(50),
    sub_confidence           DECIMAL(5,4) CHECK (sub_confidence BETWEEN 0 AND 1),
    style_tags               JSONB        NOT NULL DEFAULT '[]'::jsonb,
    style_vector             vector(512),
    style_embedding_model    VARCHAR(100),
    style_embedding_version  VARCHAR(50),
    style_description        TEXT,
    visible_details          TEXT[]       NOT NULL DEFAULT '{}',
    complexity_score         DECIMAL(5,2) CHECK (complexity_score BETWEEN 0 AND 100),
    quality_score            DECIMAL(5,2) CHECK (quality_score BETWEEN 0 AND 100),
    grad_cam_urls            TEXT[]       NOT NULL DEFAULT '{}',
    vl_review                JSONB,
    suggestions              JSONB        NOT NULL DEFAULT '[]'::jsonb,
    market_analysis          JSONB,
    generated_copy           JSONB,
    model_version            VARCHAR(50)  NOT NULL,
    inference_time           DECIMAL(8,3) NOT NULL CHECK (inference_time >= 0),
    token_usage              INTEGER      NOT NULL DEFAULT 0 CHECK (token_usage >= 0),
    created_at               TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT fk_work_analysis_sub_type_craft
        FOREIGN KEY (sub_type_pred, craft_type_pred)
        REFERENCES craft_sub_types(code, craft_code) ON DELETE RESTRICT,
    CONSTRAINT ck_work_analysis_sub_prediction
        CHECK (
            (sub_type_pred IS NULL AND sub_confidence IS NULL)
            OR (sub_type_pred IS NOT NULL AND sub_confidence IS NOT NULL)
        ),
    CONSTRAINT ck_work_analysis_style_vector_metadata
        CHECK (
            (style_vector IS NULL AND style_embedding_model IS NULL AND style_embedding_version IS NULL)
            OR (style_vector IS NOT NULL AND style_embedding_model IS NOT NULL AND style_embedding_version IS NOT NULL)
        ),
    CONSTRAINT ck_work_analysis_style_tags
        CHECK (jsonb_typeof(style_tags) = 'array')
)""",
    """CREATE INDEX idx_work_analysis_model_version
    ON work_analysis(style_embedding_model, style_embedding_version)""",
    """CREATE TABLE async_task_attempts (
    id            BIGSERIAL PRIMARY KEY,
    task_id       BIGINT       NOT NULL REFERENCES async_tasks(id) ON DELETE CASCADE,
    attempt_no    INTEGER      NOT NULL CHECK (attempt_no >= 1),
    worker_id     VARCHAR(100),
    status        VARCHAR(20)  NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
    error_code    VARCHAR(100),
    error_message TEXT,
    started_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    CONSTRAINT uq_async_task_attempts_task_no UNIQUE (task_id, attempt_no)
)""",
    """CREATE INDEX idx_async_task_attempts_task_time
    ON async_task_attempts(task_id, started_at)""",
    """CREATE TABLE agent_messages (
    id           BIGSERIAL PRIMARY KEY,
    session_id   INTEGER      NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    sender       VARCHAR(20)  NOT NULL CHECK (sender IN ('user', 'agent', 'system')),
    content      TEXT         NOT NULL,
    content_type VARCHAR(20)  NOT NULL DEFAULT 'text' CHECK (content_type IN ('text', 'json')),
    sequence     INTEGER      NOT NULL CHECK (sequence >= 1),
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uq_agent_messages_session_sequence UNIQUE (session_id, sequence)
)""",
    """CREATE TABLE agent_confirmations (
    id                SERIAL PRIMARY KEY,
    session_id        INTEGER      NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    confirmation_type VARCHAR(20)  NOT NULL
                      CHECK (confirmation_type IN ('pricing', 'copywriting', 'publish')),
    action            VARCHAR(20)  NOT NULL CHECK (action IN ('approve', 'modify', 'reject')),
    modifications     JSONB,
    needs_copywriting BOOLEAN,
    confirmed_by      INTEGER      NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    confirmed_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    content_hash      CHAR(64),
    CONSTRAINT ck_agent_confirmations_action
        CHECK (action = 'modify' OR modifications IS NULL),
    CONSTRAINT ck_agent_confirmations_copywriting
        CHECK (needs_copywriting IS NULL OR (confirmation_type = 'pricing' AND action = 'approve'))
)""",
    """CREATE INDEX idx_agent_confirmations_session_time
    ON agent_confirmations(session_id, confirmed_at DESC)""",
    """CREATE TABLE auth_sessions (
    id                  BIGSERIAL    PRIMARY KEY,
    sid                 UUID         UNIQUE NOT NULL,
    user_id             INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    refresh_token_hash  CHAR(64)     UNIQUE NOT NULL,
    token_family_id     UUID         NOT NULL,
    parent_id           BIGINT       REFERENCES auth_sessions(id) ON DELETE SET NULL,
    expires_at          TIMESTAMPTZ  NOT NULL,
    absolute_expires_at TIMESTAMPTZ  NOT NULL,
    revoked_at          TIMESTAMPTZ,
    revoke_reason       VARCHAR(50)
                        CHECK (revoke_reason IS NULL OR revoke_reason IN
                               ('logout', 'logout_all', 'rotated', 'reuse_detected',
                                'admin_disabled', 'password_changed', 'other')),
    user_agent          VARCHAR(500),
    last_used_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT ck_auth_sessions_expiry CHECK (expires_at <= absolute_expires_at)
)""",
    """CREATE INDEX idx_auth_sessions_user_active
    ON auth_sessions(user_id) WHERE revoked_at IS NULL""",
    """CREATE INDEX idx_auth_sessions_family ON auth_sessions(token_family_id)""",
    """CREATE INDEX idx_auth_sessions_expires ON auth_sessions(expires_at)""",
    """CREATE TABLE verification_challenges (
    id              SERIAL PRIMARY KEY,
    target_type     VARCHAR(10)  NOT NULL CHECK (target_type IN ('phone', 'email')),
    target          VARCHAR(100) NOT NULL,
    purpose         VARCHAR(20)  NOT NULL DEFAULT 'register' CHECK (purpose IN ('register')),
    code_hash       CHAR(64)     NOT NULL,
    expires_at      TIMESTAMPTZ  NOT NULL,
    failed_attempts SMALLINT     NOT NULL DEFAULT 0 CHECK (failed_attempts BETWEEN 0 AND 5),
    consumed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_verification_challenges_target
    ON verification_challenges(target_type, target, purpose, created_at DESC)""",
    """CREATE TABLE idempotency_records (
    id              BIGSERIAL    PRIMARY KEY,
    user_id         INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    method          VARCHAR(10)  NOT NULL,
    route           VARCHAR(200) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_hash    CHAR(64)     NOT NULL,
    status          VARCHAR(20)  NOT NULL DEFAULT 'processing'
                    CHECK (status IN ('processing', 'completed')),
    response_status INTEGER,
    response_body   JSONB,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ  NOT NULL,
    CONSTRAINT uq_idempotency_records_scope UNIQUE (user_id, method, route, idempotency_key)
)""",
    """CREATE INDEX idx_idempotency_records_expires ON idempotency_records(expires_at)""",
    """CREATE TABLE review_records (
    id          BIGSERIAL    PRIMARY KEY,
    target_type VARCHAR(20)  NOT NULL CHECK (target_type IN ('work', 'copy_draft')),
    target_id   INTEGER      NOT NULL,
    reviewer_id INTEGER      NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    decision    VARCHAR(20)  NOT NULL CHECK (decision IN ('approve', 'reject')),
    comment     VARCHAR(1000),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
)""",
    """CREATE INDEX idx_review_records_target_time
    ON review_records(target_type, target_id, created_at DESC)""",
    """ALTER TABLE custom_requirements
    ADD CONSTRAINT fk_custom_requirements_selected_match
    FOREIGN KEY (selected_match_id) REFERENCES custom_request_matches(id) ON DELETE SET NULL""",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    'DROP TABLE IF EXISTS "review_records" CASCADE;',
    'DROP TABLE IF EXISTS "idempotency_records" CASCADE;',
    'DROP TABLE IF EXISTS "verification_challenges" CASCADE;',
    'DROP TABLE IF EXISTS "auth_sessions" CASCADE;',
    'DROP TABLE IF EXISTS "agent_confirmations" CASCADE;',
    'DROP TABLE IF EXISTS "agent_messages" CASCADE;',
    'DROP TABLE IF EXISTS "async_task_attempts" CASCADE;',
    'DROP TABLE IF EXISTS "work_analysis" CASCADE;',
    'DROP TABLE IF EXISTS "async_tasks" CASCADE;',
    'DROP TABLE IF EXISTS "custom_request_matches" CASCADE;',
    'DROP TABLE IF EXISTS "intention_replies" CASCADE;',
    'DROP TABLE IF EXISTS "publish_records" CASCADE;',
    'DROP TABLE IF EXISTS "copy_drafts" CASCADE;',
    'DROP TABLE IF EXISTS "pricing_confirmations" CASCADE;',
    'DROP TABLE IF EXISTS "pricing_suggestions" CASCADE;',
    'DROP TABLE IF EXISTS "certification_materials" CASCADE;',
    'DROP TABLE IF EXISTS "certification_applications" CASCADE;',
    'DROP TABLE IF EXISTS "market_snapshots" CASCADE;',
    'DROP TABLE IF EXISTS "market_seed_data" CASCADE;',
    'DROP TABLE IF EXISTS "notifications" CASCADE;',
    'DROP TABLE IF EXISTS "agent_tool_calls" CASCADE;',
    'DROP TABLE IF EXISTS "agent_sessions" CASCADE;',
    'DROP TABLE IF EXISTS "browsing_history" CASCADE;',
    'DROP TABLE IF EXISTS "connection_intentions" CASCADE;',
    'DROP TABLE IF EXISTS "custom_requirements" CASCADE;',
    'DROP TABLE IF EXISTS "follows" CASCADE;',
    'DROP TABLE IF EXISTS "favorites" CASCADE;',
    'DROP TABLE IF EXISTS "market_matches" CASCADE;',
    'DROP TABLE IF EXISTS "knowledge_docs" CASCADE;',
    'DROP TABLE IF EXISTS "work_images" CASCADE;',
    'DROP TABLE IF EXISTS "works" CASCADE;',
    'DROP TABLE IF EXISTS "buyer_profiles" CASCADE;',
    'DROP TABLE IF EXISTS "inheritor_profiles" CASCADE;',
    'DROP TABLE IF EXISTS "users" CASCADE;',
    'DROP TABLE IF EXISTS "style_tags" CASCADE;',
    'DROP TABLE IF EXISTS "craft_sub_types" CASCADE;',
    'DROP TABLE IF EXISTS "craft_types" CASCADE;',
    "DROP FUNCTION IF EXISTS validate_work_style_tags() CASCADE;",
    "DROP FUNCTION IF EXISTS validate_buyer_interested_crafts() CASCADE;",
    "DROP FUNCTION IF EXISTS validate_inheritor_crafts() CASCADE;",
    "DROP FUNCTION IF EXISTS set_updated_at() CASCADE;",
    "DROP EXTENSION IF EXISTS vector;",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
