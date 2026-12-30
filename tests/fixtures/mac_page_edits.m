// Turns and crops pages through the real toolbar, menus, keys and crop dialog, without showing a window.
// Usage: mac_page_edits SCENARIO
// Prints "passed". Exits with 2 if a check fails. Controls are found by the names that a person sees.
#include <stdio.h>
#include <stdlib.h>
#import <objc/runtime.h>
#include "../../apps/desktop/macos.m"

// The numbers that the shared editor reads.
static const int BPTurnEvent = 13, BPCropEvent = 14;
static NSString *const BPMessage = @"Hide this much from each edge, in points (72 points = 1 inch). "
                                   @"The hidden part stays in the file.";

@interface BPQuietController : BPController
@end

@implementation BPQuietController
// Keep the test from posting application events.
- (void)wake {
}
@end

static void BPCheck(BOOL passed, NSString *message) {
    if (passed) return;
    fprintf(stderr, "%s\n", message.UTF8String);
    exit(2);
}

#pragma mark Sheets that stay off the screen

static NSWindow *BPSheet, *BPSheetOwner;
static void (^BPSheetDone)(NSModalResponse);
static NSUInteger BPSheetsOpened;

static void BPStayOffscreen(id window, SEL command, id sender) {
}

static NSWindow *BPKeyRequest; // The last window that asked for the keyboard.

static void BPMakeKey(NSWindow *window, SEL command) {
    BPKeyRequest = window;
}

static void BPBeginSheet(NSWindow *owner, SEL command, NSWindow *sheet, void (^done)(NSModalResponse)) {
    BPSheet = sheet;
    BPSheetOwner = owner;
    BPSheetDone = [done copy];
    BPSheetsOpened++;
}

static void BPEndSheet(NSWindow *owner, SEL command, NSWindow *sheet, NSModalResponse response) {
    void (^done)(NSModalResponse) = BPSheetDone;
    BPSheet = nil;
    BPSheetDone = nil;
    if (done) done(response);
    [NSNotificationCenter.defaultCenter postNotificationName:NSWindowDidEndSheetNotification object:owner];
}

static id BPAttachedSheet(NSWindow *window, SEL command) {
    return window == BPSheetOwner ? BPSheet : nil;
}

static id BPSheetParent(NSWindow *window, SEL command) {
    return window == BPSheet ? BPSheetOwner : nil;
}

static void BPReplace(SEL command, IMP replacement) {
    method_setImplementation(class_getInstanceMethod(NSWindow.class, command), replacement);
}

#pragma mark Helpers

// The real launch path. Only the calls that would show a window are replaced.
static BPController *BPLaunch(uint64_t pages, uint64_t selected) {
    BPController *controller = [[BPQuietController alloc] init];
    [controller open];
    controller.pages = pages;
    controller.selected = selected;
    controller.flags = BPCanSave;
    [controller refresh];
    return controller;
}

static BPButton *BPFindButton(NSView *view, NSString *title) {
    if ([view isKindOfClass:BPButton.class] && [((BPButton *)view).title isEqualToString:title]) {
        return (BPButton *)view;
    }
    for (NSView *child in view.subviews) {
        BPButton *found = BPFindButton(child, title);
        if (found) return found;
    }
    return nil;
}

static BPButton *BPNamedButton(NSView *view, NSString *title) {
    BPButton *button = BPFindButton(view, title);
    BPCheck(button != nil, [title stringByAppendingString:@": the button is missing"]);
    BPCheck([button.accessibilityLabel isEqualToString:title],
            [title stringByAppendingString:@": the accessible name differs from the title"]);
    return button;
}

static NSMenuItem *BPPageItem(NSString *title) {
    NSMenuItem *item = [[NSApp.mainMenu itemWithTitle:@"Page"].submenu itemWithTitle:title];
    BPCheck(item != nil, [title stringByAppendingString:@": the Page menu item is missing"]);
    return item;
}

static void BPChoose(NSString *title) {
    NSMenuItem *item = BPPageItem(title);
    [item.menu update]; // Opening the menu does this. A disabled item then does nothing.
    [item.menu performActionForItemAtIndex:[item.menu indexOfItem:item]];
}

// Describes and empties the queue. Each event reads "action a b [text]".
static NSString *BPTakeQueue(BPController *controller) {
    NSMutableArray<NSString *> *lines = [NSMutableArray array];
    for (BPEvent *event in controller.queue) {
        NSString *text = [[NSString alloc] initWithData:event.bytes ?: NSData.data encoding:NSUTF8StringEncoding];
        [lines addObject:[NSString stringWithFormat:@"%d %llu %llu [%@]", (int)event.action, event.a, event.b, text]];
    }
    [controller.queue removeAllObjects];
    return [lines componentsJoinedByString:@"; "];
}

static void BPExpectQueue(BPController *controller, NSString *expected, NSString *step) {
    NSString *sent = BPTakeQueue(controller);
    BPCheck([sent isEqualToString:expected],
            [NSString stringWithFormat:@"%@: expected \"%@\", got \"%@\"", step, expected, sent]);
}

static NSString *BPTurn(uint64_t page, int quarters) {
    return [NSString stringWithFormat:@"%d %llu %d []", BPTurnEvent, page, quarters];
}

static NSString *BPCrop(uint64_t page, NSString *text) {
    return [NSString stringWithFormat:@"%d %llu 0 [%@]", BPCropEvent, page, text];
}

static NSEvent *BPKey(NSWindow *window, NSString *characters, unsigned short code, BOOL repeat) {
    return [NSEvent keyEventWithType:NSEventTypeKeyDown location:NSZeroPoint modifierFlags:0 timestamp:1000
                        windowNumber:window.windowNumber context:nil characters:characters
         charactersIgnoringModifiers:characters isARepeat:repeat keyCode:code];
}

// Key codes on a US keyboard.
static const CGKeyCode BPKeyC = 8, BPKeyL = 37, BPKeyR = 15;

// Filters the key as nextAction does, then gives it to the real menu. AppKit resolves Command-Shift-C
// from the keyboard event below. An event made only from characters would go to Copy.
static void BPPress(BPController *controller, CGKeyCode code, CGEventFlags flags, BOOL repeat) {
    CGEventRef key = CGEventCreateKeyboardEvent(NULL, code, true);
    BPCheck(key != NULL, @"could not create the key event");
    CGEventSetFlags(key, flags | kCGEventFlagMaskCommand);
    CGEventSetIntegerValueField(key, kCGKeyboardEventAutorepeat, repeat);
    NSEvent *event = [NSEvent eventWithCGEvent:key];
    CFRelease(key);
    BPCheck(event.type == NSEventTypeKeyDown && event.isARepeat == repeat, @"the key event is wrong");
    if (![controller ignoresEvent:event]) [NSApp.mainMenu performKeyEquivalent:event];
}

#pragma mark Crop dialog

static NSView *BPDialog(void) {
    BPCheck(BPSheet != nil, @"crop: the dialog did not open");
    return BPSheet.contentView;
}

static NSArray<NSTextField *> *BPTextFields(NSView *view, BOOL editable) {
    NSMutableArray<NSTextField *> *found = [NSMutableArray array];
    if ([view isKindOfClass:NSTextField.class] && ((NSTextField *)view).editable == editable) {
        [found addObject:(NSTextField *)view];
    }
    for (NSView *child in view.subviews) [found addObjectsFromArray:BPTextFields(child, editable)];
    return found;
}

// Selects each field and types over it, as a person using Tab does.
static void BPType(NSArray<NSString *> *values) {
    NSArray<NSTextField *> *fields = BPTextFields(BPDialog(), YES);
    BPCheck(fields.count == 4, @"crop: expected four fields");
    for (NSUInteger i = 0; i < 4; i++) {
        BPCheck([BPSheet makeFirstResponder:fields[i]], @"crop: a field refused the focus");
        NSTextView *editor = (NSTextView *)fields[i].currentEditor;
        [editor selectAll:nil];
        [editor insertText:values[i] replacementRange:editor.selectedRange];
    }
}

static void BPFinishCrop(NSString *button) {
    [BPNamedButton(BPDialog(), button) performClick:nil];
    BPCheck(BPSheet == nil, [button stringByAppendingString:@": the dialog stayed open"]);
}

static void BPTestCropForm(BPController *controller) {
    BPChoose(@"Crop");
    [BPDialog() layoutSubtreeIfNeeded];
    NSArray<NSTextField *> *fields = BPTextFields(BPDialog(), YES);
    BPCheck([BPSheet.title isEqualToString:@"Crop page"], @"crop: wrong dialog title");
    NSArray<NSString *> *names = @[ @"Left", @"Top", @"Right", @"Bottom" ];
    NSArray<NSString *> *labels = [BPTextFields(BPDialog(), NO) valueForKey:@"stringValue"];
    BPCheck([labels containsObject:@"Crop page"] && [labels containsObject:BPMessage], @"crop: wrong text");
    BPCheck([[fields valueForKey:@"accessibilityLabel"] isEqualToArray:names], @"crop: wrong field names");
    CGFloat above = CGFLOAT_MAX;
    for (NSUInteger i = 0; i < names.count; i++) {
        BPCheck([labels containsObject:names[i]], @"crop: a visible label is missing");
        BPCheck([fields[i].stringValue isEqualToString:@"0"], @"crop: a field does not start at 0");
        CGFloat top = NSMaxY([fields[i] convertRect:fields[i].bounds toView:nil]);
        BPCheck(top < above, @"crop: the fields are out of order");
        above = top;
    }
    BPCheck(BPSheet.initialFirstResponder == fields[0], @"crop: typing does not start in Left");
    BPFinishCrop(@"Crop");
    BPExpectQueue(controller, BPCrop(1, @"0,0,0,0"), @"unchanged crop");
}

static void BPTestCropValues(BPController *controller) {
    NSArray<NSArray *> *cases = @[
        @[ @[ @"10", @"20", @"30", @"40" ], @"10,20,30,40" ],
        @[ @[ @"", @"5", @"  ", @"0" ], @"0,5,0,0" ],
        // The shared editor explains these, so they are passed on unchanged.
        @[ @[ @"1.5", @" 7", @"-1", @"abc" ], @"1.5, 7,-1,abc" ],
        @[ @[ @"1,2", @"0", @"0", @"0" ], @"1,2,0,0,0" ],
    ];
    for (NSArray *values in cases) {
        BPChoose(@"Crop");
        for (NSTextField *field in BPTextFields(BPDialog(), YES)) {
            BPCheck([field.stringValue isEqualToString:@"0"], @"crop: an old value was kept");
        }
        BPType(values[0]);
        BPFinishCrop(@"Crop");
        BPExpectQueue(controller, BPCrop(1, values[1]), @"typed crop");
    }
    BPChoose(@"Crop");
    BPType(@[ @"10", @"20", @"30", @"40" ]);
    BPFinishCrop(@"Show whole page");
    BPExpectQueue(controller, BPCrop(1, @""), @"whole page");
    BPChoose(@"Crop");
    BPType(@[ @"10", @"20", @"30", @"40" ]);
    BPFinishCrop(@"Cancel");
    BPExpectQueue(controller, @"", @"cancelled crop");

    // The dialog belongs to the page it was opened for.
    BPChoose(@"Crop");
    controller.selected = 0;
    BPFinishCrop(@"Show whole page");
    BPExpectQueue(controller, BPCrop(1, @""), @"crop after the selection changed");
}

static void BPTestCropKeys(BPController *controller) {
    BPChoose(@"Crop");
    BPType(@[ @"1", @"2", @"3", @"4" ]);
    BPCheck([BPSheet performKeyEquivalent:BPKey(BPSheet, @"\r", 36, NO)],@"crop: Return was not handled");
    BPExpectQueue(controller, BPCrop(1, @"1,2,3,4"), @"Return");
    BPChoose(@"Crop");
    BPCheck([BPSheet performKeyEquivalent:BPKey(BPSheet, @"\033", 53, NO)], @"crop: Escape was not handled");
    BPCheck(BPSheet == nil, @"crop: Escape left the dialog open");
    BPExpectQueue(controller, @"", @"Escape");
}

#pragma mark Commands

static void BPTestButtons(BPController *controller) {
    for (uint64_t pages = 1; pages <= 3; pages += 2) {
        uint64_t page = pages - 1;
        controller.pages = pages;
        controller.selected = page;
        [controller refresh];
        [BPNamedButton(controller.view, @"Rotate left") performClick:nil];
        BPExpectQueue(controller, BPTurn(page, 3), @"Rotate left button");
        [BPNamedButton(controller.view, @"Rotate right") performClick:nil];
        BPExpectQueue(controller, BPTurn(page, 1), @"Rotate right button");
        [BPNamedButton(controller.view, @"Crop") performClick:nil];
        BPFinishCrop(@"Show whole page");
        BPExpectQueue(controller, BPCrop(page, @""), @"Crop button");
    }
}

static void BPTestMenu(BPController *controller) {
    controller.pages = 1;
    controller.selected = 0;
    BPChoose(@"Rotate left");
    BPExpectQueue(controller, BPTurn(0, 3), @"Rotate left item");
    BPChoose(@"Rotate right");
    BPExpectQueue(controller, BPTurn(0, 1), @"Rotate right item");
    BPChoose(@"Crop");
    BPFinishCrop(@"Crop");
    BPExpectQueue(controller, BPCrop(0, @"0,0,0,0"), @"Crop item");
}

static void BPTestHeldCrop(BPController *controller) {
    const CGEventFlags shift = kCGEventFlagMaskShift;
    BPPress(controller, BPKeyC, shift, NO);
    BPCheck(BPSheetsOpened == 1, @"Command-Shift-C did not open the crop dialog");
    BPPress(controller, BPKeyC, shift, YES);
    BPFinishCrop(@"Cancel");
    BPPress(controller, BPKeyC, shift, YES);
    BPCheck(BPSheetsOpened == 1, @"a held Command-Shift-C opened the crop dialog again");
    BPPress(controller, BPKeyC, shift, NO);
    BPCheck(BPSheetsOpened == 2, @"the next Command-Shift-C did not open the crop dialog");
    BPFinishCrop(@"Cancel");
    BPExpectQueue(controller, @"", @"cancelled shortcuts");

    // Holding Space on the button must not open the dialog again after it closes.
    [controller.window makeFirstResponder:BPNamedButton(controller.view, @"Crop")];
    BPCheck(![controller ignoresEvent:BPKey(controller.window, @" ", 49, NO)], @"Space on Crop was ignored");
    BPCheck([controller ignoresEvent:BPKey(controller.window, @" ", 49, YES)], @"a held Space reaches Crop");
}

static void BPTestShortcuts(BPController *controller) {
    controller.pages = 1;
    controller.selected = 0;
    for (int hold = 0; hold < 3; hold++) { // A held key turns the page again.
        BPPress(controller, BPKeyL, 0, hold > 0);
        BPExpectQueue(controller, BPTurn(0, 3), @"Command-L");
    }
    for (int hold = 0; hold < 3; hold++) {
        BPPress(controller, BPKeyR, 0, hold > 0);
        BPExpectQueue(controller, BPTurn(0, 1), @"Command-R");
    }
    BPPress(controller, BPKeyC, 0, NO);
    BPCheck(BPSheetsOpened == 0, @"Command-C opened the crop dialog");
    BPExpectQueue(controller, @"", @"Command-C");
    BPTestHeldCrop(controller);
}

static void BPExpectRefused(BPController *controller, BOOL buttonsOff, NSString *step) {
    NSUInteger opened = BPSheetsOpened, waiting = controller.queue.count;
    for (NSString *title in @[ @"Rotate left", @"Rotate right", @"Crop" ]) {
        BPButton *button = BPNamedButton(controller.view, title);
        BPCheck(!buttonsOff || !button.enabled, [step stringByAppendingString:@": a button is enabled"]);
        BPCheck(![controller validateMenuItem:BPPageItem(title)],
                [step stringByAppendingString:@": a menu item is enabled"]);
        [button performClick:nil];
        [controller runCommand:button]; // Accessibility can act without a click.
        BPChoose(title);
    }
    BPPress(controller, BPKeyL, 0, NO);
    BPPress(controller, BPKeyR, 0, NO);
    BPPress(controller, BPKeyC, kCGEventFlagMaskShift, NO);
    BPCheck(BPSheetsOpened == opened, [step stringByAppendingString:@": the crop dialog opened"]);
    BPCheck(controller.queue.count == waiting, [step stringByAppendingString:@": an event was sent"]);
}

static void BPTestDisabled(BPController *controller) {
    controller.pages = controller.selected = 0;
    [controller refresh];
    BPExpectRefused(controller, YES, @"no pages");

    controller.pages = 2;
    [controller refresh];
    for (NSString *title in @[ @"Rotate left", @"Rotate right", @"Crop" ]) {
        BPCheck(BPNamedButton(controller.view, title).enabled, @"a button stayed disabled with pages");
        BPCheck([controller validateMenuItem:BPPageItem(title)], @"a menu item stayed disabled with pages");
    }
    [controller send:BPActionSave a:0 b:0 text:@"copy.pdf"];
    BPExpectRefused(controller, NO, @"waiting save");
    [controller.queue removeAllObjects];

    BPChoose(@"Crop");
    BPExpectRefused(controller, NO, @"open dialog");
    BPFinishCrop(@"Cancel");
    controller.quitting = YES;
    BPExpectRefused(controller, NO, @"closing");
}

// Without this, the first click after a dialog only gives the window focus.
static void BPTestFocusAfterDialog(BPController *controller) {
    for (NSString *title in @[ @"Cancel", @"Crop" ]) {
        BPChoose(@"Crop");
        BPKeyRequest = nil;
        BPFinishCrop(title);
        BPCheck(BPKeyRequest == controller.window,
                [title stringByAppendingString:@": the window did not get focus back"]);
    }
}

#pragma mark Layout and appearance

static NSArray<NSControl *> *BPVisibleControls(NSView *view) {
    NSMutableArray<NSControl *> *found = [NSMutableArray array];
    if ([view isKindOfClass:NSControl.class] && !view.hiddenOrHasHiddenAncestor) [found addObject:(NSControl *)view];
    for (NSView *child in view.subviews) [found addObjectsFromArray:BPVisibleControls(child)];
    return found;
}

// An empty label takes no room, so it cannot cover anything.
static void BPCheckControls(NSView *root, NSString *step) {
    NSArray<NSControl *> *controls = BPVisibleControls(root);
    for (NSUInteger i = 0; i < controls.count; i++) {
        NSControl *control = controls[i];
        NSRect frame = [control convertRect:control.bounds toView:root];
        NSString *name = [NSString stringWithFormat:@"%@, %@", step, control.accessibilityLabel ?: control.stringValue];
        BPCheck(NSContainsRect(NSInsetRect(root.bounds, -0.5, -0.5), frame),
                [name stringByAppendingString:@": outside the window"]);
        BOOL button = [control isKindOfClass:BPButton.class];
        BPCheck(!button || NSWidth(frame) >= control.intrinsicContentSize.width - 0.5,
                [name stringByAppendingString:@": the title is clipped"]);
        for (NSUInteger k = i + 1; k < controls.count; k++) {
            NSRect both = NSIntersectionRect(frame, [controls[k] convertRect:controls[k].bounds toView:root]);
            BPCheck(NSWidth(both) < 0.5 || NSHeight(both) < 0.5, [name stringByAppendingString:@": overlaps a control"]);
        }
    }
}

static void BPTestLayout(BPController *controller) {
    BPNamedButton(controller.view, @"Rotate left");
    NSSize least = controller.window.contentMinSize;
    BPCheck(least.width <= 860 && least.height <= 560, @"the smallest window grew");
    // Shrink again at the end, because a wide layout must not hold the window open.
    const CGFloat widths[] = {least.width, 940, 1040, 1080, 1120, 1600, 1080, least.width};
    for (size_t i = 0; i < sizeof widths / sizeof *widths; i++) {
        [controller.window setContentSize:NSMakeSize(widths[i], least.height)];
        [controller.view layoutSubtreeIfNeeded];
        NSString *step = [NSString stringWithFormat:@"width %.0f", widths[i]];
        BPCheck(fabs(NSWidth(controller.view.frame) - widths[i]) < 0.5, [step stringByAppendingString:@": refused"]);
        BPCheckControls(controller.view, step);
        BPCheck(NSHeight(controller.view.split.frame) >= 300, [step stringByAppendingString:@": no room for pages"]);
    }
    BPChoose(@"Crop");
    [BPDialog() layoutSubtreeIfNeeded];
    BPCheckControls(BPDialog(), @"crop dialog");
    for (NSTextField *label in BPTextFields(BPDialog(), NO)) {
        NSSize needed = [label.cell cellSizeForBounds:NSMakeRect(0, 0, NSWidth(label.bounds), CGFLOAT_MAX)];
        BPCheck(needed.height <= NSHeight(label.bounds) + 0.5, @"crop dialog: a text is clipped");
    }
}

static NSData *BPPicture(NSView *view) {
    [view layoutSubtreeIfNeeded];
    NSBitmapImageRep *image = [view bitmapImageRepForCachingDisplayInRect:view.bounds];
    [view cacheDisplayInRect:view.bounds toBitmapImageRep:image];
    return [image representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
}

// The workspace has one light palette. Dark mode must not change parts of it.
static void BPTestAppearance(BPController *controller) {
    NSMutableArray<NSData *> *windows = [NSMutableArray array], *dialogs = [NSMutableArray array];
    BPPicture(controller.view); // The split divider changes color after its first drawing.
    for (NSAppearanceName name in @[ NSAppearanceNameAqua, NSAppearanceNameDarkAqua ]) {
        NSApp.appearance = [NSAppearance appearanceNamed:name];
        [windows addObject:BPPicture(controller.view)];
        BPChoose(@"Crop");
        BPCheck([BPSheet.effectiveAppearance.name isEqualToString:controller.window.effectiveAppearance.name],
                @"the crop dialog and its window have different appearances");
        [dialogs addObject:BPPicture(BPDialog())];
        BPFinishCrop(@"Cancel");
    }
    BPCheck([windows[0] isEqualToData:windows[1]], @"dark mode changes the workspace");
    BPCheck([dialogs[0] isEqualToData:dialogs[1]], @"dark mode changes the crop dialog");
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        NSDictionary<NSString *, void (^)(BPController *)> *scenarios = @{
            @"buttons" : ^(BPController *c) { BPTestButtons(c); },
            @"menu" : ^(BPController *c) { BPTestMenu(c); },
            @"shortcuts" : ^(BPController *c) { BPTestShortcuts(c); },
            @"disabled" : ^(BPController *c) { BPTestDisabled(c); },
            @"crop-form" : ^(BPController *c) { BPTestCropForm(c); },
            @"crop-values" : ^(BPController *c) { BPTestCropValues(c); },
            @"crop-keys" : ^(BPController *c) { BPTestCropKeys(c); },
            @"focus" : ^(BPController *c) { BPTestFocusAfterDialog(c); },
            @"layout" : ^(BPController *c) { BPTestLayout(c); },
            @"appearance" : ^(BPController *c) { BPTestAppearance(c); },
        };
        void (^run)(BPController *) = argc == 2 ? scenarios[@(argv[1])] : nil;
        BPCheck(run != nil, @"expected a known SCENARIO");
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
        BPReplace(@selector(makeKeyAndOrderFront:), (IMP)BPStayOffscreen);
        BPReplace(@selector(makeKeyWindow), (IMP)BPMakeKey);
        BPReplace(@selector(beginSheet:completionHandler:), (IMP)BPBeginSheet);
        BPReplace(@selector(endSheet:returnCode:), (IMP)BPEndSheet);
        BPReplace(@selector(attachedSheet), (IMP)BPAttachedSheet);
        BPReplace(@selector(sheetParent), (IMP)BPSheetParent);
        BPController *controller = BPLaunch(2, 1);
        run(controller);
        for (NSWindow *window in NSApp.windows) BPCheck(!window.visible, @"the test showed a window");
        puts("passed");
    }
    return 0;
}
