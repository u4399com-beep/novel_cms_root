package config

import (
	"fmt"
	"os"
	"path/filepath"
	"time"

	"gopkg.in/yaml.v3"
)

// ---------------------------------------------------------------------------
// Global config
// ---------------------------------------------------------------------------

type ServerConfig struct {
	Host           string `yaml:"host"`
	Port           int    `yaml:"port"`
	ReadTimeout    int    `yaml:"read_timeout"`
	WriteTimeout   int    `yaml:"write_timeout"`
	MaxHeaderBytes int    `yaml:"max_header_bytes"`
}

type StorageConfig struct {
	DefaultType        string `yaml:"default_type"`
	FileRootPath       string `yaml:"file_root_path"`
	MD5CheckEnabled    bool   `yaml:"md5_check_enabled"`
	AutoRepairEnabled  bool   `yaml:"auto_repair_enabled"`
}

type SpiderConfig struct {
	Enabled           bool     `yaml:"enabled"`
	PythonSpiderURL   string   `yaml:"python_spider_url"`
	MaxConcurrentTasks int     `yaml:"max_concurrent_tasks"`
	DefaultDelay      float64  `yaml:"default_delay"`
	MaxRetries        int      `yaml:"max_retries"`
	ProxyList         []string `yaml:"proxy_list"`
}

type AITranslateConfig struct {
	Enabled           bool   `yaml:"enabled"`
	LibreTranslateURL string `yaml:"libretranslate_url"`
	APIKey            string `yaml:"api_key"`
	MaxConcurrent     int    `yaml:"max_concurrent"`
	BatchSize         int    `yaml:"batch_size"`
	SourceLang        string `yaml:"source_lang"`
	RetryAttempts     int    `yaml:"retry_attempts"`
}

type CacheConfig struct {
	RedisURL         string `yaml:"redis_url"`
	ChapterTTL       int    `yaml:"chapter_ttl"`
	TranslationTTL   int    `yaml:"translation_ttl"`
	SiteConfigTTL    int    `yaml:"site_config_ttl"`
}

type SecurityConfig struct {
	EncryptKeyPath        string   `yaml:"encrypt_key_path"`
	AllowedFileExtensions []string `yaml:"allowed_file_extensions"`
	MaxUploadSizeMB       int      `yaml:"max_upload_size_mb"`
}

type RateLimitGlobalConfig struct {
	Enabled            bool `yaml:"enabled"`
	RequestsPerSecond  int  `yaml:"requests_per_second"`
	Burst              int  `yaml:"burst"`
	PerIP              struct {
		Enabled           bool `yaml:"enabled"`
		RequestsPerSecond int  `yaml:"requests_per_second"`
		Burst             int  `yaml:"burst"`
	} `yaml:"per_ip"`
}

type LogConfig struct {
	Level    string `yaml:"level"`
	Format   string `yaml:"format"`
	Output   string `yaml:"output"`
	FilePath string `yaml:"file_path"`
}

type GlobalConfig struct {
	Server      ServerConfig          `yaml:"server"`
	Storage     StorageConfig         `yaml:"storage"`
	Spider      SpiderConfig          `yaml:"spider"`
	AITranslate AITranslateConfig     `yaml:"ai_translate"`
	Cache       CacheConfig           `yaml:"cache"`
	Security    SecurityConfig        `yaml:"security"`
	RateLimit   RateLimitGlobalConfig `yaml:"rate_limit"`
	PGSSLMode   string                `yaml:"pg_sslmode"`
	Log         LogConfig             `yaml:"log"`
}

// ---------------------------------------------------------------------------
// Site default config
// ---------------------------------------------------------------------------

type AdConfig struct {
	Header       string `yaml:"header"`
	Sidebar      string `yaml:"sidebar"`
	ContentTop   string `yaml:"content_top"`
	ContentBottom string `yaml:"content_bottom"`
	Footer       string `yaml:"footer"`
}

type SEOConfig struct {
	Title                  string `yaml:"title"`
	Description            string `yaml:"description"`
	Keywords               string `yaml:"keywords"`
	BaiduSiteVerification  string `yaml:"baidu_site_verification"`
	GoogleSiteVerification string `yaml:"google_site_verification"`
}

type FeaturesConfig struct {
	MIPEnabled         bool `yaml:"mip_enabled"`
	CommentEnabled     bool `yaml:"comment_enabled"`
	RegistrationEnabled bool `yaml:"registration_enabled"`
	VIPEnabled         bool `yaml:"vip_enabled"`
}

type SiteDefaultConfig struct {
	SiteName       string         `yaml:"site_name"`
	SiteDomain     string         `yaml:"site_domain"`
	TemplatePC     string         `yaml:"template_pc"`
	TemplateMobile string         `yaml:"template_mobile"`
	DefaultStorage string         `yaml:"default_storage"`
	LangDefault    string         `yaml:"lang_default"`
	AdConfig       AdConfig       `yaml:"ad_config"`
	SEOConfig      SEOConfig      `yaml:"seo_config"`
	Features       FeaturesConfig `yaml:"features"`
}

// ---------------------------------------------------------------------------
// LibreTranslate config
// ---------------------------------------------------------------------------

type RateLimitConfig struct {
	MaxRequestsPerMinute int `yaml:"max_requests_per_minute"`
	CooldownSeconds      int `yaml:"cooldown_seconds"`
}

type LibreTranslateConfig struct {
	Endpoint              string          `yaml:"endpoint"`
	APIKey                string          `yaml:"api_key"`
	SourceLang            string          `yaml:"source_lang"`
	TargetLanguages       []string        `yaml:"target_languages"`
	MaxCharsPerRequest    int             `yaml:"max_chars_per_request"`
	ChunkOverlap          int             `yaml:"chunk_overlap"`
	RetryAttempts         int             `yaml:"retry_attempts"`
	RateLimit             RateLimitConfig `yaml:"rate_limit"`
	TranslateWordListPath string          `yaml:"translate_word_list_path"`
	CacheTTLDays          int             `yaml:"cache_ttl_days"`
}

// ---------------------------------------------------------------------------
// PG connect config
// ---------------------------------------------------------------------------

type PoolConfig struct {
	MaxConnections     int    `yaml:"max_connections"`
	MinConnections     int    `yaml:"min_connections"`
	MaxIdleTime        string `yaml:"max_idle_time"`
	MaxLifetime        string `yaml:"max_lifetime"`
	HealthCheckPeriod  string `yaml:"health_check_period"`
}

type BackupConfig struct {
	Enabled           bool   `yaml:"enabled"`
	PGDumpPath        string `yaml:"pg_dump_path"`
	BackupDir         string `yaml:"backup_dir"`
	FullBackupCron    string `yaml:"full_backup_cron"`
	WALArchiveEnabled bool   `yaml:"wal_archive_enabled"`
	RetentionDays     int    `yaml:"retention_days"`
}

type PGConnectConfig struct {
	Host     string       `yaml:"host"`
	Port     int          `yaml:"port"`
	DBName   string       `yaml:"dbname"`
	User     string       `yaml:"user"`
	Password string       `yaml:"password"`
	SSLMode  string       `yaml:"sslmode"`
	Pool     PoolConfig   `yaml:"pool"`
	Backup   BackupConfig `yaml:"backup"`
}

// ---------------------------------------------------------------------------
// Config loader
// ---------------------------------------------------------------------------

type Config struct {
	Global        GlobalConfig
	SiteDefault   SiteDefaultConfig
	LibreTranslate LibreTranslateConfig
	PGConnect     PGConnectConfig

	// Derived
	ConfigDir string
}

func Load(configDir string) (*Config, error) {
	cfg := &Config{ConfigDir: configDir}

	// Load global.yaml
	if err := loadYAML(filepath.Join(configDir, "global.yaml"), &cfg.Global); err != nil {
		return nil, fmt.Errorf("failed to load global.yaml: %w", err)
	}

	// Load site_default.yaml
	if err := loadYAML(filepath.Join(configDir, "site_default.yaml"), &cfg.SiteDefault); err != nil {
		return nil, fmt.Errorf("failed to load site_default.yaml: %w", err)
	}

	// Load libretranslate.yaml
	if err := loadYAML(filepath.Join(configDir, "libretranslate.yaml"), &cfg.LibreTranslate); err != nil {
		return nil, fmt.Errorf("failed to load libretranslate.yaml: %w", err)
	}

	// Load pg_connect.yaml
	if err := loadYAML(filepath.Join(configDir, "pg_connect.yaml"), &cfg.PGConnect); err != nil {
		return nil, fmt.Errorf("failed to load pg_connect.yaml: %w", err)
	}

	return cfg, nil
}

func loadYAML(path string, out interface{}) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return fmt.Errorf("read file: %w", err)
	}
	if err := yaml.Unmarshal(data, out); err != nil {
		return fmt.Errorf("parse yaml: %w", err)
	}
	return nil
}

// ---------------------------------------------------------------------------
// PG DSN builder
// ---------------------------------------------------------------------------

func (p *PGConnectConfig) DSN() string {
	return fmt.Sprintf(
		"host=%s port=%d dbname=%s user=%s password=%s sslmode=%s",
		p.Host, p.Port, p.DBName, p.User, p.Password, p.SSLMode,
	)
}

func (p *PGConnectConfig) PoolMaxIdleTime() time.Duration {
	d, err := time.ParseDuration(p.Pool.MaxIdleTime)
	if err != nil {
		return 30 * time.Minute
	}
	return d
}

func (p *PGConnectConfig) PoolMaxLifetime() time.Duration {
	d, err := time.ParseDuration(p.Pool.MaxLifetime)
	if err != nil {
		return 1 * time.Hour
	}
	return d
}

func (p *PGConnectConfig) PoolHealthCheckPeriod() time.Duration {
	d, err := time.ParseDuration(p.Pool.HealthCheckPeriod)
	if err != nil {
		return 1 * time.Minute
	}
	return d
}
