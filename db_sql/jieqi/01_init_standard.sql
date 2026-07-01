-- ============================================================================
-- 杰奇小说系统对标 PostgreSQL 一键初始化SQL — 标准版
-- 兼容: PostgreSQL 12+
-- 功能: 7核心表 + RLS行级安全 + BRIN索引 + 分区扩展点
-- ============================================================================

-- 1. 创建业务角色
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user LOGIN PASSWORD 'PLACEHOLDER_CHANGE_ME';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'admin_user') THEN
        CREATE ROLE admin_user LOGIN PASSWORD 'PLACEHOLDER_CHANGE_ME';
    END IF;
END $$;

-- 授权
GRANT CONNECT ON DATABASE current_database() TO app_user, admin_user;
CREATE SCHEMA IF NOT EXISTS jieqi;
GRANT USAGE ON SCHEMA jieqi TO app_user, admin_user;
SET search_path TO jieqi;

-- ============================================================================
-- 表1：小说分类表 jq_category
-- ============================================================================
-- Table managed by CREATE TABLE IF NOT EXISTS below
CREATE TABLE IF NOT EXISTS jq_category (
    id          BIGSERIAL PRIMARY KEY,
    cat_name    VARCHAR(100) NOT NULL,
    parent_id   BIGINT DEFAULT 0,
    sort        INT DEFAULT 0,
    status      SMALLINT DEFAULT 1,     -- 1启用 0禁用
    create_time TIMESTAMPTZ DEFAULT NOW(),
    update_time TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX idx_jq_category_parent ON jq_category(parent_id);
CREATE INDEX idx_jq_category_status ON jq_category(status);

ALTER TABLE jq_category ENABLE ROW LEVEL SECURITY;
CREATE POLICY policy_cat_admin ON jq_category TO admin_user USING (true) WITH CHECK (true);
CREATE POLICY policy_cat_app   ON jq_category TO app_user   USING (status = 1);

-- ============================================================================
-- 表2：会员表 jq_member
-- ============================================================================
-- Table managed by CREATE TABLE IF NOT EXISTS below
CREATE TABLE IF NOT EXISTS jq_member (
    id              BIGSERIAL PRIMARY KEY,
    username        VARCHAR(50) NOT NULL UNIQUE,
    password        VARCHAR(128) NOT NULL,
    email           VARCHAR(100),
    phone           VARCHAR(20),
    coin            DECIMAL(12,2) DEFAULT 0.00,
    vip_level       SMALLINT DEFAULT 0,
    status          SMALLINT DEFAULT 1,     -- 0封禁 1正常
    last_login_ip   VARCHAR(50),
    last_login_time TIMESTAMPTZ,
    create_time     TIMESTAMPTZ DEFAULT NOW(),
    update_time     TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX idx_jq_member_username ON jq_member(username);
CREATE INDEX idx_jq_member_phone    ON jq_member(phone);
CREATE INDEX idx_jq_member_status   ON jq_member(status);

ALTER TABLE jq_member ENABLE ROW LEVEL SECURITY;
CREATE POLICY policy_member_admin ON jq_member TO admin_user USING (true) WITH CHECK (true);
CREATE POLICY policy_member_self  ON jq_member TO app_user
    USING (id = current_setting('app_uid', true)::BIGINT);

-- ============================================================================
-- 表3：小说主表 jq_article
-- ============================================================================
-- Table managed by CREATE TABLE IF NOT EXISTS below
CREATE TABLE IF NOT EXISTS jq_article (
    id          BIGSERIAL PRIMARY KEY,
    cat_id      BIGINT DEFAULT NULL,
    book_name   VARCHAR(200) NOT NULL,
    author      VARCHAR(100) NOT NULL DEFAULT '',
    intro       TEXT,
    cover       VARCHAR(255),
    is_finish   SMALLINT DEFAULT 0,        -- 0连载 1完结
    status      SMALLINT DEFAULT 1,
    click_num   BIGINT DEFAULT 0,
    word_count  BIGINT DEFAULT 0,
    create_time TIMESTAMPTZ DEFAULT NOW(),
    update_time TIMESTAMPTZ DEFAULT NOW(),
    -- 扩展字段（兼容自研业务）
    source_url  VARCHAR(1024),
    source_name VARCHAR(128),
    tags        JSONB,
    storage_type VARCHAR(16) DEFAULT 'db',
    pinyin_slug VARCHAR(200),
    trans_prompt TEXT,
    book_meta   JSONB
);
CREATE INDEX idx_article_catid    ON jq_article(cat_id);
CREATE INDEX idx_article_bookname ON jq_article(book_name);
CREATE INDEX idx_article_status   ON jq_article(status, is_finish);
CREATE INDEX idx_article_click    ON jq_article(click_num DESC);
-- 扩展索引
CREATE INDEX idx_article_source   ON jq_article(source_name, source_url);
CREATE INDEX idx_article_pinyin   ON jq_article(pinyin_slug) WHERE pinyin_slug IS NOT NULL;
-- FK
ALTER TABLE jq_article ADD CONSTRAINT fk_article_cat
    FOREIGN KEY (cat_id) REFERENCES jq_category(id) ON DELETE SET NULL;

ALTER TABLE jq_article ENABLE ROW LEVEL SECURITY;
CREATE POLICY policy_art_admin ON jq_article TO admin_user USING (true) WITH CHECK (true);
CREATE POLICY policy_art_app   ON jq_article TO app_user   USING (status = 1);

-- ============================================================================
-- 表4：章节表 jq_chapter (核心高频表)
-- ============================================================================
-- Table managed by CREATE TABLE IF NOT EXISTS below
CREATE TABLE IF NOT EXISTS jq_chapter (
    id              BIGSERIAL,
    book_id         BIGINT NOT NULL,
    chapter_title   VARCHAR(255) NOT NULL,
    chapter_content TEXT,
    sort_num        INT DEFAULT 0,
    is_pay          SMALLINT DEFAULT 0,    -- 0免费 1付费
    price           DECIMAL(10,2) DEFAULT 0.00,
    status          SMALLINT DEFAULT 1,
    create_time     TIMESTAMPTZ DEFAULT NOW(),
    update_time     TIMESTAMPTZ DEFAULT NOW(),
    -- 扩展字段（兼容自研）
    source_foreign_text TEXT,
    ai_trans_content    TEXT,
    storage_type        VARCHAR(16) NOT NULL DEFAULT 'db',
    file_path           VARCHAR(1024),
    file_md5            VARCHAR(64),
    translate_meta      JSONB,
    PRIMARY KEY (id, create_time)          -- 含分区键
) PARTITION BY RANGE (create_time);

-- 联合索引 — 核心优化：按书+排序查章节
CREATE INDEX idx_chapter_bookid_sort ON jq_chapter(book_id, sort_num);
CREATE INDEX idx_chapter_pay_status   ON jq_chapter(is_pay, status);
CREATE INDEX idx_chapter_create_time  ON jq_chapter(create_time);
-- 扩展索引
CREATE INDEX idx_chapter_storage      ON jq_chapter(book_id, storage_type);
-- BRIN索引 — 适用于时间范围顺序扫描
CREATE INDEX idx_chapter_brin_time    ON jq_chapter USING BRIN (create_time)
    WITH (pages_per_range = 32);

-- FK
ALTER TABLE jq_chapter ADD CONSTRAINT fk_chapter_book
    FOREIGN KEY (book_id) REFERENCES jq_article(id) ON DELETE CASCADE;

ALTER TABLE jq_chapter ENABLE ROW LEVEL SECURITY;
CREATE POLICY policy_chapter_admin ON jq_chapter TO admin_user USING (true) WITH CHECK (true);
CREATE POLICY policy_chapter_app   ON jq_chapter TO app_user   USING (status = 1);

-- ============================================================================
-- 表5：收藏表 jq_favorite
-- ============================================================================
-- Table managed by CREATE TABLE IF NOT EXISTS below
CREATE TABLE IF NOT EXISTS jq_favorite (
    id          BIGSERIAL PRIMARY KEY,
    uid         BIGINT NOT NULL,
    book_id     BIGINT NOT NULL,
    create_time TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uk_uid_book UNIQUE(uid, book_id)
);
CREATE INDEX idx_fav_uid    ON jq_favorite(uid);
CREATE INDEX idx_fav_bookid ON jq_favorite(book_id);

ALTER TABLE jq_favorite ADD CONSTRAINT fk_fav_uid  FOREIGN KEY (uid)     REFERENCES jq_member(id)  ON DELETE CASCADE;
ALTER TABLE jq_favorite ADD CONSTRAINT fk_fav_book FOREIGN KEY (book_id) REFERENCES jq_article(id) ON DELETE CASCADE;

ALTER TABLE jq_favorite ENABLE ROW LEVEL SECURITY;
CREATE POLICY policy_fav_admin ON jq_favorite TO admin_user USING (true) WITH CHECK (true);
CREATE POLICY policy_fav_self  ON jq_favorite TO app_user
    USING (uid = current_setting('app_uid', true)::BIGINT);

-- ============================================================================
-- 表6：评论表 jq_comment
-- ============================================================================
-- Table managed by CREATE TABLE IF NOT EXISTS below
CREATE TABLE IF NOT EXISTS jq_comment (
    id          BIGSERIAL PRIMARY KEY,
    uid         BIGINT NOT NULL,
    book_id     BIGINT NOT NULL,
    content     TEXT NOT NULL,
    status      SMALLINT DEFAULT 1,         -- 0隐藏 1显示 2待审
    create_time TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX idx_comment_uid    ON jq_comment(uid);
CREATE INDEX idx_comment_bookid ON jq_comment(book_id);
CREATE INDEX idx_comment_status ON jq_comment(status);

ALTER TABLE jq_comment ADD CONSTRAINT fk_cmt_uid  FOREIGN KEY (uid)     REFERENCES jq_member(id)  ON DELETE CASCADE;
ALTER TABLE jq_comment ADD CONSTRAINT fk_cmt_book FOREIGN KEY (book_id) REFERENCES jq_article(id) ON DELETE CASCADE;

ALTER TABLE jq_comment ENABLE ROW LEVEL SECURITY;
CREATE POLICY policy_cmt_admin ON jq_comment TO admin_user USING (true) WITH CHECK (true);
CREATE POLICY policy_cmt_app   ON jq_comment TO app_user
    USING ((status = 1) OR uid = current_setting('app_uid', true)::BIGINT);

-- ============================================================================
-- 表7：充值订单 jq_order
-- ============================================================================
-- Table managed by CREATE TABLE IF NOT EXISTS below
CREATE TABLE IF NOT EXISTS jq_order (
    id          BIGSERIAL PRIMARY KEY,
    order_no    VARCHAR(64) NOT NULL UNIQUE,
    uid         BIGINT NOT NULL,
    pay_amount  DECIMAL(12,2) NOT NULL,
    coin_num    DECIMAL(12,2) NOT NULL,
    pay_status  SMALLINT DEFAULT 0,         -- 0待支付 1已支付 2失效
    pay_type    VARCHAR(32),
    create_time TIMESTAMPTZ DEFAULT NOW(),
    pay_time    TIMESTAMPTZ
);
CREATE INDEX idx_order_uid       ON jq_order(uid);
CREATE INDEX idx_order_paystatus ON jq_order(pay_status);
CREATE INDEX idx_order_createtime ON jq_order(create_time);

ALTER TABLE jq_order ADD CONSTRAINT fk_order_uid FOREIGN KEY (uid) REFERENCES jq_member(id) ON DELETE CASCADE;

ALTER TABLE jq_order ENABLE ROW LEVEL SECURITY;
CREATE POLICY policy_order_admin ON jq_order TO admin_user USING (true) WITH CHECK (true);
CREATE POLICY policy_order_self  ON jq_order TO app_user
    USING (uid = current_setting('app_uid', true)::BIGINT);

-- ============================================================================
-- 权限分配
-- ============================================================================
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA jieqi TO admin_user;
GRANT SELECT, INSERT, UPDATE ON jq_category, jq_article, jq_chapter, jq_favorite, jq_comment, jq_order, jq_member TO app_user;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA jieqi TO app_user, admin_user;

-- ============================================================================
-- 辅助函数：app_user 设置当前会话用户ID
-- 业务端每次连接执行: SELECT jieqi.set_app_uid(1001);
-- ============================================================================
CREATE OR REPLACE FUNCTION jieqi.set_app_uid(uid BIGINT) RETURNS void AS $$
BEGIN
    PERFORM set_config('app_uid', uid::text, false);
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;
GRANT EXECUTE ON FUNCTION jieqi.set_app_uid(BIGINT) TO app_user, admin_user;

-- ============================================================================
-- 完成提示
-- ============================================================================
DO $$
BEGIN
    RAISE NOTICE '✅ 杰奇初始化完成 — 7核心表 + RLS + BRIN + 分区 ready';
    RAISE NOTICE '   角色: app_user(业务)  admin_user(管理)';
    RAISE NOTICE '   使用: SELECT jieqi.set_app_uid(1001); 设置当前用户';
END $$;
