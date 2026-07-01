-- ============================================================================
-- PostgreSQL Row-Level Security (RLS) 策略
-- 为所有站点私有表开启行级安全，实现多租户数据隔离
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. 创建上下文设置函数
--    应用在获取连接后调用 set_site_context(site_id) 声明当前站点
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_site_context(site_id INT)
    RETURNS VOID
    LANGUAGE plpgsql
    SECURITY DEFINER
AS $$
BEGIN
    PERFORM set_config('app.current_site_id', site_id::text, false);
END;
$$;

COMMENT ON FUNCTION set_site_context(INT) IS '设置当前会话的站点上下文，RLS 策略据此过滤数据';


-- ----------------------------------------------------------------------------
-- 2. 辅助函数：获取当前站点 ID
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION current_site_id()
    RETURNS INT
    LANGUAGE plpgsql
    STABLE
AS $$
DECLARE
    sid text;
BEGIN
    sid := NULLIF(current_setting('app.current_site_id', true), '');
    IF sid IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN sid::int;
END;
$$;

COMMENT ON FUNCTION current_site_id() IS '在 RLS USING 子句中便捷获取 app.current_site_id';


-- ----------------------------------------------------------------------------
-- 3. 启用 RLS 并创建隔离策略
-- ----------------------------------------------------------------------------

-- 3.1 site_user
ALTER TABLE site_user ENABLE ROW LEVEL SECURITY;

CREATE POLICY IF NOT EXISTS site_user_isolation ON site_user
    FOR ALL
    USING (site_id = current_setting('app.current_site_id')::int)
    WITH CHECK (site_id = current_setting('app.current_site_id')::int);

COMMENT ON POLICY site_user_isolation ON site_user
    IS '按 site_id 隔离用户数据，每个站点只能读写自己的用户';


-- 3.2 site_favor
ALTER TABLE site_favor ENABLE ROW LEVEL SECURITY;

CREATE POLICY IF NOT EXISTS site_favor_isolation ON site_favor
    FOR ALL
    USING (site_id = current_setting('app.current_site_id')::int)
    WITH CHECK (site_id = current_setting('app.current_site_id')::int);

COMMENT ON POLICY site_favor_isolation ON site_favor
    IS '按 site_id 隔离收藏数据';


-- 3.3 site_readlog
ALTER TABLE site_readlog ENABLE ROW LEVEL SECURITY;

CREATE POLICY IF NOT EXISTS site_readlog_isolation ON site_readlog
    FOR ALL
    USING (site_id = current_setting('app.current_site_id')::int)
    WITH CHECK (site_id = current_setting('app.current_site_id')::int);

COMMENT ON POLICY site_readlog_isolation ON site_readlog
    IS '按 site_id 隔离阅读记录';


-- 3.4 site_comment
ALTER TABLE site_comment ENABLE ROW LEVEL SECURITY;

CREATE POLICY IF NOT EXISTS site_comment_isolation ON site_comment
    FOR ALL
    USING (site_id = current_setting('app.current_site_id')::int)
    WITH CHECK (site_id = current_setting('app.current_site_id')::int);

COMMENT ON POLICY site_comment_isolation ON site_comment
    IS '按 site_id 隔离评论数据';


-- 3.5 site_setting — policy defined in init_schema.sql (domain lookup safe version)
ALTER TABLE site_setting ENABLE ROW LEVEL SECURITY;
-- site_setting_isolation policy is created in init_schema.sql with null-safe domain lookup


-- 3.6 site_ad
ALTER TABLE site_ad ENABLE ROW LEVEL SECURITY;

CREATE POLICY IF NOT EXISTS site_ad_isolation ON site_ad
    FOR ALL
    USING (site_id = current_setting('app.current_site_id')::int)
    WITH CHECK (site_id = current_setting('app.current_site_id')::int);

COMMENT ON POLICY site_ad_isolation ON site_ad
    IS '按 site_id 隔离广告数据';


-- ----------------------------------------------------------------------------
-- 4. 权限授予
--    应用账号 app_user 对私有表只能通过 RLS 访问
-- ----------------------------------------------------------------------------

-- 创建应用角色（如不存在）
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user WITH LOGIN PASSWORD NULL;
    END IF;
END
$$;

-- 全局表：授予完整读写权限
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_user;

-- 序列权限（BIGSERIAL / SEQUENCE 需要）
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO app_user;

-- 函数权限
GRANT EXECUTE ON FUNCTION set_site_context(INT) TO app_user;
GRANT EXECUTE ON FUNCTION current_site_id()      TO app_user;

-- 未来新表的默认权限
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE ON SEQUENCES TO app_user;


-- ============================================================================
-- 使用示例（注释，供应用参考）：
--
--   -- 应用获取连接后立即执行：
--   SELECT set_site_context(1);
--
--   -- 此后所有对 site_* 表的查询自动过滤：
--   SELECT * FROM site_user;  -- 仅返回 site_id=1 的行
--   INSERT INTO site_user (site_id, username, ...) VALUES (1, 'foo', ...);
--   -- INSERT 也必须携带正确的 site_id，否则被 WITH CHECK 拒绝
-- ============================================================================
