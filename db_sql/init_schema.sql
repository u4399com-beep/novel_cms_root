-- ============================================================================
-- 小说CMS 数据库初始化 DDL — PostgreSQL 16
-- 兼容 Jieqi CMS 核心字段命名，混合全局表与站点私有表
-- 编码: UTF8  时区: Asia/Shanghai
-- ============================================================================

-- 时区设置
SET timezone = 'Asia/Shanghai';

-- 推荐在创建 database 时指定：
-- CREATE DATABASE novel_cms ENCODING 'UTF8' LC_COLLATE 'en_US.UTF-8' LC_CTYPE 'en_US.UTF-8' TEMPLATE template0;


-- ============================================================================
-- 第一部分：全局共享表（所有站点共用，不携带 site_id）
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. 小说主表 books（对应 Jieqi: jbook）
--    按 bid 哈希分区，写入时自动路由到子分区
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS books (
    bid            BIGSERIAL NOT NULL,
    bname          VARCHAR(256) NOT NULL,
    author         VARCHAR(256),
    sortid         INT          DEFAULT 0,
    cid            INT          DEFAULT 0,
    picurl         VARCHAR(1024),
    intro          TEXT,
    fullflag       INT          DEFAULT 0,
    hits           INT          DEFAULT 0,
    monthhits      INT          DEFAULT 0,
    weekhits       INT          DEFAULT 0,
    addtime        TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    lastupdate     TIMESTAMP WITH TIME ZONE,
    sourceurl      VARCHAR(1024),
    tags           JSONB,
    storage_type   VARCHAR(16)  DEFAULT 'db',
    trans_prompt   TEXT,
    book_meta      JSONB,
    PRIMARY KEY (bid)
) PARTITION BY HASH (bid);

COMMENT ON TABLE books IS '小说主表（全局），按 bid 哈希分8区';
COMMENT ON COLUMN books.storage_type IS '章节存储方式: db / fs / s3';
COMMENT ON COLUMN books.trans_prompt IS '翻译风格提示词';
COMMENT ON COLUMN books.book_meta IS '扩展元数据（JSON）';


-- ----------------------------------------------------------------------------
-- 2. 卷信息表 chapter_volume（对应 Jieqi: jvolume）
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chapter_volume (
    vid       BIGSERIAL NOT NULL,
    bid       BIGINT    NOT NULL,
    volname   VARCHAR(256),
    volorder  INT       DEFAULT 0,
    addtime   TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    book_meta JSONB,
    PRIMARY KEY (vid)
);

COMMENT ON TABLE chapter_volume IS '小说卷/分卷信息（全局）';

CREATE INDEX IF NOT EXISTS idx_volume_bid ON chapter_volume (bid);
CREATE INDEX IF NOT EXISTS idx_volume_bid_order ON chapter_volume (bid, volorder);


-- ----------------------------------------------------------------------------
-- 3. 章节内容表 chapter_content（对应 Jieqi: jchapter）
--    支持 DB / FS / S3 三种存储方式
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chapter_content (
    cid                 BIGSERIAL NOT NULL,
    bid                 BIGINT    NOT NULL,
    vid                 BIGINT    DEFAULT 0,
    chaptername         VARCHAR(512),
    chapterorder        INT       DEFAULT 0,
    size                INT       DEFAULT 0,
    addtime             TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    lastmodify          TIMESTAMP WITH TIME ZONE,
    content             TEXT,
    source_foreign_text TEXT,
    ai_trans_content    TEXT,
    storage_type        VARCHAR(16) NOT NULL DEFAULT 'db',
    file_path           VARCHAR(1024),
    file_md5            CHAR(64),
    translate_meta      JSONB,
    PRIMARY KEY (cid)
);

COMMENT ON TABLE chapter_content IS '章节内容表（全局），支持多存储后端';
COMMENT ON COLUMN chapter_content.storage_type IS 'db=库内存储, fs=文件系统, s3=对象存储';
COMMENT ON COLUMN chapter_content.file_path IS 'FS/S3 模式下的文件路径或 Key';
COMMENT ON COLUMN chapter_content.file_md5 IS '文件内容 SHA-256 或 MD5 校验值（16进制64字符）';
COMMENT ON COLUMN chapter_content.translate_meta IS '翻译相关元数据（JSON）';

-- 核心查询索引
CREATE INDEX IF NOT EXISTS idx_chapter_bid ON chapter_content (bid);
CREATE INDEX IF NOT EXISTS idx_chapter_bid_order ON chapter_content (bid, chapterorder);
CREATE INDEX IF NOT EXISTS idx_chapter_vid ON chapter_content (vid);


-- ----------------------------------------------------------------------------
-- 4. 翻译词条表 translate_word
--    术语库，支持全局词条或按语言对归类
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS translate_word (
    tid        BIGSERIAL NOT NULL,
    term_name  VARCHAR(256) NOT NULL,
    term_trans VARCHAR(512),
    lang_from  VARCHAR(16),
    lang_to    VARCHAR(16),
    category   VARCHAR(64),
    is_global  BOOLEAN DEFAULT TRUE,
    PRIMARY KEY (tid)
);

COMMENT ON TABLE translate_word IS '翻译术语/词条表（全局）';

CREATE INDEX IF NOT EXISTS idx_tw_lang ON translate_word (lang_from, lang_to);
CREATE INDEX IF NOT EXISTS idx_tw_category ON translate_word (category);
CREATE INDEX IF NOT EXISTS idx_tw_term ON translate_word (term_name);


-- ----------------------------------------------------------------------------
-- 5. 采集规则表 spider_rule
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS spider_rule (
    rid          BIGSERIAL NOT NULL,
    rule_name    VARCHAR(256) NOT NULL,
    source_url   VARCHAR(1024),
    rule_json    JSONB,
    is_active    BOOLEAN DEFAULT TRUE,
    last_test_at TIMESTAMP WITH TIME ZONE,
    created_by   VARCHAR(64),
    PRIMARY KEY (rid)
);

COMMENT ON TABLE spider_rule IS '采集/爬虫规则表（全局）';
COMMENT ON COLUMN spider_rule.rule_json IS '采集规则定义（JSON），含选择器、字段映射等';


-- ----------------------------------------------------------------------------
-- 6. 系统配置表 system_config
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS system_config (
    key         VARCHAR(128) NOT NULL,
    value       TEXT,
    config_type VARCHAR(32),
    updated_at  TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (key)
);

COMMENT ON TABLE system_config IS '系统级 KV 配置表（全局）';


-- ----------------------------------------------------------------------------
-- 7. SEO 长尾词表 seo_longword
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS seo_longword (
    lid           BIGSERIAL NOT NULL,
    keyword       VARCHAR(256),
    kw_slug       VARCHAR(256),
    bid           BIGINT,
    source        VARCHAR(32),
    search_volume INT       DEFAULT 0,
    seo_title     VARCHAR(512),
    seo_desc      TEXT,
    is_active     BOOLEAN  DEFAULT TRUE,
    PRIMARY KEY (lid)
);

COMMENT ON TABLE seo_longword IS 'SEO 长尾关键词表（全局）';

CREATE INDEX IF NOT EXISTS idx_seo_kw ON seo_longword (keyword);
CREATE INDEX IF NOT EXISTS idx_seo_bid ON seo_longword (bid);
CREATE INDEX IF NOT EXISTS idx_seo_slug ON seo_longword (kw_slug);


-- ----------------------------------------------------------------------------
-- 8. Ollama 模型配置表 ollama_config
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ollama_config (
    oid              BIGSERIAL NOT NULL,
    model_name       VARCHAR(128) NOT NULL,
    endpoint_url     VARCHAR(512),
    max_concurrent   INT          DEFAULT 2,
    prompt_template  TEXT,
    parameters       JSONB,
    PRIMARY KEY (oid)
);

COMMENT ON TABLE ollama_config IS 'Ollama / 本地大模型配置表（全局）';
COMMENT ON COLUMN ollama_config.parameters IS '模型推理参数（temperature, top_p 等，JSON）';


-- ============================================================================
-- 第二部分：站点私有表（site_id 隔离，配合 RLS 实现多租户）
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 9. 站点用户表 site_user（对应 Jieqi: juser）
--    复合主键 (uid, site_id)，支持同一用户跨站不同身份
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS site_user (
    uid           BIGSERIAL NOT NULL,
    site_id       INT       NOT NULL,
    username      VARCHAR(128) NOT NULL,
    email         VARCHAR(256),
    password_hash VARCHAR(256),
    regip         VARCHAR(45),
    regtime       TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    lastlogin     TIMESTAMP WITH TIME ZONE,
    credits       INT       DEFAULT 0,
    user_role     VARCHAR(32) DEFAULT 'reader',
    is_active     BOOLEAN   DEFAULT TRUE,
    user_meta     JSONB,
    PRIMARY KEY (uid, site_id),
    UNIQUE (site_id, username)
);

COMMENT ON TABLE site_user IS '站点用户表（站点私有），(uid,site_id) 复合主键';

CREATE INDEX IF NOT EXISTS idx_user_site ON site_user (site_id);
CREATE INDEX IF NOT EXISTS idx_user_email ON site_user (email);
CREATE INDEX IF NOT EXISTS idx_user_role ON site_user (site_id, user_role);


-- ----------------------------------------------------------------------------
-- 10. 用户收藏表 site_favor
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS site_favor (
    fid     BIGSERIAL NOT NULL,
    site_id INT       NOT NULL,
    uid     BIGINT,
    bid     BIGINT,
    cid     BIGINT DEFAULT 0,
    addtime TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (fid, site_id)
);

COMMENT ON TABLE site_favor IS '用户收藏表（站点私有）';

CREATE INDEX IF NOT EXISTS idx_favor_uid ON site_favor (site_id, uid);
CREATE INDEX IF NOT EXISTS idx_favor_bid ON site_favor (site_id, bid);


-- ----------------------------------------------------------------------------
-- 11. 阅读记录表 site_readlog
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS site_readlog (
    rid          BIGSERIAL NOT NULL,
    site_id      INT       NOT NULL,
    uid          BIGINT,
    bid          BIGINT,
    cid          BIGINT,
    read_at      TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    progress_pct INT    DEFAULT 0,
    PRIMARY KEY (rid, site_id)
);

COMMENT ON TABLE site_readlog IS '用户阅读记录表（站点私有）';

CREATE INDEX IF NOT EXISTS idx_readlog_uid ON site_readlog (site_id, uid);
CREATE INDEX IF NOT EXISTS idx_readlog_bid ON site_readlog (site_id, bid);
CREATE INDEX IF NOT EXISTS idx_readlog_readat ON site_readlog (site_id, uid, read_at DESC);


-- ----------------------------------------------------------------------------
-- 12. 评论表 site_comment
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS site_comment (
    cmid        BIGSERIAL NOT NULL,
    site_id     INT       NOT NULL,
    uid         BIGINT,
    bid         BIGINT,
    cid         BIGINT,
    content     TEXT,
    is_approved BOOLEAN DEFAULT FALSE,
    addtime     TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (cmid, site_id)
);

COMMENT ON TABLE site_comment IS '用户评论表（站点私有）';

CREATE INDEX IF NOT EXISTS idx_comment_bid ON site_comment (site_id, bid);
CREATE INDEX IF NOT EXISTS idx_comment_uid ON site_comment (site_id, uid);
CREATE INDEX IF NOT EXISTS idx_comment_approved ON site_comment (site_id, is_approved);


-- ----------------------------------------------------------------------------
-- 13. 站点设置表 site_setting
--    一个站点一行；注意：不含任何采集/爬虫相关字段
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS site_setting (
    site_id          INT PRIMARY KEY,
    site_name        VARCHAR(256),
    site_domain      VARCHAR(512),
    template_pc      VARCHAR(64),
    template_mobile  VARCHAR(64),
    default_storage  VARCHAR(16)  DEFAULT 'db',
    lang_default     VARCHAR(16)  DEFAULT 'zh',
    ad_config        JSONB,
    seo_config       JSONB,
    site_meta        JSONB
);

COMMENT ON TABLE site_setting IS '站点设置表（站点私有），每站点一行';
COMMENT ON COLUMN site_setting.default_storage IS '本站默认章节存储方式: db / fs / s3';
COMMENT ON COLUMN site_setting.ad_config IS '广告位配置（JSON）';
COMMENT ON COLUMN site_setting.seo_config IS 'SEO 全局配置（JSON）';
COMMENT ON COLUMN site_setting.site_meta IS '站点扩展元数据（JSON）';


-- ----------------------------------------------------------------------------
-- 14. 广告表 site_ad
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS site_ad (
    aid         BIGSERIAL NOT NULL,
    site_id     INT       NOT NULL,
    ad_position VARCHAR(64),
    ad_type     VARCHAR(32),
    ad_content  TEXT,
    is_active   BOOLEAN DEFAULT TRUE,
    start_at    TIMESTAMP WITH TIME ZONE,
    end_at      TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (aid, site_id)
);

COMMENT ON TABLE site_ad IS '广告投放表（站点私有）';

CREATE INDEX IF NOT EXISTS idx_ad_site_active ON site_ad (site_id, is_active);
CREATE INDEX IF NOT EXISTS idx_ad_time ON site_ad (site_id, start_at, end_at);


-- ============================================================================
-- 第三部分：全局表上的补充索引及外键参照
-- ============================================================================

-- FK constraints wrapped for idempotent re-runs
DO $$ BEGIN
    ALTER TABLE chapter_volume ADD CONSTRAINT fk_volume_bid FOREIGN KEY (bid) REFERENCES books (bid) ON DELETE CASCADE;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TABLE chapter_content ADD CONSTRAINT fk_chapter_bid FOREIGN KEY (bid) REFERENCES books (bid) ON DELETE CASCADE;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TABLE chapter_content ADD CONSTRAINT fk_chapter_vid FOREIGN KEY (vid) REFERENCES chapter_volume (vid) ON DELETE SET DEFAULT;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;


-- ============================================================================
-- 完成
-- ============================================================================

-- =========================================================================
-- Audit Fixes: missing tables and indexes from Day 1 audit
-- =========================================================================

-- translation_cache table (required by ai_translate/cache.py)
CREATE TABLE IF NOT EXISTS translation_cache (
    source_hash     VARCHAR(64) NOT NULL,
    source_lang     VARCHAR(16) NOT NULL DEFAULT 'zh',
    target_lang     VARCHAR(16) NOT NULL,
    source_text     TEXT,
    translated_text TEXT NOT NULL,
    hit_count       INT DEFAULT 1,
    char_count      INT DEFAULT 0,
    created_at      TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    expires_at      TIMESTAMP WITH TIME ZONE DEFAULT (NOW() + INTERVAL '30 days'),
    PRIMARY KEY (source_hash, target_lang)
);
CREATE INDEX IF NOT EXISTS idx_tc_expires ON translation_cache (expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tc_hitcount ON translation_cache (hit_count);

-- Index on site_setting.site_domain (critical for ResolveDomain performance)
CREATE INDEX IF NOT EXISTS idx_site_setting_domain ON site_setting (site_domain);

-- Composite unique index: partition key (bid) must be included for partitioned tables
-- UPSERT ON CONFLICT requires a unique constraint; use (bid, sourceurl) for correct routing
CREATE UNIQUE INDEX IF NOT EXISTS idx_books_sourceurl ON books (bid, sourceurl) WHERE sourceurl IS NOT NULL AND sourceurl != '';

-- FK constraints on private tables (idempotent)
DO $$ BEGIN ALTER TABLE site_favor ADD CONSTRAINT fk_favor_book FOREIGN KEY (bid) REFERENCES books(bid) ON DELETE CASCADE; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE site_favor ADD CONSTRAINT fk_favor_chapter FOREIGN KEY (cid) REFERENCES chapter_content(cid) ON DELETE CASCADE; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE site_readlog ADD CONSTRAINT fk_readlog_book FOREIGN KEY (bid) REFERENCES books(bid) ON DELETE CASCADE; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE site_readlog ADD CONSTRAINT fk_readlog_chapter FOREIGN KEY (cid) REFERENCES chapter_content(cid) ON DELETE CASCADE; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE site_comment ADD CONSTRAINT fk_comment_book FOREIGN KEY (bid) REFERENCES books(bid) ON DELETE CASCADE; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE site_comment ADD CONSTRAINT fk_comment_chapter FOREIGN KEY (cid) REFERENCES chapter_content(cid) ON DELETE CASCADE; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE seo_longword ADD CONSTRAINT fk_seo_book FOREIGN KEY (bid) REFERENCES books(bid) ON DELETE CASCADE; EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- Missing indexes on cid columns
CREATE INDEX IF NOT EXISTS idx_favor_cid ON site_favor (cid);
CREATE INDEX IF NOT EXISTS idx_readlog_cid ON site_readlog (cid);
CREATE INDEX IF NOT EXISTS idx_comment_cid ON site_comment (cid);

-- RLS fix: allow domain lookup before site context is set
DROP POLICY IF EXISTS site_setting_isolation ON site_setting;
CREATE POLICY site_setting_isolation ON site_setting
    FOR ALL
    USING (
        current_setting('app.current_site_id', true) IS NULL
        OR current_setting('app.current_site_id', true) = ''
        OR site_id = current_setting('app.current_site_id')::int
    )
    WITH CHECK (
        current_setting('app.current_site_id', true) IS NOT NULL
        AND current_setting('app.current_site_id', true) != ''
        AND site_id = current_setting('app.current_site_id')::int
    );

-- Fix file_md5: use VARCHAR instead of CHAR to avoid padding issues
ALTER TABLE chapter_content ALTER COLUMN file_md5 TYPE VARCHAR(64);

-- =========================================================================
-- Schema Extension: bridge tables/columns for application code compatibility
-- =========================================================================

-- ── Extend books table with code-expected columns ──────────────────────
ALTER TABLE books ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE books ADD COLUMN IF NOT EXISTS last_check_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE books ADD COLUMN IF NOT EXISTS check_interval_seconds INT DEFAULT 3600;
ALTER TABLE books ADD COLUMN IF NOT EXISTS novel_url VARCHAR(1024);

-- ── Extend chapter_content with code-expected columns ──────────────────
ALTER TABLE chapter_content ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW();
ALTER TABLE chapter_content ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW();

-- ── spider_site table (centralized crawl source registry) ─────────────
CREATE TABLE IF NOT EXISTS spider_site (
    site_id   SERIAL PRIMARY KEY,
    site_name VARCHAR(200) NOT NULL,
    site_url  VARCHAR(1000) NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- ── Extend spider_rule with code-expected columns ─────────────────────
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS site_id INT DEFAULT 0;
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS rule_type VARCHAR(32) DEFAULT 'xpath';
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS field_name VARCHAR(128);
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS rule_value TEXT;
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS element_attribute VARCHAR(64) DEFAULT '';
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS default_value TEXT DEFAULT '';
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS post_process VARCHAR(32) DEFAULT '';
ALTER TABLE spider_rule ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW();
CREATE INDEX IF NOT EXISTS idx_spider_rule_site ON spider_rule (site_id, is_active);

-- ── site_config table (fallback for makefile db-init) ─────────────────
CREATE TABLE IF NOT EXISTS site_config (
    site_id     SERIAL PRIMARY KEY,
    site_name   VARCHAR(200) NOT NULL,
    site_domain VARCHAR(500) NOT NULL,
    config_json JSONB DEFAULT '{}',
    is_active   BOOLEAN DEFAULT TRUE,
    created_at  TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at  TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- ── Compatibility VIEWs: map Jieqi names to code-expected names ──────

-- novel view (maps books table to code-expected novel columns)
CREATE OR REPLACE VIEW novel AS
SELECT
    bid         AS novel_id,
    bname       AS novel_name,
    author      AS author,
    picurl      AS cover_url,
    intro       AS description,
    CASE WHEN fullflag = 1 THEN 'completed' ELSE 'ongoing' END AS status,
    is_active   AS is_active,
    sortid      AS category,
    sourceurl   AS novel_url,
    lastupdate  AS updated_at,
    last_check_at AS last_check_at,
    check_interval_seconds AS check_interval_seconds,
    addtime     AS created_at
FROM books;

-- chapter view (maps chapter_content to code-expected chapter columns)
CREATE OR REPLACE VIEW chapter AS
SELECT
    cid            AS chapter_id,
    bid            AS novel_id,
    chapterorder   AS chapter_index,
    chaptername    AS chapter_name,
    file_path      AS chapter_url,
    storage_type   AS storage_type,
    addtime        AS created_at,
    lastmodify     AS updated_at
FROM chapter_content;

-- Drop ollama_config (replaced by LibreTranslate)
DROP TABLE IF EXISTS ollama_config;


-- =========================================================================
-- Round 4 fix: ai_trans_content TEXT → JSONB for Go handler compatibility
-- The Go code uses ai_trans_content->>$1 (JSONB operator) to extract per-language translations.
-- Using JSONB allows storing {lang_code: translated_text} key-value pairs.
-- =========================================================================
ALTER TABLE chapter_content ALTER COLUMN ai_trans_content TYPE JSONB USING 
    CASE WHEN ai_trans_content IS NOT NULL 
         THEN jsonb_build_object('default', ai_trans_content) 
         ELSE '{}'::jsonb 
    END;

-- Update VIEW to expose ai_trans_content correctly for JSONB queries.
--
-- NOTE: The "chapter" VIEW creates the following column aliases so Go API
-- handlers can use semantic names instead of the base table's abbreviated
-- column names (cid, bid, chapterorder, chaptername):
--
--   chapter_content column  |  VIEW alias       |  Used by handlers
--   ----------------------- | ----------------- | -------------------
--   cid                     |  chapter_id       |  handleChapterContent, handleTranslatedChapter, handleNovelCatalog
--   bid                     |  novel_id         |  handleNovelCatalog
--   chapterorder            |  chapter_index    |  handleNovelCatalog (ORDER BY)
--   chaptername             |  chapter_name     |  handleNovelCatalog
--
-- Queries that need columns NOT exposed by this VIEW (content,
-- ai_trans_content, etc.) must query the chapter_content table directly
-- using the base column names (cid, bid, chaptername).
DROP VIEW IF EXISTS chapter;
CREATE OR REPLACE VIEW chapter AS
SELECT
    cid            AS chapter_id,
    bid            AS novel_id,
    chapterorder   AS chapter_index,
    chaptername    AS chapter_name,
    file_path      AS chapter_url,
    storage_type   AS storage_type,
    addtime        AS created_at,
    lastmodify     AS updated_at
FROM chapter_content;


-- =========================================================================
-- Round 6 fixes: performance indexes
-- Composite index for Go API: SELECT ... FROM books WHERE is_active ORDER BY lastupdate
CREATE INDEX IF NOT EXISTS idx_books_active_updated ON books (is_active, lastupdate DESC) WHERE is_active = true;

-- Composite index for spider polling query
CREATE INDEX IF NOT EXISTS idx_books_spider_poll ON books (is_active, last_check_at ASC NULLS FIRST)
    WHERE sourceurl IS NOT NULL AND is_active = true;
