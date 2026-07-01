-- ============================================================================
-- books 表哈希分区子表创建（8 个分区）
-- 必须在执行 init_schema.sql 之后运行
-- 哈希分区键: bid  分区数: 8（模 8）
-- ============================================================================

-- 分区 p0 — 余数 0
CREATE TABLE books_p0 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 0);

-- 分区 p1 — 余数 1
CREATE TABLE books_p1 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 1);

-- 分区 p2 — 余数 2
CREATE TABLE books_p2 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 2);

-- 分区 p3 — 余数 3
CREATE TABLE books_p3 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 3);

-- 分区 p4 — 余数 4
CREATE TABLE books_p4 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 4);

-- 分区 p5 — 余数 5
CREATE TABLE books_p5 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 5);

-- 分区 p6 — 余数 6
CREATE TABLE books_p6 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 6);

-- 分区 p7 — 余数 7
CREATE TABLE books_p7 PARTITION OF books
    FOR VALUES WITH (modulus 8, remainder 7);

-- ============================================================================
-- 验证分区是否创建成功
-- ============================================================================

-- 查看所有分区及行数
SELECT
    n.nspname  AS schema_name,
    c.relname  AS partition_name,
    c.reltuples::bigint AS estimated_rows
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relispartition
  AND c.relkind = 'r'
ORDER BY c.relname;

-- 查看分区边界
SELECT
    relname,
    pg_get_expr(relpartbound, oid) AS partition_bound
FROM pg_class
WHERE relispartition
ORDER BY relname;
