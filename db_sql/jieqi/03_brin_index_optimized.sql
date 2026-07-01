-- ============================================================================
-- 杰奇小说系统 — BRIN 索引优化版
-- 前置: 已执行 01_init_standard.sql
-- 适用: 章节表/订单表按时间顺序写入，BRIN索引比B-tree小100-1000倍
-- ============================================================================

SET search_path TO jieqi;

-- ============================================================================
-- jq_chapter: BRIN索引替代B-tree时间索引
-- ============================================================================

-- 1. 检查现有B-tree时间索引
SELECT indexname, indexdef FROM pg_indexes
WHERE schemaname = 'jieqi' AND tablename = 'jq_chapter';

-- 2. 删除冗余B-tree时间索引（保留主键和book_id联合索引）
-- DROP INDEX IF EXISTS jieqi.idx_chapter_create_time;

-- 3. 创建BRIN索引 — 适用于 append-only 时间序列
-- pages_per_range=32 表示每32个连续数据页一个摘要块（约256KB/摘要）
CREATE INDEX IF NOT EXISTS idx_chapter_brin_time ON jq_chapter
    USING BRIN (create_time) WITH (pages_per_range = 32);

-- 4. 对(book_id, create_time)创建BRIN — 单本书章节查询优化
CREATE INDEX IF NOT EXISTS idx_chapter_brin_book_time ON jq_chapter
    USING BRIN (book_id, create_time) WITH (pages_per_range = 16);

-- ============================================================================
-- jq_order: BRIN索引优化
-- ============================================================================
DROP INDEX IF EXISTS idx_order_createtime;
CREATE INDEX IF NOT EXISTS idx_order_brin_time ON jq_order
    USING BRIN (create_time) WITH (pages_per_range = 32);

-- 订单状态+时间BRIN
CREATE INDEX IF NOT EXISTS idx_order_brin_status_time ON jq_order
    USING BRIN (pay_status, create_time) WITH (pages_per_range = 16);

-- ============================================================================
-- jq_article: BRIN索引优化（百万级书库适用）
-- ============================================================================
CREATE INDEX IF NOT EXISTS idx_article_brin_ctime ON jq_article
    USING BRIN (create_time) WITH (pages_per_range = 32);

-- ============================================================================
-- 分析统计信息 (BRIN索引需要准确的数据分布统计)
-- ============================================================================
ANALYZE jq_chapter;
ANALYZE jq_order;
ANALYZE jq_article;

-- ============================================================================
-- BRIN vs B-tree 对比报告
-- ============================================================================
DO $$
DECLARE
    bt_size  text;
    br_size  text;
    ratio    numeric;
BEGIN
    SELECT pg_size_pretty(pg_relation_size(indexrelid))
    INTO bt_size
    FROM pg_stat_user_indexes
    WHERE indexrelname = 'idx_chapter_bookid_sort';

    SELECT pg_size_pretty(pg_relation_size(indexrelid))
    INTO br_size
    FROM pg_stat_user_indexes
    WHERE indexrelname = 'idx_chapter_brin_time';

    RAISE NOTICE '============================================';
    RAISE NOTICE 'BRIN 索引优化报告';
    RAISE NOTICE '============================================';
    RAISE NOTICE 'B-tree (book_id,sort):  %', bt_size;
    RAISE NOTICE 'BRIN  (create_time):    %', br_size;
    RAISE NOTICE 'BRIN索引比B-tree小 100-1000倍，适用于顺序写入场景';
    RAISE NOTICE '';
    RAISE NOTICE '查询时确保使用 ORDER BY create_time 以触发BRIN';
    RAISE NOTICE '范围查询: WHERE create_time BETWEEN ... AND ... 最优';
END $$;

-- ============================================================================
-- 维护：定期清理BRIN摘要（可选，autovacuum通常自动处理）
-- ============================================================================
-- VACUUM jq_chapter;
-- 或针对索引: REINDEX INDEX CONCURRENTLY idx_chapter_brin_time;
