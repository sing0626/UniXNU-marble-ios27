// SPDX-License-Identifier: GPL-3.0-or-later
#import <Foundation/Foundation.h>

// installd reads this path in another process. Keep it outside the app's
// private container, matching Marble Installer 1.2 on iOS 18.
NSURL *StagePackage(NSURL *source, NSError **error) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSURL *root = [NSURL fileURLWithPath:@"/private/var/tmp" isDirectory:YES];
    NSURL *dir = [root URLByAppendingPathComponent:
        [@"marble-installer-" stringByAppendingString:NSUUID.UUID.UUIDString] isDirectory:YES];
    if (![fm createDirectoryAtURL:dir withIntermediateDirectories:NO
        attributes:@{NSFilePosixPermissions:@0755} error:error]) return nil;
    NSURL *copy = [dir URLByAppendingPathComponent:@"install.ipa"];
    __block NSError *copyError = nil;
    NSError *coordError = nil;
    __block BOOL copied = NO;
    [[[NSFileCoordinator alloc] initWithFilePresenter:nil] coordinateReadingItemAtURL:source
        options:0 error:&coordError byAccessor:^(NSURL *readURL) {
            copied = [fm copyItemAtURL:readURL toURL:copy error:&copyError];
        }];
    NSError *failure = coordError ?: copyError;
    if (!copied || failure ||
        ![fm setAttributes:@{NSFilePosixPermissions:@0755} ofItemAtPath:dir.path error:&failure] ||
        ![fm setAttributes:@{NSFilePosixPermissions:@0644} ofItemAtPath:copy.path error:&failure]) {
        [fm removeItemAtURL:dir error:nil];
        if (error) *error = failure ?: [NSError errorWithDomain:NSCocoaErrorDomain
            code:NSFileReadUnknownError userInfo:nil];
        return nil;
    }
    return copy;
}
