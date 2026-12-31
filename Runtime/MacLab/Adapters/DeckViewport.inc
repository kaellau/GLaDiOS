// SPDX-License-Identifier: GPL-3.0-only
// UIView converts touches through this transform. No separate, rounded
// coordinate mapping for the cursor, NSWindow, or mouse click targets.
// A desktop UI can hit-test against its previous rendered frame. On direct
// touch, allow the game to observe the new pointer before pressing. Desktop
// mice, relative input and the controller continue to deliver immediately.
- (void)deckClearPendingPress {
    [_deckPressTimer invalidate];
    _deckPressTimer = nil;
}

- (void)deckPressNow {
    if (!_deckPressTimer) return;
    _fmTouch = NO;
    [self deckClearPendingPress];
    // Pointer lock or a modal can take over during the hover interval.
    if (!_deckFinger || _pressedLeft || _pressedRight || ![self deckCanPoint] ||
        !CGPointEqualToPoint(_last, _deckPressAt)) {
        _deckFinger = nil;
        return;
    }
    [self postMouse:NSEventTypeLeftMouseDown at:_deckPressAt button:0];
}

- (BOOL)deckCanPoint {
    return !_deckControllerActive && self.window.isKeyWindow && self.nsWindow &&
        !AKMouseIsCaptured() && ![self usesRelativeMouse] && !DeckModalTouch(self.nsWindow);
}

- (void)fmStopScroll {
    [_fmCoast invalidate];
    _fmCoast = nil;
    _fmScroll = (DeckFM27Scroll){0};
    _fmTouch = NO;
}

- (void)fmFrame:(CADisplayLink *)link {
    if (link != _fmCoast) return;
    double delta = FMCoast(&_fmScroll, CACurrentMediaTime());
    if (!delta || ![self deckCanPoint] || _pressedLeft || _pressedRight ||
        self.window.windowScene.activationState != UISceneActivationStateForegroundActive ||
        !CGPointEqualToPoint(_last, _deckPressAt)) {
        [self fmStopScroll];
        return;
    }
    [self touchScrollBy:CGPointMake(0, delta)];
}

// Keep the guest pointer over the list. Horizontal moves and a stationary
// hold retain the normal mouse drag used to move players on the pitch.
- (BOOL)fmHandleScroll:(UITouch *)touch {
    if (!_fmTouch) return NO;
    BOOL ended = touch.phase == UITouchPhaseEnded;
    if (touch.phase == UITouchPhaseCancelled || ![self deckCanPoint] ||
        !CGPointEqualToPoint(_last, _deckPressAt)) {
        [self deckClearPendingPress];
        [self fmStopScroll];
        _deckFinger = nil;
        return YES;
    }
    CGPoint p = [touch locationInView:self.window];
    if (!_fmScroll.scrolling) {
        double x = p.x - _fmStart.x, y = p.y - _fmStart.y;
        if (!FMVertical(x, y)) {
            if (!ended && fabs(x) < 7 && fabs(y) < 7) return YES;
            _fmTouch = NO;
            return NO;
        }
        [self deckClearPendingPress];
        _fmScroll.scrolling = true;
    }
    if (p.y != _fmScroll.lastY) {
        double delta = FMMove(&_fmScroll, p.y, touch.timestamp);
        if (delta) [self touchScrollBy:CGPointMake(0, delta)];
    }
    if (ended) {
        _deckFinger = nil;
        _fmTouch = NO;
        if (FMRelease(&_fmScroll, touch.timestamp)) {
            _fmScroll.lastTime = CACurrentMediaTime();
            _fmCoast = [CADisplayLink displayLinkWithTarget:self selector:@selector(fmFrame:)];
            [_fmCoast addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
        }
    }
    return YES;
}

- (BOOL)deckSchedulePress:(UITouch *)touch {
    if (touch.type != UITouchTypeDirect || _deckFinger != touch || _deckControllerActive ||
        _pressedLeft || _pressedRight || ![self deckCanPoint]) return NO;
    Class<DeckSessionBridge> session = (Class)NSClassFromString(@"DeckMacSession");
    _fmTouch = getenv("GLADIOS_FM27_SCROLL") != NULL;
    if (_fmTouch) {
        _fmStart = [touch locationInView:self.window];
        _fmScroll = (DeckFM27Scroll){.lastY = _fmStart.y, .lastTime = touch.timestamp};
    } else if (![session respondsToSelector:@selector(separatesTouchHover)] || ![session separatesTouchHover]) return NO;
    [self deckClearPendingPress];
    _deckPressAt = _last;
    __weak typeof(self) weakSelf = self;
    _deckPressTimer = [NSTimer timerWithTimeInterval:(_fmTouch ? .205 : .038) repeats:NO block:^(NSTimer *timer) {
        __strong typeof(weakSelf) view = weakSelf;
        if (view && view->_deckPressTimer == timer) [view deckPressNow];
    }];
    [NSRunLoop.mainRunLoop addTimer:_deckPressTimer forMode:NSRunLoopCommonModes];
    return YES;
}

- (void)deckControllerActive:(BOOL)active {
    _deckControllerActive = active;
    if (active) { [self fmStopScroll]; [self deckClearPendingPress]; }
    if (!active || !_deckFinger) return;
    // A finger may have begun a guest drag before the overlay was shown.
    // Release only its button, never an external mouse or a trigger.
    _deckFinger = nil;
    if (_pressedLeft) [self postMouse:NSEventTypeLeftMouseUp at:_last button:0];
}

- (BOOL)deckConsumesContact:(NSSet<UITouch *> *)touches {
    UITouch *touch = touches.anyObject;
    if (touch.phase == UITouchPhaseBegan && _fmCoast) [self fmStopScroll];
    if (touch.type != UITouchTypeDirect && touch.type != UITouchTypePencil) return NO;
    if (_deckControllerActive) return YES;
    if (touch.phase == UITouchPhaseBegan) {
        if (_pressedLeft || _deckFinger) return YES;
        _deckFinger = touch;
        return NO;
    }
    if (_deckFinger != touch) return YES;
    if ([self fmHandleScroll:touch]) return YES;
    if (_deckPressTimer) {
        if (touch.phase == UITouchPhaseCancelled) {
            [self deckClearPendingPress];
            _deckFinger = nil;
            return YES;
        }
        if (touch.phase == UITouchPhaseMoved || touch.phase == UITouchPhaseEnded) {
            [self deckPressNow];
            if (_deckFinger != touch) return YES;
        }
    }
    if (touch.phase == UITouchPhaseEnded || touch.phase == UITouchPhaseCancelled) _deckFinger = nil;
    return NO;
}

// Offer the normal macOS quit request only to a responsive game that can
// accept, defer or veto it. Never close a window or force a process exit.
- (BOOL)deckCanRequestQuit {
    return self.window.isKeyWindow && self.nsWindow && !DeckModalTouch(self.nsWindow) &&
        [NSApp.delegate respondsToSelector:@selector(applicationShouldTerminate:)];
}

- (void)deckRequestQuit {
    if (!NSThread.isMainThread || objc_getAssociatedObject(self, @selector(deckSendQuit)) ||
        ![self deckCanRequestQuit]) return;
    // Keep neither the old windows nor the game's delegate alive while
    // waiting for delivery or for a deferred answer in a nested run loop.
    __weak id app = NSApp, delegate = NSApp.delegate;
    __weak id window = self.window, guest = self.nsWindow;
    BOOL (^current)(typeof(self)) = ^BOOL(typeof(self) view) {
        return NSApp && app == NSApp && delegate && delegate == NSApp.delegate &&
            window && window == view.window && guest && guest == view.nsWindow;
    };
    objc_setAssociatedObject(self, @selector(deckSendQuit), current, OBJC_ASSOCIATION_COPY_NONATOMIC);
    // Leave the SwiftUI button callback before the guest processes events.
    [self performSelector:@selector(deckSendQuit) withObject:nil afterDelay:0
                  inModes:@[NSRunLoopCommonModes]];
}

- (void)deckSendQuit {
    if (!NSThread.isMainThread) return;
    BOOL (^current)(typeof(self)) = objc_getAssociatedObject(self, _cmd);
    if (!current) return;
    typeof(NSApp) app = NSApp;
    SEL key = sel_registerName("gladios_macQuitDeclined");
    __block BOOL declined = NO;
    @try {
        if (!current(self) || ![self deckCanRequestQuit] || objc_getAssociatedObject(app, key)) return;
        // Preserve terminate:nil and any game override. Only the actual
        // AppKit refusal branch may answer this one call.
        objc_setAssociatedObject(app, key, ^{ declined = YES; }, OBJC_ASSOCIATION_COPY_NONATOMIC);
        @try {
            [app terminate:nil];
        } @finally {
            objc_setAssociatedObject(app, key, nil, OBJC_ASSOCIATION_ASSIGN);
        }
    } @finally {
        objc_setAssociatedObject(self, _cmd, nil, OBJC_ASSOCIATION_ASSIGN);
    }
    if (declined && current(self) && self.window.isKeyWindow && !DeckModalTouch(self.nsWindow))
        [NSNotificationCenter.defaultCenter postNotificationName:@"GLaDiOSMacQuitDeclined" object:self];
}

- (void)layoutTouchControlsIn:(UIView *)parent {
    if (parent == self || CGRectIsEmpty(parent.bounds)) return;
    double w, h;
    if (!AKScreenGameSize(&w, &h)) return;
    CGRect area = parent.bounds;
    CGFloat scale = MIN(CGRectGetWidth(area) / w, CGRectGetHeight(area) / h);
    CGRect bounds = CGRectMake(0, 0, w, h);
    CGPoint center = CGPointMake(CGRectGetMidX(area), CGRectGetMidY(area));
    CGAffineTransform transform = CGAffineTransformMakeScale(scale, scale);
    if (CGRectEqualToRect(self.bounds, bounds) && CGPointEqualToPoint(self.center, center) &&
        CGAffineTransformEqualToTransform(self.transform, transform)) return;
    self.bounds = bounds;
    self.center = center;
    self.transform = transform;
    AKLog(@"GLaDiOS display %.0fx%.0f in %.0fx%.0f scale=%.5f", w, h, area.size.width, area.size.height, scale);
}
