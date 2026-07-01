// Site Filter — middleware and resolver for site_id isolation.
// Resolves HTTP Host header → site_id, injects into context and PG session.

package site_filter

import (
	"context"
	"errors"
	"net"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/redis/go-redis/v9"
	"github.com/rs/zerolog"
)

type contextKey string

const SiteIDKey contextKey = "site_id"

type SiteResolver struct {
	pg    *pgxpool.Pool
	redis *redis.Client
	log   *zerolog.Logger
	cache map[string]siteEntry
	mu    sync.RWMutex
}

type siteEntry struct {
	siteID    int
	expiresAt time.Time
}

func NewSiteResolver(pg *pgxpool.Pool, redis *redis.Client, log *zerolog.Logger) *SiteResolver {
	return &SiteResolver{pg: pg, redis: redis, log: log, cache: make(map[string]siteEntry)}
}

func (sr *SiteResolver) ResolveDomain(ctx context.Context, host string) (int, error) {
	if h, _, err := net.SplitHostPort(host); err == nil { host = h }
	host = strings.ToLower(strings.TrimSpace(host))
	if host == "" {
		return 0, nil
	}

	sr.mu.RLock()
	if e, ok := sr.cache[host]; ok && time.Now().Before(e.expiresAt) { sr.mu.RUnlock(); return e.siteID, nil }
	sr.mu.RUnlock()

	if sr.redis != nil {
		if v, err := sr.redis.Get(ctx, "site:domain:"+host).Result(); err == nil {
			if id, err := strconv.Atoi(v); err == nil && id > 0 {
				sr.cacheSet(host, id); return id, nil
			}
		}
	}

	var siteID int
	err := sr.pg.QueryRow(ctx, "SELECT site_id FROM site_setting WHERE site_domain=$1 AND (site_meta->>'is_active')::boolean=true LIMIT 1", host).Scan(&siteID)
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			return 0, nil
		}
		sr.log.Error().Err(err).Str("host", host).Msg("DB error resolving domain")
		return 0, nil
	}
	if sr.redis != nil { sr.redis.Set(ctx, "site:domain:"+host, siteID, 10*time.Minute) }
	sr.cacheSet(host, siteID)
	return siteID, nil
}

func (sr *SiteResolver) Middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		siteID, err := sr.ResolveDomain(r.Context(), r.Host)
		if err != nil {
			sr.log.Warn().Err(err).Str("host", r.Host).Msg("domain resolve failed")
		}
		ctx := context.WithValue(r.Context(), SiteIDKey, siteID)
		if siteID > 0 {
			// is_local=false means session-level; AfterConnect resets it on pool return
			if _, execErr := sr.pg.Exec(ctx, "SELECT set_config('app.current_site_id',$1,false)", strconv.Itoa(siteID)); execErr != nil {
				sr.log.Error().Err(execErr).Int("site_id", siteID).Msg("CRITICAL: RLS context set failed")
			}
		} else {
			// Clear any stale session-level site_id from previous pooled connection
			sr.pg.Exec(ctx, "SELECT set_config('app.current_site_id','',false)")
		}
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

func GetSiteID(r *http.Request) int {
	if id, ok := r.Context().Value(SiteIDKey).(int); ok { return id }
	return 0
}

func (sr *SiteResolver) cacheSet(host string, id int) {
	sr.mu.Lock(); sr.cache[host] = siteEntry{siteID: id, expiresAt: time.Now().Add(5 * time.Minute)}; sr.mu.Unlock()
}
