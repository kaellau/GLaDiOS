// SPDX-License-Identifier: GPL-3.0-only
#include "DeckFM27Switch.h"

// Only the verified FM27 session enables this bridge. Keep UIKit's
// process-wide observers for the other games and older launchers.
extern void DeckFM27RefreshDisplayLinks(void);
@interface NSApplication (DeckFM27Lifecycle)
- (void)ak_becameActive:(NSNotification *)notification;
- (void)ak_resignedActive:(NSNotification *)notification;
- (void)ak_notify:(NSString *)name sel:(SEL)selector;
@end
@interface NSWindow (DeckFM27Lifecycle)
- (void)ak_notify:(NSString *)name selector:(SEL)selector;
@end

@implementation NSApplication (DeckFM27Scene)
- (void)deckFM27Scene:(NSNotification *)notification {
    if (!NSThread.isMainThread || self != NSApp) return;
    UIWindowScene *scene = DeckPlayerScenes().firstObject;
    if (!scene || scene != notification.object) return;
    static DeckFM27Switch state;
    enum DeckFM27Event event = FMWillDeactivate;
    if ([notification.name isEqual:UISceneDidActivateNotification]) event = FMActivated;
    if ([notification.name isEqual:UISceneDidEnterBackgroundNotification]) event = FMEnteredBackground;
    unsigned actions = DeckFM27Transition(&state, event);
    if (!actions) return;
    AKLog(@"[fm27-switch] begin actions=%u", actions);
    if (actions & FMResign) [self ak_resignedActive:notification];
    if (actions & FMResume) DeckFM27RefreshDisplayLinks();
    DeckPublishVisibility();
    if (actions & (FMHide | FMShow)) {
        [self ak_notify:@"NSApplicationDidChangeOcclusionStateNotification"
                    sel:@selector(applicationDidChangeOcclusionState:)];
        for (NSWindow *window in [self.windows copy]) {
            if ([NSWindow ak_hasExited:window] || window.ak_hostView.window.windowScene != scene) continue;
            [window ak_notify:@"NSWindowDidChangeOcclusionStateNotification"
                     selector:@selector(windowDidChangeOcclusionState:)];
        }
    }
    if (actions & FMResume) {
        [self ak_becameActive:notification];
        // The Duo can have a new window size on return. Let the viewport
        // re-fit the existing game surface without replacing it or the HUD.
        for (NSWindow *window in [self.windows copy]) {
            if ([NSWindow ak_hasExited:window]) continue;
            UIView *view = window.ak_hostView;
            if (view.window.windowScene != scene || view.window.hidden) continue;
            [view.superview setNeedsLayout];
            [view setNeedsLayout];
            [view setNeedsDisplay];
        }
        CFRunLoopWakeUp(CFRunLoopGetMain());
    }
    AKLog(@"[fm27-switch] complete actions=%u active=%d", actions, self.isActive);
}
@end

static bool DeckFM27ObserveScene(NSApplication *app) {
    const char *enabled = getenv("GLADIOS_FM27_RESUME");
    if (!enabled || strcmp(enabled, "1")) return false;
    UIWindowScene *scene = DeckPlayerScenes().firstObject;
    if (!scene) return false;
    for (NSString *name in @[UISceneWillDeactivateNotification, UISceneDidEnterBackgroundNotification,
                             UISceneDidActivateNotification])
        [NSNotificationCenter.defaultCenter addObserver:app selector:@selector(deckFM27Scene:)
                                                  name:name object:scene];
    AKLog(@"[fm27-switch] observing game scene");
    return true;
}
