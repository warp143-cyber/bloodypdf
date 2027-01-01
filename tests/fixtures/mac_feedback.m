// Checks accessible names and photo settings feedback with the real views, without showing a window.
// Usage: mac_feedback name|photo
// Prints "passed" on success. Exits with 2 if a check fails.
#include <stdio.h>
#include <stdlib.h>
#include "../../apps/desktop/macos.m"

static void BPCheck(BOOL passed, NSString *subject, NSString *message) {
    if (passed) return;
    fprintf(stderr, "%s: %s\n", subject.UTF8String, message.UTF8String);
    exit(2);
}

static NSTextField *BPFindLabel(NSView *view, NSString *text) {
    if ([view isKindOfClass:NSTextField.class]) {
        NSTextField *field = (NSTextField *)view;
        if (!field.editable && [field.stringValue isEqualToString:text]) return field;
    }
    for (NSView *child in view.subviews) {
        NSTextField *found = BPFindLabel(child, text);
        if (found) return found;
    }
    return nil;
}

static void BPCheckSizeLimitName(void) {
    BPController *controller = [[BPController alloc] init];
    BPWorkspaceView *view = [[BPWorkspaceView alloc] initWithActions:controller];
    NSTextField *label = BPFindLabel(view, @"Size limit");
    BPCheck(label != nil && !label.hiddenOrHasHiddenAncestor, @"size limit", @"the visible label is missing");
    NSString *name = view.targetField.accessibilityLabel;
    BPCheck([name isEqualToString:label.stringValue], @"size limit",
            [NSString stringWithFormat:@"the accessible name is \"%@\"", name]);
}

// Reports the edit through the field's delegate, as AppKit does while someone types.
static void BPType(BPPhotoForm *form, NSString *key, NSString *text) {
    NSTextField *field = (NSTextField *)form.controls[key];
    field.stringValue = text;
    id<NSTextFieldDelegate> delegate = field.delegate;
    BPCheck([delegate respondsToSelector:@selector(controlTextDidChange:)], key,
            @"no delegate receives text changes");
    [delegate controlTextDidChange:[NSNotification notificationWithName:NSControlTextDidChangeNotification
                                                                 object:field]];
    BPCheck([field.stringValue isEqualToString:text], key, @"the text change altered the entry");
}

static void BPCheckWarning(BPPhotoForm *form, NSString *key) {
    BPCheck([form.warning.stringValue isEqualToString:@"Detail may be lost"], key, @"the lossy warning was lost");
}

static void BPCheckRejected(BPPhotoForm *form, NSString *key) {
    [form apply:nil];
    const BPPhotoRange *range = BPPhotoRangeFor(key);
    NSString *expected = range ? range->problem
                               : @"Enter crop as x,y,width,height in whole pixels. Width and height must be above 0.";
    BPCheck(form.result == nil, key, @"Apply accepted an invalid entry");
    BPCheck([form.problem.stringValue isEqualToString:expected], key, @"Apply did not explain the problem");
    BPCheckWarning(form, key);
}

static void BPCheckCorrected(BPPhotoForm *form, NSString *key, NSString *text) {
    BPType(form, key, text);
    BPCheck(form.problem.stringValue.length == 0, key, @"the old problem is still shown after a correction");
    BPCheck(form.result == nil, key, @"a text change applied the settings");
    BPCheckWarning(form, key);
}

static void BPCheckField(NSString *key, NSString *invalid, NSString *valid, NSString *options) {
    BPPhotoForm *form = [[BPPhotoForm alloc] init];
    NSMutableDictionary<NSString *, NSString *> *values = [@{
        @"--paper" : BPPhotoCustom, BPPhotoWidth : @"200", BPPhotoHeight : @"100", @"--preset" : @"lossy",
    } mutableCopy];
    values[key] = invalid;
    [form showValues:values];
    BPCheck(form.problem.stringValue.length == 0, key, @"a problem is shown before Apply");
    BPCheckRejected(form, key);
    BPCheckCorrected(form, key, valid);

    // Clearing the message must not skip the check on the next Apply.
    BPType(form, key, invalid);
    BPCheckRejected(form, key);
    BPCheckCorrected(form, key, valid);
    [form apply:nil];
    NSString *result = [form.result stringByReplacingOccurrencesOfString:@"\t" withString:@" "];
    BPCheck([result isEqualToString:options], key,
            [NSString stringWithFormat:@"Apply returned \"%@\"", result]);
    BPCheck(form.problem.stringValue.length == 0, key, @"a problem is shown after a valid Apply");
    BPCheckWarning(form, key);
    BPCheck(!form.panel.visible, key, @"the panel was shown");
}

static void BPCheckPhotoFeedback(void) {
    // Only the Paper popup uses "custom" to request width and height.
    BPPhotoForm *form = [[BPPhotoForm alloc] init];
    [form showValues:@{@"--dpi": @"custom", @"--preset": @"lossy"}];
    BPCheckRejected(form, @"--dpi");
    BPCheckCorrected(form, @"--dpi", @"300");
    [form apply:nil];
    BPCheck([form.result isEqualToString:@"--dpi\t300\t--preset\tlossy"], @"--dpi",
            @"Correcting the resolution changed the paper");
    BPCheckField(@"--dpi", @"custom", @"150", @"--paper 200x100mm --dpi 150 --preset lossy");
    BPCheckField(@"--source-dpi", @"custom", @"300", @"--paper 200x100mm --source-dpi 300 --preset lossy");
    BPCheckField(@"--margin-mm", @"custom", @"5", @"--paper 200x100mm --margin-mm 5 --preset lossy");
    BPCheckField(@"--crop", @"custom", @"1,2,30,40", @"--paper 200x100mm --preset lossy --crop 1,2,30,40");

    BPCheckField(@"--margin-mm", @"abc", @"12,5", @"--paper 200x100mm --margin-mm 12.5 --preset lossy");
    BPCheckField(BPPhotoWidth, @"0", @"210", @"--paper 210x100mm --preset lossy");
    BPCheckField(BPPhotoHeight, @"5080.01", @"110", @"--paper 200x110mm --preset lossy");
    BPCheckField(@"--dpi", @"0", @"150", @"--paper 200x100mm --dpi 150 --preset lossy");
    BPCheckField(@"--source-dpi", @"72.5", @"300", @"--paper 200x100mm --source-dpi 300 --preset lossy");
    BPCheckField(@"--crop", @"0,0,0,10", @"1, 2, 30, 40", @"--paper 200x100mm --preset lossy --crop 1,2,30,40");
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        NSString *mode = argc == 2 ? @(argv[1]) : @"";
        BOOL name = [mode isEqualToString:@"name"];
        BPCheck(name || [mode isEqualToString:@"photo"], @"usage", @"expected name or photo");
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
        if (name) {
            BPCheckSizeLimitName();
        } else {
            BPCheckPhotoFeedback();
        }
        puts("passed");
    }
    return 0;
}
