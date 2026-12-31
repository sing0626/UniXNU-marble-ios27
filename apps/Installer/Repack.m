// SPDX-License-Identifier: AGPL-3.0-or-later
#import <Foundation/Foundation.h>
#include <errno.h>
#include <sys/stat.h>
#include <stdio.h>
#include <unistd.h>

struct archive; struct archive_entry;
extern struct archive *archive_read_new(void);
extern int archive_read_support_format_zip(struct archive *);
extern int archive_read_open_filename(struct archive *, const char *, size_t);
extern int archive_read_next_header(struct archive *, struct archive_entry **);
extern const char *archive_entry_pathname(struct archive_entry *);
extern mode_t archive_entry_filetype(struct archive_entry *);
extern mode_t archive_entry_perm(struct archive_entry *);
extern const char *archive_entry_symlink(struct archive_entry *);
extern ssize_t archive_read_data(struct archive *, void *, size_t);
extern const char *archive_error_string(struct archive *);
extern int archive_read_free(struct archive *);
extern int installer_sign(const char *, const char *, const char *, char *, size_t);

#ifdef REPACK_TEST
extern struct archive *archive_write_new(void);
extern void archive_entry_set_size(struct archive_entry *, int64_t);
extern int archive_write_set_format_zip(struct archive *);
extern int archive_write_set_options(struct archive *, const char *);
extern int archive_write_open_filename(struct archive *, const char *);
extern int archive_write_header(struct archive *, struct archive_entry *);
extern ssize_t archive_write_data(struct archive *, const void *, size_t);
extern int archive_write_finish_entry(struct archive *);
extern int archive_write_close(struct archive *);
extern int archive_write_free(struct archive *);
extern NSDictionary *PackageInfo(NSURL *);
#endif

static struct archive *Reader(NSURL *url) {
    struct archive *a = archive_read_new();
    if (!a) return NULL;
    if (archive_read_support_format_zip(a) || archive_read_open_filename(a, url.fileSystemRepresentation, 65536)) {
        archive_read_free(a);
        return NULL;
    }
    return a;
}

static BOOL IsSafeRelativePath(NSString *rel) {
    if (!rel.length || [rel hasPrefix:@"/"]) return NO;
    for (NSString *part in rel.pathComponents) {
        if ([part isEqualToString:@".."]) return NO;
    }
    return YES;
}

// Extract the .ipa directly with libarchive so IXAppInstallCoordinator receives an
// already-extracted .app bundle URL, completely bypassing MIBOMWrapper ENOENT failures.
NSString *ExtractBundle(NSURL *source, NSURL *destDir, NSURL * __autoreleasing *outAppURL) {
    if (outAppURL) *outAppURL = nil;
    NSFileManager *fm = NSFileManager.defaultManager;
    [fm removeItemAtURL:destDir error:nil];
    NSError *dirErr = nil;
    if (![fm createDirectoryAtURL:destDir withIntermediateDirectories:YES
        attributes:@{NSFilePosixPermissions: @0755} error:&dirErr]) {
        return dirErr.localizedDescription ?: @"无法创建解压目录。";
    }
    chmod(destDir.fileSystemRepresentation, 0755);

    struct archive *a = Reader(source);
    if (!a) return @"无法打开安装包压缩文件。";

    struct archive_entry *entry = NULL;
    int st = 0;
    NSString *failure = nil;
    while ((st = archive_read_next_header(a, &entry)) == 0) {
        const char *cname = archive_entry_pathname(entry);
        if (!cname || !cname[0]) continue;
        NSString *rel = [NSString stringWithUTF8String:cname];
        if (!rel || !IsSafeRelativePath(rel)) continue;
        NSString *dst = [destDir.path stringByAppendingPathComponent:rel];
        mode_t ft = archive_entry_filetype(entry);
        mode_t pm = archive_entry_perm(entry);
        if ([rel hasSuffix:@"/"] || ft == S_IFDIR) {
            if (![fm createDirectoryAtPath:dst withIntermediateDirectories:YES
                attributes:@{NSFilePosixPermissions: @0755} error:&dirErr]) {
                failure = dirErr.localizedDescription ?: @"创建应用目录失败。";
                break;
            }
            chmod(dst.fileSystemRepresentation, 0755);
        } else {
            NSString *parent = dst.stringByDeletingLastPathComponent;
            if (![fm createDirectoryAtPath:parent withIntermediateDirectories:YES
                attributes:@{NSFilePosixPermissions: @0755} error:&dirErr]) {
                failure = dirErr.localizedDescription ?: @"创建应用父目录失败。";
                break;
            }
            if (ft == S_IFLNK) {
                const char *target = archive_entry_symlink(entry);
                if (target && target[0]) {
                    unlink(dst.fileSystemRepresentation);
                    if (symlink(target, dst.fileSystemRepresentation) != 0) {
                        failure = [NSString stringWithFormat:@"创建符号链接失败：%s (errno=%d)", cname, errno];
                        break;
                    }
                }
            } else if (ft == S_IFREG || ft == 0) {
                unlink(dst.fileSystemRepresentation);
                FILE *f = fopen(dst.fileSystemRepresentation, "wb");
                if (!f) {
                    failure = [NSString stringWithFormat:@"写入文件失败：%s (errno=%d)", cname, errno];
                    break;
                }
                char buf[65536];
                ssize_t n;
                BOOL writeOK = YES;
                while ((n = archive_read_data(a, buf, sizeof buf)) > 0) {
                    if (fwrite(buf, 1, (size_t)n, f) != (size_t)n) { writeOK = NO; break; }
                }
                if (fclose(f) != 0 || !writeOK || n < 0) {
                    const char *aerr = archive_error_string(a);
                    failure = [NSString stringWithFormat:@"安装包压缩数据损坏：%s (%s)",
                        rel.lastPathComponent.UTF8String ?: cname, aerr ?: "read error"];
                    break;
                }
                chmod(dst.fileSystemRepresentation, (pm & 0111) ? 0755 : 0644);
            }
        }
    }
    if (!failure && st != 1) {
        const char *aerr = archive_error_string(a);
        failure = [NSString stringWithFormat:@"读取安装包失败：%s", aerr ?: "archive truncated"];
    }
    archive_read_free(a);
    if (failure) return failure;

    NSString *payloadDir = [destDir.path stringByAppendingPathComponent:@"Payload"];
    NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:payloadDir error:&dirErr];
    for (NSString *it in items) {
        if ([it hasSuffix:@".app"]) {
            NSString *appPath = [payloadDir stringByAppendingPathComponent:it];
            if (outAppURL) *outAppURL = [NSURL fileURLWithPath:appPath isDirectory:YES];
            return nil;
        }
    }
    return @"安装包中未找到 Payload/*.app。";
}

// Sign the extracted main executable in-place with application-identifier (no ZIP repack needed).
NSString *SignExtractedBundle(NSURL *appURL, NSString *identifier) {
    if (!appURL || !identifier.length) return @"无法定位应用标识。";
    NSURL *infoURL = [appURL URLByAppendingPathComponent:@"Info.plist"];
    NSDictionary *info = [NSDictionary dictionaryWithContentsOfURL:infoURL];
    NSString *exeName = info[@"CFBundleExecutable"];
    if (![exeName isKindOfClass:NSString.class] || !exeName.length || ![exeName isEqual:exeName.lastPathComponent]) {
        return @"无法定位安装包中的主程序。";
    }
    NSURL *exeURL = [appURL URLByAppendingPathComponent:exeName];
    NSURL *rightsURL = [appURL.URLByDeletingLastPathComponent URLByAppendingPathComponent:@"Identifier.plist"];
    if (![@{@"application-identifier": identifier} writeToURL:rightsURL atomically:YES]) {
        return @"写入应用标识失败。";
    }
    char message[1024] = {};
    int rc = installer_sign(exeURL.fileSystemRepresentation, rightsURL.fileSystemRepresentation,
                            identifier.UTF8String, message, sizeof message);
    [[NSFileManager defaultManager] removeItemAtURL:rightsURL error:nil];
    if (rc) return [NSString stringWithFormat:@"签名失败：%s", message];
    chmod(exeURL.fileSystemRepresentation, 0755);
    return nil;
}

#ifdef REPACK_TEST
static BOOL Extract(NSURL *source, NSString *path, NSURL *exe) {
    struct archive *a = Reader(source);
    if (!a) return NO;
    struct archive_entry *entry;
    BOOL ok = NO;
    while (archive_read_next_header(a, &entry) == 0) {
        const char *name = archive_entry_pathname(entry);
        if (!name || strcmp(name, path.UTF8String)) continue;
        if (archive_entry_filetype(entry) != S_IFREG) break;
        FILE *f = fopen(exe.fileSystemRepresentation, "wb");
        if (!f) break;
        char buf[65536];
        ssize_t n;
        while ((n = archive_read_data(a, buf, sizeof buf)) > 0)
            if (fwrite(buf, 1, (size_t)n, f) != (size_t)n) break;
        ok = fclose(f) == 0 && n == 0;
        break;
    }
    archive_read_free(a);
    return ok;
}

static BOOL Rewrite(NSURL *source, NSString *path, NSURL *exe, NSURL *result) {
    struct archive *a = Reader(source);
    if (!a) return NO;
    struct archive *out = archive_write_new();
    BOOL ok = NO, replaced = NO;
    struct archive_entry *entry;
    int status;
    char buf[65536];
    if (!out || archive_write_set_format_zip(out) ||
        archive_write_set_options(out, "zip:compression=store") ||
        archive_write_open_filename(out, result.fileSystemRepresentation)) goto done;
    while ((status = archive_read_next_header(a, &entry)) == 0) {
        const char *name = archive_entry_pathname(entry);
        if (!name) goto done;
        if (strcmp(name, path.UTF8String) == 0) {
            if (replaced) goto done;
            struct stat info;
            if (stat(exe.fileSystemRepresentation, &info)) goto done;
            archive_entry_set_size(entry, info.st_size);
            if (archive_write_header(out, entry)) goto done;
            FILE *f = fopen(exe.fileSystemRepresentation, "rb");
            if (!f) goto done;
            size_t n;
            while ((n = fread(buf, 1, sizeof buf, f)))
                if (archive_write_data(out, buf, n) != (ssize_t)n) break;
            replaced = !n && !ferror(f);
            fclose(f);
            if (!replaced) goto done;
        } else {
            if (archive_write_header(out, entry)) goto done;
            ssize_t n;
            while ((n = archive_read_data(a, buf, sizeof buf)) > 0)
                if (archive_write_data(out, buf, (size_t)n) != n) goto done;
            if (n < 0) goto done;
        }
        if (archive_write_finish_entry(out)) goto done;
    }
    ok = status == 1 && replaced && archive_write_close(out) == 0;
done:
    if (out) archive_write_free(out);
    archive_read_free(a);
    return ok;
}

NSString *Repack(NSURL *source, NSURL *output, NSString *identifier) {
    NSDictionary *info = PackageInfo(source);
    NSString *path = info[@"ExecutablePath"];
    if (!path || ![identifier isEqual:info[@"CFBundleIdentifier"]]) return @"无法定位安装包中的主程序。";
    NSURL *dir = output.URLByDeletingLastPathComponent;
    NSURL *exe = [dir URLByAppendingPathComponent:@"Executable"];
    NSURL *rights = [dir URLByAppendingPathComponent:@"Identifier.plist"];
    if (!Extract(source, path, exe)) return @"读取主程序失败，请检查可用空间。";
    if (![@{@"application-identifier": identifier} writeToURL:rights atomically:YES]) return @"写入应用标识失败。";
    char message[1024] = {};
    if (installer_sign(exe.fileSystemRepresentation, rights.fileSystemRepresentation, identifier.UTF8String, message, sizeof message))
        return [NSString stringWithFormat:@"签名失败：%s", message];
    if (!Rewrite(source, path, exe, output)) return @"生成安装副本失败，请检查可用空间。";
    return nil;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc < 3) return 2;
        NSURL *url = [NSURL fileURLWithPath:@(argv[1])];
        NSString *err = Repack(url, [NSURL fileURLWithPath:@(argv[2])], PackageInfo(url)[@"CFBundleIdentifier"]);
        if (err) NSLog(@"%@", err);
        return err ? 1 : 0;
    }
}
#endif
