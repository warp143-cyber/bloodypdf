#pragma mark - Controls and focus

@implementation BPController (Focus)

- (void)refresh {
    NSResponder *focus = self.window.firstResponder;
    for (BPButton *button in self.view.buttons) {
        button.enabled = [self allows:button.tag];
    }
    // A running action can disable the focused button briefly, so choose its focus afterwards.
    if ([focus isKindOfClass:BPButton.class] && !((BPButton *)focus).enabled) {
        self.heldFocus = (BPButton *)focus;
        [self.window makeFirstResponder:nil];
    }
    self.view.pageLabel.stringValue = self.pages == 0 ? @"No pages"
        : [NSString stringWithFormat:@"Page %llu of %llu", self.selected + 1, self.pages];
}

// Runs between actions. While work is queued the enabled states are not final, so keep waiting.
- (void)restoreFocus {
    BPButton *button = self.heldFocus;
    if (!button || self.queue.count > 0) return;
    self.heldFocus = nil;
    if (self.window.firstResponder != self.window) return;
    [self.window makeFirstResponder:button.enabled ? button : self.view.buttons[BPCommandAdd]];
    self.focusRestoredAt = NSProcessInfo.processInfo.systemUptime;
}

#pragma mark Stale input

// Input up to this moment was aimed at the pages shown before the import.
- (void)importReturned {
    [self.window displayIfNeeded];
    self.importedThrough = NSProcessInfo.processInfo.systemUptime;
}

- (BOOL)isStale:(NSTimeInterval)time {
    return self.queue.count > 0 || (self.importedThrough > 0 && time <= self.importedThrough);
}

// Only real input is filtered here. Accessibility and direct selectors do not pass through.
- (BOOL)ignoresEvent:(NSEvent *)event {
    switch (event.type) {
    case NSEventTypeKeyDown: return [self ignoresKey:event];
    case NSEventTypeLeftMouseDown:
        self.droppingMouse = [self ignoresMouseDown:event];
        return self.droppingMouse;
    case NSEventTypeLeftMouseDragged: return self.droppingMouse;
    case NSEventTypeLeftMouseUp: {
        BOOL dropped = self.droppingMouse;
        self.droppingMouse = NO;
        return dropped;
    }
    default: return NO;
    }
}

// The title bar keeps its close button, and the size limit can still be edited.
- (BOOL)ignoresMouseDown:(NSEvent *)event {
    if (event.window != self.window || ![self isStale:event.timestamp]) return NO;
    if (!NSPointInRect(event.locationInWindow, self.window.contentLayoutRect)) return NO;
    NSPoint point = [self.view.superview convertPoint:event.locationInWindow fromView:nil];
    return ![[self.view hitTest:point] isDescendantOf:self.view.targetField];
}

// Menus read their own mouse events, so a late click on an item is checked when it acts.
- (BOOL)isStaleMenuClick:(NSEvent *)event {
    return event.type == NSEventTypeLeftMouseUp && event.window != self.window && [self isStale:event.timestamp];
}

// Returns NSNotFound for keys that do not act on the document, such as Command-Q and Command-W.
static NSInteger BPCommandForKey(NSEvent *event) {
    NSString *key = event.characters.lowercaseString;
    if (!(event.modifierFlags & NSEventModifierFlagCommand) || key.length == 0) return NSNotFound;
    switch ([key characterAtIndex:0]) {
    case 'o': return BPCommandAdd;
    case 's': return BPCommandSave;
    case 'p': return event.modifierFlags & NSEventModifierFlagShift ? BPCommandPhoto : NSNotFound;
    case 'z': return event.modifierFlags & NSEventModifierFlagShift ? BPCommandRedo : BPCommandUndo;
    case 'l': return BPCommandRotateLeft;
    case 'r': return BPCommandRotateRight;
    case 'c': return event.modifierFlags & NSEventModifierFlagShift ? BPCommandCrop : NSNotFound;
    case 'd': return BPCommandDuplicate;
    case NSLeftArrowFunctionKey: return event.modifierFlags & NSEventModifierFlagOption ? BPCommandLeft : NSNotFound;
    case NSRightArrowFunctionKey: return event.modifierFlags & NSEventModifierFlagOption ? BPCommandRight : NSNotFound;
    case NSBackspaceCharacter:
    case NSDeleteCharacter: return BPCommandDelete;
    default: return NSNotFound;
    }
}

// Shared shortcuts act first on the text being edited: a field in the open sheet, or else the size limit.
// Choosing Page > Delete from the menu always means the page, so only its key edits text.
- (BOOL)editText:(BPCommand)command perform:(BOOL)perform {
    NSWindow *sheet = self.window.attachedSheet;
    NSResponder *focus = sheet ? sheet.firstResponder : self.view.targetField.currentEditor;
    NSTextView *editor = [focus isKindOfClass:NSTextView.class] ? (NSTextView *)focus : nil;
    NSEvent *event = NSApp.currentEvent;
    BOOL shortcut = event.type == NSEventTypeKeyDown && BPCommandForKey(event) == command;
    BOOL undo = command == BPCommandUndo && editor.undoManager.canUndo;
    BOOL redo = command == BPCommandRedo && editor.undoManager.canRedo;
    BOOL clear = command == BPCommandDelete && shortcut && editor != nil;
    if (perform && undo) [editor.undoManager undo];
    if (perform && redo) [editor.undoManager redo];
    if (perform && clear) [editor deleteToBeginningOfLine:nil];
    return undo || redo || clear;
}

// A repeat is as old as its first press. One press of Command-Delete removes one page.
// A key held in text never goes on to change pages, even when the text has nothing left to undo.
- (BOOL)ignoresKey:(NSEvent *)event {
    NSInteger command = BPCommandForKey(event);
    BOOL sheet = self.window.attachedSheet != nil;
    BOOL typing = [self.window.firstResponder isKindOfClass:NSText.class];
    BOOL edits = command != NSNotFound && [self editText:command perform:NO];
    if (!event.isARepeat) {
        self.pressedAt = event.timestamp;
        self.textHeld = sheet || (typing && command == NSNotFound);
    }
    if (edits) self.textHeld = YES;
    if (sheet) return NO;
    BOOL stale = [self isStale:self.pressedAt];
    if (command != NSNotFound) {
        BOOL again = event.isARepeat && (self.textHeld || command == BPCommandDelete || command == BPCommandAdd ||
                                        command == BPCommandSave || command == BPCommandPhoto ||
                                        command == BPCommandCrop);
        return (stale || again) && !edits;
    }
    if (event.window != self.window || (event.modifierFlags & NSEventModifierFlagCommand)) return NO;
    // Typing and Tab stay usable during an import.
    if (stale && !typing && event.keyCode != 48) return YES;
    return event.keyCode == 49 && [self ignoresSpace:event];
}

// Space held down, or pressed before focus arrived, must not open a dialog or delete a page.
- (BOOL)ignoresSpace:(NSEvent *)event {
    NSResponder *focus = self.window.firstResponder;
    NSArray<BPButton *> *buttons = self.view.buttons;
    if (focus != buttons[BPCommandAdd] && focus != buttons[BPCommandSave] && focus != buttons[BPCommandDelete] &&
        focus != buttons[BPCommandPhoto] && focus != buttons[BPCommandJPEG] && focus != buttons[BPCommandPNG] &&
        focus != buttons[BPCommandCrop]) {
        return NO;
    }
    return event.isARepeat || event.timestamp <= self.focusRestoredAt;
}

@end

#pragma mark - C interface

static BPController *BPShared;

int32_t bp_ui_open(void) {
    @autoreleasepool {
        if (!NSThread.isMainThread || NSScreen.screens.count == 0) {
            return 0;
        }
        if (!BPShared) {
            [NSApplication sharedApplication];
            [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
            BPShared = [[BPController alloc] init];
            NSApp.delegate = BPShared;
            [BPShared open];
            [NSApp finishLaunching];
            [NSApp activate];
        }
        return BPShared.window.visible ? 1 : 0;
    }
}

int32_t bp_ui_next(void) {
    @autoreleasepool {
        return BPShared ? [BPShared nextAction] : BPActionQuit;
    }
}

uint64_t bp_ui_a(void) {
    return BPShared.current.a;
}

uint64_t bp_ui_b(void) {
    if (BPShared.current.action == BPActionAdd) return BPShared.queue.firstObject.action == BPActionAdd;
    if (BPShared.current.action == BPActionTarget) return BPShared.queue.firstObject.action == BPActionSave;
    return BPShared.current.b;
}

uint64_t bp_ui_len(void) {
    return BPShared.current.bytes.length;
}

void bp_ui_copy(uint8_t *out, size_t n) {
    NSData *bytes = BPShared.current.bytes;
    if (out && bytes.length > 0) {
        memcpy(out, bytes.bytes, MIN(n, bytes.length));
    }
}

void bp_ui_update(uint64_t pages, uint64_t selected, uint64_t flags, const uint8_t *status, size_t n) {
    @autoreleasepool {
        BPShared.pages = pages;
        BPShared.selected = pages == 0 ? 0 : MIN(selected, pages - 1);
        BPShared.flags = flags;
        NSString *text = status ? [[NSString alloc] initWithBytes:status length:n encoding:NSUTF8StringEncoding] : nil;
        [BPShared showStatus:text ?: @""];
        [BPShared showSelection];
        [BPShared refresh];
    }
}

void bp_ui_preview(const uint8_t *pdf, size_t n) {
    @autoreleasepool {
        [BPShared clearComparison];
        BPShared.previewData = pdf && n > 0 ? [NSData dataWithBytes:pdf length:n] : nil;
        [BPShared loadPreview];
    }
}

// Runs after bp_ui_preview and before bp_ui_update. The bytes are borrowed for this call only.
void bp_ui_compare(uint64_t mode, const uint8_t *pdf, size_t n) {
    @autoreleasepool {
        [BPShared compare:mode pdf:pdf length:n];
    }
}

void bp_ui_close(void) {
    @autoreleasepool {
        [BPShared clearComparison];
        [BPShared close];
        BPShared = nil;
    }
}

// A queued Escape cancels the current job before it can publish.
// Discard input made while the editor was busy. A preceding key repeat
// must neither hide Escape nor reenter the save panel after publication.
int32_t bp_ui_cancel_pending(void) {
    @autoreleasepool {
        BOOL cancelled = NO;
        // Caps Lock is left out, so it cannot hide Command-Q or Command-W.
        const NSEventModifierFlags held = NSEventModifierFlagCommand | NSEventModifierFlagShift |
                                          NSEventModifierFlagOption | NSEventModifierFlagControl;
        NSEvent *key;
        while ((key = [NSApp nextEventMatchingMask:NSEventMaskKeyDown untilDate:NSDate.distantPast
                                             inMode:NSDefaultRunLoopMode dequeue:YES])) {
            if (key.keyCode == 53) cancelled = YES;
            if ((key.modifierFlags & held) == NSEventModifierFlagCommand) {
                NSString *letter = key.characters.lowercaseString;
                if ([letter isEqualToString:@"q"] || [letter isEqualToString:@"w"]) BPShared.quitting = YES;
            }
        }
        return cancelled || BPShared.quitting;
    }
}
