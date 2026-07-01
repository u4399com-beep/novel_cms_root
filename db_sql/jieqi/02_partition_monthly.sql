-- ============================================================================
-- 杰奇小说系统 — jq_chapter 按月分区版
-- 前置: 已执行 01_init_standard.sql 创建基础表结构
-- 适用: 章节量 > 1000万 的大型书库
-- ============================================================================

SET search_path TO jieqi;

-- ============================================================================
-- 按月创建分区函数 — 自动为未来12个月 + 历史24个月创建分区
-- ============================================================================
CREATE OR REPLACE FUNCTION jieqi.create_chapter_partitions(
    start_month DATE DEFAULT date_trunc('month', NOW()) - INTERVAL '24 months',
    end_month   DATE DEFAULT date_trunc('month', NOW()) + INTERVAL '12 months'
) RETURNS SETOF text AS $$
DECLARE
    cur_month   DATE := date_trunc('month', start_month);
    part_name   text;
    part_start  text;
    part_end    text;
    sql         text;
BEGIN
    WHILE cur_month < end_month LOOP
        part_name  := 'jq_chapter_' || to_char(cur_month, 'YYYY_MM');
        part_start := to_char(cur_month, 'YYYY-MM-DD');
        part_end   := to_char(cur_month + INTERVAL '1 month', 'YYYY-MM-DD');

        -- 如果分区不存在则创建
        IF NOT EXISTS (
            SELECT 1 FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'jieqi' AND c.relname = part_name
        ) THEN
            sql := format(
                'CREATE TABLE jieqi.%I PARTITION OF jieqi.jq_chapter
                 FOR VALUES FROM (%L) TO (%L)',
                part_name, part_start, part_end
            );
            EXECUTE sql;
            RETURN NEXT format('✅ Created: %s  [%s → %s]', part_name, part_start, part_end);
        ELSE
            RETURN NEXT format('⏭  Exists: %s', part_name);
        END IF;

        cur_month := cur_month + INTERVAL '1 month';
    END LOOP;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- 一键创建所有分区
-- ============================================================================
SELECT jieqi.create_chapter_partitions();

-- ============================================================================
-- 定时任务：每月1号自动创建下月分区（需 pg_cron 扩展）
-- ============================================================================
-- CREATE EXTENSION IF NOT EXISTS pg_cron;
-- SELECT cron.schedule(
--     'create-chapter-partition',
--     '0 2 1 * *',               -- 每月1号凌晨2点
--     'SELECT jieqi.create_chapter_partitions(
--         date_trunc(''month'', NOW() + INTERVAL ''1 month''),
--         date_trunc(''month'', NOW() + INTERVAL ''2 month'')
--     )'
-- );

-- ============================================================================
-- 分区统计信息
-- ============================================================================
SELECT
    schemaname || '.' || tablename AS partition_name,
    pg_size_pretty(pg_total_relation_size(schemaname || '.' || tablename)) AS size,
    n_live_tup AS estimated_rows
FROM pg_stat_user_tables
WHERE tablename LIKE 'jq_chapter_%'
ORDER BY tablename;

DO $$
DECLARE
    part_count int;
BEGIN
    SELECT count(*) INTO part_count
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'jieqi' AND c.relname LIKE 'jq_chapter_%';
    RAISE NOTICE '✅ jq_chapter 分区创建完成 — 共 % 个月分区', part_count;
END $$;
