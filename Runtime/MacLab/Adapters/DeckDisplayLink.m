// SPDX-License-Identifier: GPL-3.0-only
// Use the host display clock. Serialize each callback and its teardown so
// callbacks can never observe a retired guest or freed context.
#import "AppKit.h"
#import <CoreVideo/CVBase.h>
#import <CoreVideo/CVReturn.h>
#import <mach/mach_time.h>
#include <stdatomic.h>

// No waiting for a callback from the UIKit thread. Each existing
// display worker refreshes its own CADisplayLink when the scene returns.
static atomic_uint deckDisplayGeneration;
__attribute__((visibility("hidden"))) void DeckFM27RefreshDisplayLinks(void) {
    atomic_fetch_add(&deckDisplayGeneration, 1);
}

typedef CVReturn (^DeckVideoHandler)(CFTypeRef, const CVTimeStamp *, const CVTimeStamp *, uint64_t, uint64_t *);
typedef CVReturn (*DeckFrame)(CFTypeRef, const CVTimeStamp *, const CVTimeStamp *,
                              uint64_t, uint64_t *, void *);
@interface DeckDisplayLink : NSObject
@property (nonatomic) int fps;
@property (nonatomic) DeckFrame callback;
@property (nonatomic, copy) DeckVideoHandler handler;
@property (nonatomic) void *context;
@property (nonatomic) size_t owner;
@property (nonatomic) CADisplayLink *link;
@property (nonatomic) NSThread *worker;
@property (nonatomic) BOOL active;
@property (nonatomic) double interval;
@end
@implementation DeckDisplayLink
- (void)frame:(CADisplayLink *)link {
    @synchronized (self) {
        if (!_active || (!_callback && !_handler) || link != _link) return;
        double dt = link.targetTimestamp - link.timestamp;
        if (dt <= 0 || dt > 1) return;
        _interval = dt;
        mach_timebase_info_data_t info;
        mach_timebase_info(&info);
        CFTimeInterval time = CACurrentMediaTime();
        CVTimeStamp now = { .videoTimeScale = _fps, .videoTime = llround(time * _fps),
            .hostTime = mach_absolute_time(), .rateScalar = 1.0, .videoRefreshPeriod = 1,
            .flags = kCVTimeStampVideoHostTimeValid | kCVTimeStampRateScalarValid |
                     kCVTimeStampVideoRefreshPeriodValid };
        CVTimeStamp next = now;
        next.hostTime += llround(fmax(0, link.targetTimestamp-time)*1e9*info.denom/info.numer);
        next.videoTime++;
        uint64_t out = 0;
        size_t owner = _owner;
        if (AKEnterProcessCallback(owner)) {
            DeckVideoHandler handler = _handler;
            if (handler) handler((__bridge CFTypeRef)self, &now, &next, 0, &out);
            else _callback((__bridge CFTypeRef)self, &now, &next, 0, &out, _context);
            AKLeaveProcessCallback(owner);
        }
    }
}
// A player may block its UI thread waiting for this callback. Use a
// separate run loop, as on the Mac, and keep all link access on it.
- (void)pump {
    @autoreleasepool {
        NSThread *me = NSThread.currentThread;
        NSRunLoop *loop = NSRunLoop.currentRunLoop;
        while (YES) {
            @autoreleasepool {
                unsigned generation = atomic_load(&deckDisplayGeneration);
                CADisplayLink *timer = [CADisplayLink displayLinkWithTarget:self selector:@selector(frame:)];
                timer.preferredFramesPerSecond = self.fps;
                [timer addToRunLoop:loop forMode:NSDefaultRunLoopMode];
                @try {
                    @synchronized (self) {
                        if (!_active || _worker != me) return;
                        _link = timer;
                    }
                    if (generation) AKLog(@"[fm27-switch] display clock generation=%u", generation);
                    while (generation == atomic_load(&deckDisplayGeneration)) {
                        @autoreleasepool {
                            [loop runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
                        }
                        @synchronized (self) {
                            if (!_active || _worker != me) return;
                        }
                    }
                } @finally {
                    [timer invalidate];
                }
            }
        }
    }
}
@end
CVReturn CVDisplayLinkCreateWithCGDisplay(uint32_t display, CFTypeRef *out) {
    if (!out) return kCVReturnInvalidArgument;
    *out = NULL;
    if (display != 1) return kCVReturnInvalidDisplay;
    DeckDisplayLink *d = [DeckDisplayLink new];
    d.fps = NSThread.isMainThread ? (int)UIScreen.mainScreen.maximumFramesPerSecond : 60;
    if (d.fps <= 0) return kCVReturnInvalidDisplay;
    *out = CFBridgingRetain(d);
    return kCVReturnSuccess;
}
CVReturn CVDisplayLinkCreateWithActiveCGDisplays(CFTypeRef *out) {
    return CVDisplayLinkCreateWithCGDisplay(1, out);
}
uint32_t CVDisplayLinkGetCurrentCGDisplay(CFTypeRef link) {
    return link && [(__bridge id)link isKindOfClass:DeckDisplayLink.class] ? 1 : 0;
}
CVReturn CVDisplayLinkSetCurrentCGDisplay(CFTypeRef link, uint32_t display) {
    if (!link) return kCVReturnInvalidArgument;
    return display == 1 ? kCVReturnSuccess : kCVReturnInvalidDisplay;
}
CVTime CVDisplayLinkGetNominalOutputVideoRefreshPeriod(CFTypeRef ref) {
    if (!ref) return (CVTime){0,0,kCVTimeIsIndefinite};
    return (CVTime){1,[(__bridge DeckDisplayLink *)ref fps],0};
}
double CVDisplayLinkGetActualOutputVideoRefreshPeriod(CFTypeRef ref) {
    DeckDisplayLink *d = (__bridge DeckDisplayLink *)ref;
    @synchronized (d) { return d.interval; }
}
CVReturn CVDisplayLinkSetOutputCallback(CFTypeRef ref, DeckFrame callback, void *context) {
    if (!ref || !callback) return kCVReturnInvalidArgument;
    DeckDisplayLink *d = (__bridge DeckDisplayLink *)ref;
    @synchronized (d) {
        d.handler = nil;
        d.callback = callback;
        d.context = context;
        d.owner = AKCallbackProcess((uintptr_t)callback);
    }
    return kCVReturnSuccess;
}
CVReturn CVDisplayLinkSetOutputHandler(CFTypeRef ref, DeckVideoHandler handler) {
    if (!ref || !handler) return kCVReturnInvalidArgument;
    DeckDisplayLink *d = (__bridge DeckDisplayLink *)ref;
    @synchronized (d) {
        d.callback = NULL;
        d.context = NULL;
        d.handler = handler;
        d.owner = AKCallbackProcess((uintptr_t)__builtin_return_address(0));
    }
    return kCVReturnSuccess;
}
bool CVDisplayLinkIsRunning(CFTypeRef ref) {
    DeckDisplayLink *d = (__bridge DeckDisplayLink *)ref;
    @synchronized (d) { return d.active; }
}
CVReturn CVDisplayLinkStart(CFTypeRef ref) {
    if (!ref) return kCVReturnInvalidArgument;
    DeckDisplayLink *d = (__bridge DeckDisplayLink *)ref;
    @synchronized (d) {
        if (d.active) return kCVReturnDisplayLinkAlreadyRunning;
        if (!d.callback && !d.handler) return kCVReturnDisplayLinkCallbacksNotSet;
        d.active = YES;
        d.worker = [[NSThread alloc] initWithTarget:d selector:@selector(pump) object:nil];
        d.worker.name = @"GLaDiOS display";
        d.worker.qualityOfService = NSQualityOfServiceUserInteractive;
        [d.worker start];
    }
    return kCVReturnSuccess;
}
CVReturn CVDisplayLinkStop(CFTypeRef ref) {
    if (!ref) return kCVReturnInvalidArgument;
    DeckDisplayLink *d = (__bridge DeckDisplayLink *)ref;
    @synchronized (d) {
        if (!d.active) return kCVReturnDisplayLinkNotRunning;
        d.active = NO;
        d.worker = nil;
        d.link = nil;
    }
    return kCVReturnSuccess;
}
void CVDisplayLinkRelease(CFTypeRef ref) {
    if (ref) { CVDisplayLinkStop(ref); CFRelease(ref); }
}
