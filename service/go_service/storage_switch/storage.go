// Dual Storage Dispatcher — routes chapter content between DB and file storage.
// Priority: book override → site default → global config.
// File layout: /data/chapter_file/{bid%10000}/{cid%8}/{cid}.{suffix}

package storage_switch

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/rs/zerolog"
)

const (
	StorageDB   = "db"
	StorageFile = "fs"
)

type StorageDispatcher struct {
	pg         *pgxpool.Pool
	log        *zerolog.Logger
	fileRoot   string
	globalType string
	siteCache  map[int]string
	bookCache  map[int64]string
	mu         sync.RWMutex
}

func NewStorageDispatcher(pg *pgxpool.Pool, fileRoot, globalType string, log *zerolog.Logger) *StorageDispatcher {
	return &StorageDispatcher{
		pg: pg, log: log, fileRoot: fileRoot, globalType: globalType,
		siteCache: make(map[int]string), bookCache: make(map[int64]string),
	}
}

func (sd *StorageDispatcher) ResolveStorage(ctx context.Context, bid int64, siteID int) string {
	sd.mu.RLock()
	if st, ok := sd.bookCache[bid]; ok {
		sd.mu.RUnlock()
		return st
	}
	sd.mu.RUnlock()

	var st string
	err := sd.pg.QueryRow(ctx, "SELECT COALESCE(storage_type,'') FROM books WHERE bid=$1", bid).Scan(&st)
	if err == nil && st != "" {
		sd.mu.Lock()
		sd.bookCache[bid] = st
		sd.mu.Unlock()
		return st
	}
	if err != nil {
		sd.log.Warn().Err(err).Int64("bid", bid).Msg("DB error resolving book storage, falling through to site check")
	}

	sd.mu.RLock()
	if st, ok := sd.siteCache[siteID]; ok {
		sd.mu.RUnlock()
		if st != "" { return st }
	} else { sd.mu.RUnlock() }

	var sst string
	_ = sd.pg.QueryRow(ctx, "SELECT COALESCE(default_storage,'') FROM site_setting WHERE site_id=$1", siteID).Scan(&sst)
	if sst != "" {
		sd.mu.Lock()
		sd.siteCache[siteID] = sst
		sd.mu.Unlock()
		return sst
	}
	return sd.globalType
}

func (sd *StorageDispatcher) SaveChapter(ctx context.Context, bid, cid int64, content string, siteID int, isTranslation bool) (storageType, filePath string, err error) {
	storageType = sd.ResolveStorage(ctx, bid, siteID)
	if storageType == StorageFile {
		filePath, err = sd.writeFile(ctx, bid, cid, content, isTranslation)
		if err != nil { sd.log.Warn().Err(err).Int64("cid", cid).Msg("file write failed, fallback to DB"); storageType = StorageDB; filePath = "" }
	}
	if storageType == StorageDB {
		if isTranslation {
			_, err = sd.pg.Exec(ctx, `UPDATE chapter_content SET ai_trans_content=$1,storage_type=$2,file_path=NULL WHERE cid=$3`, content, StorageDB, cid)
		} else {
			_, err = sd.pg.Exec(ctx, `UPDATE chapter_content SET content=$1,storage_type=$2,file_path=NULL WHERE cid=$3`, content, StorageDB, cid)
		}
	}
	return
}

func (sd *StorageDispatcher) ReadChapter(ctx context.Context, cid int64, storageType, filePath string, isTranslation bool) (string, error) {
	if storageType == StorageFile && filePath != "" { return sd.readFile(filePath) }
	var content string
	var err error
	if isTranslation {
		err = sd.pg.QueryRow(ctx, `SELECT COALESCE(ai_trans_content, '{}'::jsonb) FROM chapter_content WHERE cid=$1`, cid).Scan(&content)
	} else {
		err = sd.pg.QueryRow(ctx, `SELECT COALESCE(content,'') FROM chapter_content WHERE cid=$1`, cid).Scan(&content)
	}
	return content, err
}

func (sd *StorageDispatcher) buildFilePath(bid, cid int64, isTranslation bool) string {
	suffix := ".source.txt"
	if isTranslation { suffix = ".trans.txt" }
	return filepath.Join(sd.fileRoot, fmt.Sprintf("%04d", bid%10000), fmt.Sprintf("%d", cid%8), fmt.Sprintf("%d%s", cid, suffix))
}

func (sd *StorageDispatcher) writeFile(ctx context.Context, bid, cid int64, content string, isTranslation bool) (string, error) {
	fp := sd.buildFilePath(bid, cid, isTranslation)
	if err := os.MkdirAll(filepath.Dir(fp), 0755); err != nil { return "", err }
	if err := os.WriteFile(fp, []byte(content), 0644); err != nil {
		os.Remove(fp) // clean up partial/empty file on write failure
		return "", err
	}
	_, err := sd.pg.Exec(ctx, "UPDATE chapter_content SET storage_type=$1,file_path=$2 WHERE cid=$3", StorageFile, fp, cid)
	if err != nil {
		os.Remove(fp) // clean up orphaned file — DB metadata update failed
	}
	return fp, err
}

func (sd *StorageDispatcher) readFile(fp string) (string, error) {
	// Path traversal protection: ensure file is within the configured root directory
	clean := filepath.Clean(fp)
	root := filepath.Clean(sd.fileRoot) + string(os.PathSeparator)
	if !strings.HasPrefix(clean, root) {
		return "", fmt.Errorf("path traversal blocked: %s not under %s", fp, sd.fileRoot)
	}
	data, err := os.ReadFile(clean)
	if err != nil { return "", err }
	return string(data), nil
}

func (sd *StorageDispatcher) InvalidateBookCache(bid int64) { sd.mu.Lock(); delete(sd.bookCache, bid); sd.mu.Unlock() }
func (sd *StorageDispatcher) InvalidateSiteCache(sid int)  { sd.mu.Lock(); delete(sd.siteCache, sid); sd.mu.Unlock() }
