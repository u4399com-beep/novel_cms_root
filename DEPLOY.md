# Novel CMS — 生产部署详细说明书

## 目录
1. [系统要求](#系统要求)
2. [快速开始](#快速开始)
3. [架构说明](#架构说明)
4. [配置详解](#配置详解)
5. [部署步骤](#部署步骤)
6. [健康检查](#健康检查)
7. [运维命令](#运维命令)
8. [故障排查](#故障排查)
9. [性能调优](#性能调优)
10. [备份恢复](#备份恢复)

---

## 系统要求

| 资源 | 最低 | 推荐 |
|:---|:---:|:---:|
| CPU | 4核 | 8核+ |
| 内存 | 8GB | 16GB+ |
| 磁盘 | 50GB SSD | 200GB+ SSD |
| Docker | 24.0+ | 27.0+ |
| OS | Linux (amd64) | Linux (amd64) |

**依赖**：仅需 Docker + Docker Compose v2。无需安装 Go/Python/PostgreSQL。

---

## 快速开始

```bash
# 1. 克隆项目
cd /opt/novel-cms

# 2. 编辑密码（必须修改！）
vim .env.prod

# 3. 一键部署
chmod +x deploy.sh && ./deploy.sh

# 4. 验证
curl http://localhost:8080/health
```

**完成！** 4个服务自动启动并健康检查完成。

---

## 架构说明

```
                    ┌─────────────────┐
                    │   curl / 浏览器   │
                    └────────┬────────┘
                             │ :8080
                    ┌────────▼────────┐
                    │  Go API Server  │
                    │  (Chi Router)   │
                    │  Alpine ~15MB   │
                    └──┬────┬──────┬──┘
                       │    │      │
              ┌────────▼┐  ┌▼────┐ ┌▼──────────────┐
              │ PG 16   │  │Redis│ │ LibreTranslate │
              │ :5432   │  │:6379│ │ :5000          │
              │ 自动初始化│  │ 缓存 │ │ AI翻译 zh↔en  │
              └─────────┘  └─────┘ └───────────────┘
```

### 端口映射

| 服务 | 容器内 | 宿主机 | 用途 |
|:---|:---|:---|------|
| API | 8080 | `${API_PORT:-8080}` | REST API + 健康检查 |
| PostgreSQL | 5432 | `${PG_PORT:-5432}` | 数据库 |
| Redis | 6379 | `${REDIS_PORT:-6379}` | 缓存 |
| LibreTranslate | 5000 | `${LT_PORT:-5000}` | AI翻译 |

### 数据卷

| 卷名 | 路径 | 持久化 |
|:---|:---|:---:|
| `pg_data` | `/var/lib/postgresql/data` | ✅ |
| `redis_data` | `/data` | ✅ |
| `lt_models` | `/home/libretranslate/.local/share/argos-translate` | ✅ |
| `chapter_files` | `/data/chapter_file` | ✅ |
| `api_logs` | `/app/data/log` | ✅ |

---

## 配置详解

### .env.prod 必需变量

| 变量 | 说明 | 示例 |
|:---|:---|:---|
| `PG_PASSWORD` | **必须修改** — PG管理员密码 | `MyStr0ng!Pass` |
| `REDIS_PASSWORD` | **必须修改** — Redis密码 | `Redis!Pass123` |
| `PG_DATABASE` | 数据库名 | `novel_cms` |
| `PG_USER` | 数据库用户 | `novel_admin` |
| `API_PORT` | API端口 | `8080` |
| `LT_LANGUAGES` | LT加载语言 | `zh,en,ja,ko` |

### 数据库自动初始化

容器启动时自动按顺序执行：

```
01_schema.sql  → 17张表 + 34个索引 + FK约束 + 兼容VIEW
02_rls.sql     → RLS行级安全策略 + 角色权限
03_partitions.sql → books哈希分区 (8分区)
```

首次启动约5-10秒完成初始化。

### LibreTranslate 首次启动

首次启动需要下载翻译模型（约2-4分钟）。deploy.sh 会等待最多180秒。

---

## 部署步骤

### 全新部署

```bash
./deploy.sh
```

脚本自动完成：
1. ✅ 检查 Docker 环境
2. ✅ 创建 `.env` 配置
3. ✅ 拉取基础镜像
4. ✅ 构建 API 镜像
5. ✅ 启动全部服务
6. ✅ 等待健康检查通过
7. ✅ 打印访问地址

### 更新部署

```bash
# 拉取最新代码后
docker compose -f docker-compose.prod.yml build api
docker compose -f docker-compose.prod.yml up -d api
```

### 停止服务

```bash
# 停止（保留数据）
docker compose -f docker-compose.prod.yml down

# 停止并清除数据（危险！）
docker compose -f docker-compose.prod.yml down -v
```

---

## 健康检查

### 检查所有服务状态

```bash
docker compose -f docker-compose.prod.yml ps
```

输出示例：
```
NAME                   STATUS                    PORTS
novel-postgres         Up 2m (healthy)          0.0.0.0:5432->5432/tcp
novel-redis            Up 2m (healthy)          0.0.0.0:6379->6379/tcp
novel-libretranslate   Up 2m (healthy)          0.0.0.0:5000->5000/tcp
novel-api              Up 2m (healthy)          0.0.0.0:8080->8080/tcp
```

### API 健康检查

```bash
curl http://localhost:8080/health
# {"status":{"postgres":true,"redis":true},"service":"novel-cms"}

curl http://localhost:8080/metrics
# novel_cms_up{service="postgres"} 1
# novel_cms_up{service="redis"} 1
# novel_cms_up{service="api"} 1
```

### LibreTranslate 检查

```bash
curl http://localhost:5000/languages | python3 -m json.tool | head -20
```

---

## 运维命令

### 日志查看

```bash
# 全部服务
docker compose -f docker-compose.prod.yml logs -f

# 单个服务
docker compose -f docker-compose.prod.yml logs -f api
docker compose -f docker-compose.prod.yml logs -f postgres

# 最近100行
docker compose -f docker-compose.prod.yml logs --tail=100 api
```

### 进入容器

```bash
# API
docker exec -it novel-api sh

# PostgreSQL
docker exec -it novel-postgres psql -U novel_admin -d novel_cms

# Redis
docker exec -it novel-redis redis-cli -a "$REDIS_PASSWORD"
```

### 数据库操作

```bash
# 连接数据库
docker exec -it novel-postgres psql -U novel_admin -d novel_cms

# 查看表
\dt

# 查看表大小
SELECT tablename, pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) 
FROM pg_tables WHERE schemaname='public' ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC;

# 查看活动连接
SELECT pid, state, query FROM pg_stat_activity WHERE datname='novel_cms';
```

### 监控资源

```bash
# 容器资源使用
docker stats novel-api novel-postgres novel-redis novel-libretranslate

# 磁盘使用
docker system df
```

---

## 故障排查

### API 无法启动

```bash
# 查看日志
docker logs novel-api --tail=50

# 常见原因：
# 1. PG连接失败 → 检查 PG_PASSWORD 是否正确
# 2. Redis连接失败 → 检查 REDIS_PASSWORD 是否正确
# 3. 配置文件缺失 → 确保 config/ 目录存在
```

### PostgreSQL 连接失败

```bash
# 测试连接
docker exec novel-api curl -s http://postgres:5432  # 应返回空响应

# 从宿主机测试
psql -h localhost -p 5432 -U novel_admin -d novel_cms
```

### LibreTranslate 启动慢

```bash
# 查看LT日志
docker logs novel-libretranslate --tail=30

# 首次启动需要下载模型，等待2-5分钟
# 如需更多语言，修改 .env.prod 中 LT_LANGUAGES
```

### 端口冲突

```bash
# 检查端口占用
lsof -i :8080
lsof -i :5432

# 修改端口 → 编辑 .env 中 *_PORT 变量后重启
```

### 重置数据库

```bash
docker compose -f docker-compose.prod.yml down -v  # 删除卷
./deploy.sh  # 重新部署（自动重建数据库）
```

---

## 性能调优

### PostgreSQL

默认配置适用于4GB内存的开发环境。生产环境建议调整：

```yaml
# docker-compose.prod.yml 中 postgres.command:
--shared-buffers=1GB          # 25% 系统内存
--effective-cache-size=3GB   # 75% 系统内存
--work-mem=16MB              # 每个查询排序内存
--maintenance-work-mem=128MB # VACUUM 内存
--max-connections=100        # 最大连接数
```

### Redis

```yaml
# docker-compose.prod.yml 中 redis.command:
--maxmemory 512mb            # 根据可用内存调整
--maxmemory-policy allkeys-lru
```

### LibreTranslate

```yaml
# 翻译并发数
LT_WORKERS=4                 # 增加可提升翻译吞吐量
```

### API 水平扩展

```bash
# 扩展 API 实例
docker compose -f docker-compose.prod.yml up -d --scale api=3

# 在 API 前添加 Nginx 负载均衡（略）
```

---

## 备份恢复

### 备份数据库

```bash
# 完整备份
docker exec novel-postgres pg_dump -U novel_admin -d novel_cms \
  --format=custom --compress=9 --file=/tmp/backup_$(date +%Y%m%d).dump

docker cp novel-postgres:/tmp/backup_$(date +%Y%m%d).dump ./backups/

# WAL 连续归档（需配置 pg_connect.yaml）
```

### 恢复数据库

```bash
# 停止 API
docker compose -f docker-compose.prod.yml stop api

# 恢复
docker exec -i novel-postgres pg_restore -U novel_admin -d novel_cms \
  --clean --if-exists < ./backups/backup_20260701.dump

# 重启 API
docker compose -f docker-compose.prod.yml start api
```

### 备份章节文件

```bash
rsync -av /data/chapter_file/ /backup/chapter_files/
```

---

## 安全建议

1. **修改默认密码** — 部署前必须修改 `.env.prod` 中所有密码
2. **防火墙** — 仅对外开放 API 端口(8080)，PG/Redis/LT 端口仅内网访问
3. **TLS** — 生产环境在 API 前添加 Nginx/Caddy 做 SSL 终止
4. **定期更新** — 定期 `docker pull` 基础镜像获取安全补丁
5. **非root运行** — API 容器已配置非 root 用户(novel, UID 1000)
6. **RLS启用** — 数据库已启用行级安全策略，多租户数据自动隔离
