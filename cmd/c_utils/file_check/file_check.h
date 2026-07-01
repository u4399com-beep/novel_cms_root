#ifndef FILE_CHECK_H
#define FILE_CHECK_H

#ifdef __cplusplus
extern "C" {
#endif

/* Error codes */
#define FC_OK                    0
#define FC_ERR_FILE_NOT_FOUND    1
#define FC_ERR_PERMISSION_DENIED 2
#define FC_ERR_INVALID_PARAM     3
#define FC_ERR_BUFFER_TOO_SMALL  4
#define FC_ERR_IO_ERROR          5
#define FC_ERR_MEMORY_ERROR      6
#define FC_ERR_MD5_MISMATCH      7
#define FC_ERR_DISK_LOW          8
#define FC_ERR_NOT_REGULAR       9
#define FC_ERR_PATH_TOO_LONG    10
#define FC_ERR_DIR_OPEN         11
#define FC_ERR_SCAN_FULL        12
#define FC_ERR_STAT_FAILED      13

#define FC_MD5_HEX_LEN 64

/*
 * Compute MD5 hash of the file at `filepath`.
 * `md5_out_64` must be at least 65 bytes (64 hex chars + null terminator).
 * Returns FC_OK on success.
 */
int file_md5(const char* filepath, char* md5_out_64);

/*
 * Scan `root_dir` recursively for files matching shell-style `pattern`
 * (e.g. "*.txt").  `pattern` supports *, ?, [seq].
 * `file_list` is an array of char* of size `max_files`.
 * On return, each entry points to a heap-allocated relative path string;
 * the caller must free each entry and the array itself.
 * `found_count` receives the number of files actually found.
 * Returns FC_ERR_SCAN_FULL if more than max_files matches exist,
 * but still populates up to max_files entries.
 */
int dir_scan(const char* root_dir, const char* pattern,
             char** file_list, int max_files, int* found_count);

/*
 * Verify that the MD5 of `filepath` matches `expected_md5`
 * (a 32-byte hex string, case-insensitive comparison).
 * Returns FC_OK if they match, FC_ERR_MD5_MISMATCH otherwise.
 */
int file_verify(const char* filepath, const char* expected_md5);

/*
 * Check disk space on the filesystem containing `mount_point`.
 * `total_kb`, `avail_kb`, `warn_threshold_kb` are pointers to output/input.
 * If `*warn_threshold_kb` > 0 and available space is below it,
 * returns FC_ERR_DISK_LOW after populating the values.
 * Otherwise returns FC_OK.
 */
int disk_space_check(const char* mount_point,
                     unsigned long* total_kb,
                     unsigned long* avail_kb,
                     unsigned long* warn_threshold_kb);

/*
 * Get file metadata.
 * `size_bytes` receives the file size.
 * `mod_time_iso8601` must be at least 21 bytes; receives UTC time
 * in the format "YYYY-MM-DDTHH:MM:SS" (20 chars + null).
 * Returns FC_OK on success.
 */
int file_stat(const char* filepath,
              unsigned long* size_bytes,
              char* mod_time_iso8601);

#ifdef __cplusplus
}
#endif

#endif /* FILE_CHECK_H */
