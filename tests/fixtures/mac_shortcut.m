// Holds shortcuts down through the real desktop controller and menus, without a window.
// Usage: mac_shortcut
// Prints the number of checks that passed. Exits with 2 if a check fails.
#include <stdio.h>
#include <stdlib.h>
#include "../../apps/desktop/macos.m"

// Records the panels that would open. Key filtering, menus and validation stay real.
@interface BPShortcutController : BPController
@property(nonatomic, strong) NSMutableArray<NSNumber *> *performed;
@end

@implementation BPShortcutController
// Keep the test from posting application events.
- (void)wake {
}

- (void)chooseFiles {
    [self.performed addObject:@(BPCommandAdd)];
}

- (void)chooseDestination:(BPAction)action {
    [self.performed addObject:@(action == BPActionSave ? BPCommandSave : BPCommandJPEG)];
}

- (void)openPhotoSettings:(id)sender {
    [self.performed addObject:@(BPCommandPhoto)];
}
@end

typedef struct {
    const char *name;
    BPCommand command;
    unichar key, unmodified;
    unsigned short code;
    NSEventModifierFlags modifiers;
    BOOL repeats; // Holding the keys performs the command again.
} BPShortcut;

static const BPShortcut BPShortcuts[] = {
    {"Command-S", BPCommandSave, 's', 's', 1, NSEventModifierFlagCommand, NO},
    {"Command-O", BPCommandAdd, 'o', 'o', 31, NSEventModifierFlagCommand, NO},
    {"Command-Shift-P", BPCommandPhoto, 'P', 'p', 35, NSEventModifierFlagCommand | NSEventModifierFlagShift, NO},
    {"Command-Delete", BPCommandDelete, NSBackspaceCharacter, NSBackspaceCharacter, 51, NSEventModifierFlagCommand, NO},
    // Undo shows that only the commands above drop their repeats.
    {"Command-Z", BPCommandUndo, 'z', 'z', 6, NSEventModifierFlagCommand, YES},
};

static NSUInteger BPChecks;

static void BPCheck(BOOL passed, const char *name, const char *step, const char *message) {
    if (passed) {
        BPChecks++;
        return;
    }
    fprintf(stderr, "%s, %s: %s\n", name, step, message);
    exit(2);
}

static NSEvent *BPKeyDown(const BPShortcut *shortcut, BOOL repeat) {
    static NSTimeInterval time = 1000;
    time += 0.1;
    return [NSEvent keyEventWithType:NSEventTypeKeyDown location:NSZeroPoint modifierFlags:shortcut->modifiers
                           timestamp:time windowNumber:0 context:nil
                          characters:[NSString stringWithCharacters:&shortcut->key length:1]
         charactersIgnoringModifiers:[NSString stringWithCharacters:&shortcut->unmodified length:1]
                           isARepeat:repeat keyCode:shortcut->code];
}

// Page changes are queued rather than shown in a panel. Emptying the queue also keeps
// the next key from being ignored just because work is waiting.
static void BPTakeQueued(BPShortcutController *controller) {
    for (BPEvent *event in controller.queue) {
        BPCommand command = event.action == BPActionDelete ? BPCommandDelete
                          : event.action == BPActionUndo ? BPCommandUndo : BPCommandTarget;
        [controller.performed addObject:@(command)];
    }
    [controller.queue removeAllObjects];
}

// Filters the event as nextAction does, then gives it to the real menu.
static void BPPress(BPShortcutController *controller, const BPShortcut *shortcut, BOOL repeat, const char *step) {
    [controller.performed removeAllObjects];
    NSEvent *event = BPKeyDown(shortcut, repeat);
    BPCheck(event.type == NSEventTypeKeyDown && event.isARepeat == repeat, shortcut->name, step,
            "could not create the key event");
    BOOL expected = !repeat || shortcut->repeats;
    BOOL ignored = [controller ignoresEvent:event];
    BPCheck(ignored == !expected, shortcut->name, step,
            ignored ? "the key was ignored" : "the repeated key was not ignored");
    if (ignored) return;
    BPCheck([NSApp.mainMenu performKeyEquivalent:event], shortcut->name, step, "no menu item took the key");
    BPTakeQueued(controller);
    BPCheck([controller.performed isEqualToArray:@[ @(shortcut->command) ]], shortcut->name, step,
            [NSString stringWithFormat:@"expected command %ld once, got (%@)", (long)shortcut->command,
                                       [controller.performed componentsJoinedByString:@", "]].UTF8String);
}

// In Dvorak with QWERTY Command shortcuts the unmodified letter may be a different command.
static void checkPendingKeys(BPShortcutController *controller) {
    BPShared = controller;
    const BPShortcut keys[] = {
        {"Command-X", BPCommandTarget, 'x', 'q', 7, NSEventModifierFlagCommand, NO},
        {"Command-Q", BPCommandTarget, 'q', 39, 12, NSEventModifierFlagCommand, NO},
        {"Command-W", BPCommandTarget, 'w', ',', 13, NSEventModifierFlagCommand, NO},
    };
    for (size_t i = 0; i < sizeof keys / sizeof *keys; i++) {
        controller.quitting = NO;
        [NSApp postEvent:BPKeyDown(&keys[i], NO) atStart:YES];
        BOOL expected = keys[i].key != 'x';
        BPCheck(bp_ui_cancel_pending() == expected && controller.quitting == expected, keys[i].name,
                "pending write", "mistook a layout character for a shortcut");
    }
    controller.quitting = NO;
    BPShared = nil;
}

int main(int argc, const char **argv) {
    (void)argv;
    @autoreleasepool {
        BPCheck(argc == 1, "mac_shortcut", "startup", "expected no arguments");
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];

        BPShortcutController *controller = [[BPShortcutController alloc] init];
        controller.performed = [NSMutableArray array];
        controller.queue = [NSMutableArray array];
        controller.view = [[BPWorkspaceView alloc] initWithActions:controller];
        controller.pages = 2;
        controller.flags = BPCanSave | BPCanUndo;
        [controller createMenus];

        for (size_t i = 0; i < sizeof BPShortcuts / sizeof *BPShortcuts; i++) {
            const BPShortcut *shortcut = &BPShortcuts[i];
            BPPress(controller, shortcut, NO, "first press");
            BPPress(controller, shortcut, YES, "first repeat");
            BPPress(controller, shortcut, YES, "second repeat");
            BPPress(controller, shortcut, NO, "press after repeats");
        }
        checkPendingKeys(controller);
        for (NSWindow *window in NSApp.windows) {
            if (window.visible) BPCheck(NO, "mac_shortcut", "finish", "a window was shown");
        }
        printf("%lu checks passed\n", (unsigned long)BPChecks);
    }
    return 0;
}
