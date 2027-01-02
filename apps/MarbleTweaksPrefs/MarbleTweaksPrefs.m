#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <objc/runtime.h>
#import <objc/message.h>
#import <dlfcn.h>

static NSString *const kPrefLoaderDir = @"/var/jb/Library/PreferenceLoader/Preferences";
static NSString *const kPrefBundlesDir = @"/var/jb/Library/PreferenceBundles";
static const NSInteger kFloatingButtonTag = 0x77346b;
static BOOL gPresenting = NO;

@interface MarbleTweaksListController : UITableViewController
@property (nonatomic, strong) NSArray<NSDictionary *> *entries;
@end

@implementation MarbleTweaksListController

- (instancetype)init {
    return [super initWithStyle:UITableViewStyleInsetGrouped];
}

- (void)viewDidLoad {
    [super viewDidLoad];
    self.title = @"Tweaks";
    self.navigationItem.rightBarButtonItem =
        [[UIBarButtonItem alloc] initWithBarButtonSystemItem:UIBarButtonSystemItemDone
                                                      target:self
                                                      action:@selector(marbleDismiss)];
    [self reloadEntries];
}

- (void)marbleDismiss {
    [self dismissViewControllerAnimated:YES completion:^{
        gPresenting = NO;
    }];
}

- (void)viewDidDisappear:(BOOL)animated {
    [super viewDidDisappear:animated];
    if (self.isBeingDismissed || self.navigationController.isBeingDismissed) {
        gPresenting = NO;
    }
}

- (void)reloadEntries {
    NSMutableArray<NSDictionary *> *list = [NSMutableArray array];
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSString *> *files = [[fm contentsOfDirectoryAtPath:kPrefLoaderDir error:nil]
                                  sortedArrayUsingSelector:@selector(localizedCaseInsensitiveCompare:)];
    for (NSString *file in files) {
        if (![file.pathExtension.lowercaseString isEqualToString:@"plist"]) continue;
        NSString *fullPath = [kPrefLoaderDir stringByAppendingPathComponent:file];
        NSDictionary *plist = [NSDictionary dictionaryWithContentsOfFile:fullPath];
        NSDictionary *entry = [plist isKindOfClass:[NSDictionary class]] ? plist[@"entry"] : nil;
        if (![entry isKindOfClass:[NSDictionary class]]) continue;
        NSString *bundleName = entry[@"bundle"];
        NSString *label = entry[@"label"];
        if (![label isKindOfClass:[NSString class]] || label.length == 0) {
            label = bundleName ?: file.stringByDeletingPathExtension;
        }
        NSMutableDictionary *item = [entry mutableCopy];
        item[@"_label"] = label;
        item[@"_plistPath"] = fullPath;
        if ([bundleName isKindOfClass:[NSString class]] && bundleName.length > 0) {
            item[@"_bundlePath"] = [kPrefBundlesDir stringByAppendingPathComponent:
                                    [bundleName stringByAppendingPathExtension:@"bundle"]];
        }
        [list addObject:item];
    }
    self.entries = list;
    [self.tableView reloadData];
    NSLog(@"[MarbleTweaksPrefs] loaded %lu entries", (unsigned long)list.count);
}

- (NSInteger)numberOfSectionsInTableView:(UITableView *)tableView {
    return 1;
}

- (NSInteger)tableView:(UITableView *)tableView numberOfRowsInSection:(NSInteger)section {
    return self.entries.count > 0 ? self.entries.count : 1;
}

- (NSString *)tableView:(UITableView *)tableView titleForHeaderInSection:(NSInteger)section {
    return @"Installed Tweaks";
}

- (UIImage *)iconForEntry:(NSDictionary *)entry {
    NSString *iconName = entry[@"icon"];
    NSString *bundlePath = entry[@"_bundlePath"];
    UIImage *raw = nil;
    if ([iconName isKindOfClass:[NSString class]] && iconName.length > 0) {
        if (bundlePath) {
            raw = [UIImage imageWithContentsOfFile:[bundlePath stringByAppendingPathComponent:iconName]];
        }
        if (!raw) {
            raw = [UIImage imageWithContentsOfFile:[kPrefLoaderDir stringByAppendingPathComponent:iconName]];
        }
        if (!raw) {
            raw = [UIImage imageWithContentsOfFile:iconName];
        }
    }
    if (!raw) {
        raw = [UIImage systemImageNamed:@"puzzlepiece.extension"];
        return raw;
    }
    CGSize size = CGSizeMake(29, 29);
    UIGraphicsBeginImageContextWithOptions(size, NO, 0.0);
    CGRect rect = CGRectMake(0, 0, size.width, size.height);
    [[UIBezierPath bezierPathWithRoundedRect:rect cornerRadius:6.5] addClip];
    [raw drawInRect:rect];
    UIImage *scaled = UIGraphicsGetImageFromCurrentImageContext();
    UIGraphicsEndImageContext();
    return scaled ?: raw;
}

- (UITableViewCell *)tableView:(UITableView *)tableView cellForRowAtIndexPath:(NSIndexPath *)indexPath {
    UITableViewCell *cell = [tableView dequeueReusableCellWithIdentifier:@"TweakCell"];
    if (!cell) {
        cell = [[UITableViewCell alloc] initWithStyle:UITableViewCellStyleDefault reuseIdentifier:@"TweakCell"];
    }
    if (self.entries.count == 0) {
        cell.textLabel.text = @"No tweaks found";
        cell.imageView.image = [UIImage systemImageNamed:@"puzzlepiece.extension"];
        cell.accessoryType = UITableViewCellAccessoryNone;
        cell.selectionStyle = UITableViewCellSelectionStyleNone;
        return cell;
    }
    NSDictionary *entry = self.entries[indexPath.row];
    cell.textLabel.text = entry[@"_label"];
    cell.imageView.image = [self iconForEntry:entry];
    cell.accessoryType = UITableViewCellAccessoryDisclosureIndicator;
    cell.selectionStyle = UITableViewCellSelectionStyleDefault;
    return cell;
}

- (void)showAlertWithTitle:(NSString *)title message:(NSString *)msg {
    UIAlertController *ac = [UIAlertController alertControllerWithTitle:title
                                                                message:msg
                                                         preferredStyle:UIAlertControllerStyleAlert];
    [ac addAction:[UIAlertAction actionWithTitle:@"OK" style:UIAlertActionStyleDefault handler:nil]];
    [self presentViewController:ac animated:YES completion:nil];
}

- (void)tableView:(UITableView *)tableView didSelectRowAtIndexPath:(NSIndexPath *)indexPath {
    [tableView deselectRowAtIndexPath:indexPath animated:YES];
    if (self.entries.count == 0) return;

    NSDictionary *entry = self.entries[indexPath.row];
    NSString *label = entry[@"_label"];
    NSString *bundlePath = entry[@"_bundlePath"];
    NSString *detailName = entry[@"detail"];

    dlopen("/System/Library/PrivateFrameworks/Preferences.framework/Preferences", RTLD_LAZY | RTLD_GLOBAL);

    if (!bundlePath || ![[NSFileManager defaultManager] fileExistsAtPath:bundlePath]) {
        [self showAlertWithTitle:label message:[NSString stringWithFormat:@"Bundle not found:\n%@", bundlePath ?: @"(nil)"]];
        return;
    }

    NSBundle *bundle = [NSBundle bundleWithPath:bundlePath];
    NSError *err = nil;
    if (!bundle || (!bundle.isLoaded && ![bundle loadAndReturnError:&err])) {
        NSLog(@"[MarbleTweaksPrefs] failed to load %@: %@", bundlePath, err);
        [self showAlertWithTitle:label message:[NSString stringWithFormat:@"Failed to load bundle:\n%@", err.localizedDescription ?: bundlePath]];
        return;
    }

    Class cls = nil;
    if ([detailName isKindOfClass:[NSString class]] && detailName.length > 0) {
        cls = NSClassFromString(detailName);
        if (!cls) cls = [bundle classNamed:detailName];
    }
    if (!cls) cls = [bundle principalClass];
    if (!cls || ![cls isSubclassOfClass:[UIViewController class]]) {
        NSLog(@"[MarbleTweaksPrefs] class %@ invalid for %@", detailName, bundlePath);
        [self showAlertWithTitle:label message:[NSString stringWithFormat:@"Controller class not found:\n%@", detailName ?: @"(principalClass)"]];
        return;
    }

    UIViewController *vc = [[cls alloc] init];
    if (!vc) {
        [self showAlertWithTitle:label message:@"Failed to instantiate controller."];
        return;
    }

    SEL setSpecSel = NSSelectorFromString(@"setSpecifier:");
    Class psSpecCls = NSClassFromString(@"PSSpecifier");
    if (psSpecCls && [vc respondsToSelector:setSpecSel]) {
        SEL factorySel = NSSelectorFromString(@"preferenceSpecifierNamed:target:set:get:detail:cell:edit:");
        if ([psSpecCls respondsToSelector:factorySel]) {
            typedef id (*SpecFn)(id, SEL, NSString *, id, SEL, SEL, Class, NSInteger, Class);
            id spec = ((SpecFn)objc_msgSend)(psSpecCls, factorySel, label, self, NULL, NULL, cls, 1 /* PSLinkCell */, nil);
            if (spec) {
                SEL setPropSel = NSSelectorFromString(@"setProperty:forKey:");
                if ([spec respondsToSelector:setPropSel]) {
                    typedef void (*SetPropFn)(id, SEL, id, NSString *);
                    SetPropFn setProp = (SetPropFn)objc_msgSend;
                    setProp(spec, setPropSel, bundlePath, @"bundle");
                    setProp(spec, setPropSel, label, @"label");
                    setProp(spec, setPropSel, entry[@"bundle"] ?: label, @"name");
                    for (NSString *k in entry) {
                        if (![k hasPrefix:@"_"]) {
                            setProp(spec, setPropSel, entry[k], k);
                        }
                    }
                }
                ((void (*)(id, SEL, id))objc_msgSend)(vc, setSpecSel, spec);
            }
        }
    }

    SEL setRootSel = NSSelectorFromString(@"setRootController:");
    if ([vc respondsToSelector:setRootSel]) {
        ((void (*)(id, SEL, id))objc_msgSend)(vc, setRootSel, self.navigationController);
    }
    SEL setParentSel = NSSelectorFromString(@"setParentController:");
    if ([vc respondsToSelector:setParentSel]) {
        ((void (*)(id, SEL, id))objc_msgSend)(vc, setParentSel, self);
    }

    if (vc.title.length == 0) vc.title = label;
    NSLog(@"[MarbleTweaksPrefs] pushing %@ (%@)", label, NSStringFromClass(cls));
    [self.navigationController pushViewController:vc animated:YES];
}

@end

@interface MarbleTweaksButtonHelper : NSObject
+ (instancetype)shared;
- (void)ensureButton;
- (void)openTweaks;
@end

@implementation MarbleTweaksButtonHelper

+ (instancetype)shared {
    static MarbleTweaksButtonHelper *s;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ s = [MarbleTweaksButtonHelper new]; });
    return s;
}

- (UIWindow *)activeWindow {
    for (UIScene *scene in [UIApplication sharedApplication].connectedScenes) {
        if (![scene isKindOfClass:[UIWindowScene class]]) continue;
        UIWindowScene *ws = (UIWindowScene *)scene;
        if (ws.activationState != UISceneActivationStateForegroundActive &&
            ws.activationState != UISceneActivationStateForegroundInactive) continue;
        for (UIWindow *w in ws.windows) {
            if (w.isKeyWindow && !w.hidden && w.rootViewController) return w;
        }
        for (UIWindow *w in ws.windows) {
            if (!w.hidden && w.rootViewController) return w;
        }
    }
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
    return [UIApplication sharedApplication].keyWindow;
#pragma clang diagnostic pop
}

- (void)ensureButton {
    UIWindow *win = [self activeWindow];
    if (!win) return;
    UIView *existing = [win viewWithTag:kFloatingButtonTag];
    if (existing) {
        [win bringSubviewToFront:existing];
        return;
    }

    UIBlurEffect *blur = [UIBlurEffect effectWithStyle:UIBlurEffectStyleSystemChromeMaterial];
    UIVisualEffectView *pill = [[UIVisualEffectView alloc] initWithEffect:blur];
    pill.tag = kFloatingButtonTag;
    pill.layer.cornerRadius = 18.0;
    pill.layer.cornerCurve = kCACornerCurveContinuous;
    pill.clipsToBounds = YES;
    pill.layer.borderWidth = 0.5;
    pill.layer.borderColor = [UIColor separatorColor].CGColor;
    pill.translatesAutoresizingMaskIntoConstraints = NO;

    UIButton *btn = [UIButton buttonWithType:UIButtonTypeSystem];
    UIImageSymbolConfiguration *cfg = [UIImageSymbolConfiguration configurationWithPointSize:14 weight:UIImageSymbolWeightSemibold];
    [btn setImage:[UIImage systemImageNamed:@"puzzlepiece.extension" withConfiguration:cfg] forState:UIControlStateNormal];
    [btn setTitle:@" Tweaks" forState:UIControlStateNormal];
    btn.titleLabel.font = [UIFont systemFontOfSize:14 weight:UIFontWeightSemibold];
    btn.tintColor = [UIColor labelColor];
    [btn addTarget:self action:@selector(openTweaks) forControlEvents:UIControlEventTouchUpInside];
    btn.translatesAutoresizingMaskIntoConstraints = NO;

    [pill.contentView addSubview:btn];
    [win addSubview:pill];

    [NSLayoutConstraint activateConstraints:@[
        [btn.leadingAnchor constraintEqualToAnchor:pill.contentView.leadingAnchor constant:12],
        [btn.trailingAnchor constraintEqualToAnchor:pill.contentView.trailingAnchor constant:-14],
        [btn.topAnchor constraintEqualToAnchor:pill.contentView.topAnchor constant:7],
        [btn.bottomAnchor constraintEqualToAnchor:pill.contentView.bottomAnchor constant:-7],
        [pill.heightAnchor constraintEqualToConstant:36],
        [pill.trailingAnchor constraintEqualToAnchor:win.safeAreaLayoutGuide.trailingAnchor constant:-16],
        [pill.bottomAnchor constraintEqualToAnchor:win.safeAreaLayoutGuide.bottomAnchor constant:-14],
    ]];
    NSLog(@"[MarbleTweaksPrefs] attached Tweaks pill to window %@", win);
}

- (void)openTweaks {
    if (gPresenting) return;
    UIWindow *win = [self activeWindow];
    UIViewController *top = win.rootViewController;
    while (top.presentedViewController) top = top.presentedViewController;
    if (!top) return;

    gPresenting = YES;
    MarbleTweaksListController *listVC = [[MarbleTweaksListController alloc] init];
    UINavigationController *nav = [[UINavigationController alloc] initWithRootViewController:listVC];
    nav.modalPresentationStyle = UIModalPresentationPageSheet;
    [top presentViewController:nav animated:YES completion:nil];
}

@end

__attribute__((constructor))
static void MarbleTweaksPrefsInit(void) {
    NSString *bid = [[NSBundle mainBundle] bundleIdentifier];
    if (![bid isEqualToString:@"com.apple.Preferences"]) return;
    NSLog(@"[MarbleTweaksPrefs] loaded into %@", bid);

    NSNotificationCenter *nc = [NSNotificationCenter defaultCenter];
    [nc addObserverForName:UIApplicationDidBecomeActiveNotification
                    object:nil
                     queue:[NSOperationQueue mainQueue]
                usingBlock:^(NSNotification *n) {
        [[MarbleTweaksButtonHelper shared] ensureButton];
    }];
    [nc addObserverForName:UIWindowDidBecomeKeyNotification
                    object:nil
                     queue:[NSOperationQueue mainQueue]
                usingBlock:^(NSNotification *n) {
        [[MarbleTweaksButtonHelper shared] ensureButton];
    }];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.6 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        [[MarbleTweaksButtonHelper shared] ensureButton];
    });
}
