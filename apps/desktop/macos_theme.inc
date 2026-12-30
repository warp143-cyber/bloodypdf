// Shared colors and controls. Included by macos_view.m, before its layout helpers.
// AppKit dims disabled titles, placeholders and bezels below the contrast minimum, so these
// controls draw their own opaque text, border and focus ring.
#include <stdlib.h>
#include "ui_tokens.h"

static const CGFloat BPTargetSize = BP_HIT, BPMargin = BP_MARGIN, BPGap = BP_GAP;

static NSColor *BPGray(CGFloat white) {
    return [NSColor colorWithSRGBRed:white green:white blue:white alpha:1];
}

// Takes a "#rrggbb" token.
static NSColor *BPToken(const char *hex) {
    unsigned long rgb = strtoul(hex + 1, NULL, 16);
    return [NSColor colorWithSRGBRed:((rgb >> 16) & 255) / 255.0
                               green:((rgb >> 8) & 255) / 255.0
                                blue:(rgb & 255) / 255.0
                               alpha:1];
}

static NSColor *BPBorder(void) {
    BOOL strong = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldIncreaseContrast;
    return strong ? BPToken(BP_TEXT_HEX) : BPToken(BP_BORDER_HEX);
}

static NSColor *BPTextColor(BOOL enabled) {
    return enabled ? BPToken(BP_TEXT_HEX) : BPToken(BP_DISABLED_HEX);
}

static NSColor *BPFillColor(BOOL enabled) {
    return enabled ? BPToken(BP_ACTION_HEX) : BPToken(BP_BASE_HEX);
}

#pragma mark - Drawing

static NSImage *BPSymbol(NSString *name) {
    NSImageSymbolConfiguration *size = [NSImageSymbolConfiguration configurationWithPointSize:13
                                                                                       weight:NSFontWeightMedium];
    return [[NSImage imageWithSystemSymbolName:name accessibilityDescription:nil] imageWithSymbolConfiguration:size];
}

static NSImage *BPTinted(NSImage *image, NSColor *color) {
    return [NSImage imageWithSize:image.size flipped:NO drawingHandler:^BOOL(NSRect rect) {
        [image drawInRect:rect];
        [color set];
        NSRectFillUsingOperation(rect, NSCompositingOperationSourceIn);
        return YES;
    }];
}

// Strokes fully inside the bounds, so nothing is clipped.
static void BPStroke(NSRect bounds, CGFloat radius, CGFloat width, NSColor *color) {
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(bounds, width / 2, width / 2)
                                                         xRadius:radius yRadius:radius];
    path.lineWidth = width;
    [color setStroke];
    [path stroke];
}

static void BPDrawBox(NSRect bounds, CGFloat radius, NSColor *fill, NSColor *border) {
    [fill setFill];
    [[NSBezierPath bezierPathWithRoundedRect:bounds xRadius:radius yRadius:radius] fill];
    BPStroke(bounds, radius, 1, border);
}

// The light inner band separates the ring from the accent fill, which has the same color.
static void BPDrawFocus(NSRect bounds) {
    BPStroke(bounds, BP_RADIUS, 5, BPToken(BP_SURFACE_HEX));
    BPStroke(bounds, BP_RADIUS, 3, BPToken(BP_FOCUS_HEX));
}

static void BPDrawContent(NSImage *image, NSString *title, NSFont *font, NSColor *color, NSRect rect,
                          BOOL centered) {
    NSMutableParagraphStyle *style = [[NSMutableParagraphStyle alloc] init];
    style.lineBreakMode = NSLineBreakByTruncatingTail;
    NSDictionary *attributes = @{
        NSFontAttributeName : font,
        NSForegroundColorAttributeName : color,
        NSParagraphStyleAttributeName : style,
    };
    NSSize text = [title sizeWithAttributes:attributes];
    NSSize icon = image ? image.size : NSZeroSize;
    CGFloat lead = icon.width + (image && title.length ? 4 : 0);
    CGFloat width = MIN(ceil(text.width) + lead, NSWidth(rect));
    CGFloat x = centered ? floor(NSMidX(rect) - width / 2) : NSMinX(rect);
    if (image) {
        [BPTinted(image, color) drawInRect:NSMakeRect(x, floor(NSMidY(rect) - icon.height / 2), icon.width, icon.height)
                                  fromRect:NSZeroRect
                                 operation:NSCompositingOperationSourceOver
                                  fraction:1
                            respectFlipped:YES
                                     hints:nil];
    }
    [title drawInRect:NSMakeRect(x + lead, floor(NSMidY(rect) - text.height / 2), width - lead, ceil(text.height))
        withAttributes:attributes];
}

#pragma mark - Buttons

@interface BPButton : NSButton
@property(nonatomic) BOOL primary;
@property(nonatomic) NSTimeInterval ignoreDownThrough;
- (instancetype)initWithTitle:(NSString *)title symbol:(NSString *)symbol;
@end

@implementation BPButton

- (instancetype)initWithTitle:(NSString *)title symbol:(NSString *)symbol {
    self = [super initWithFrame:NSZeroRect];
    if (self) {
        [self setButtonType:NSButtonTypeMomentaryChange];
        self.bordered = NO;
        self.focusRingType = NSFocusRingTypeNone;
        self.title = title;
        self.accessibilityLabel = title;
        self.font = [NSFont systemFontOfSize:13 weight:NSFontWeightMedium];
        if (symbol) {
            self.image = BPSymbol(symbol);
            self.imagePosition = NSImageLeading;
            self.imageHugsTitle = YES;
        }
        [self setContentHuggingPriority:NSLayoutPriorityDefaultHigh
                         forOrientation:NSLayoutConstraintOrientationHorizontal];
        [self.heightAnchor constraintEqualToConstant:BPTargetSize].active = YES;
        [self.widthAnchor constraintGreaterThanOrEqualToConstant:BPTargetSize].active = YES;
    }
    return self;
}

// Ignore a click queued during a save, but keep the next deliberate click.
- (void)mouseDown:(NSEvent *)event {
    if (self.ignoreDownThrough > 0 && event.timestamp <= self.ignoreDownThrough) return;
    [super mouseDown:event];
}

- (void)setPrimary:(BOOL)primary {
    _primary = primary;
    self.needsDisplay = YES;
}

- (NSSize)intrinsicContentSize {
    return NSMakeSize(ceil(super.intrinsicContentSize.width) + 28, BPTargetSize);
}

- (NSEdgeInsets)alignmentRectInsets {
    return NSEdgeInsetsZero;
}

- (BOOL)wantsUpdateLayer {
    return NO;
}

// Tab reaches every enabled button even when system-wide keyboard navigation is off.
- (BOOL)acceptsFirstResponder {
    return self.enabled;
}

- (BOOL)canBecomeKeyView {
    return self.enabled && !self.hiddenOrHasHiddenAncestor;
}

- (BOOL)becomeFirstResponder {
    self.needsDisplay = YES;
    return [super becomeFirstResponder];
}

- (BOOL)resignFirstResponder {
    self.needsDisplay = YES;
    return [super resignFirstResponder];
}

- (void)drawRect:(NSRect)dirtyRect {
    BOOL accent = self.primary && self.enabled;
    NSColor *fill = accent ? BPToken(BP_ACCENT_HEX) : BPFillColor(self.enabled);
    if (self.enabled && self.highlighted) {
        fill = [fill blendedColorWithFraction:0.16 ofColor:BPGray(0)];
    }
    BPDrawBox(self.bounds, BP_RADIUS, fill, accent ? fill : BPBorder());
    if (self.window.firstResponder == self) BPDrawFocus(self.bounds);
    BPDrawContent(self.image, self.title, self.font, accent ? BPToken(BP_SURFACE_HEX) : BPTextColor(self.enabled),
                  NSInsetRect(self.bounds, 8, 0), YES);
}

@end

// The whole frame toggles the box, not just the box and its title.
@interface BPCheckbox : BPButton
@end

@implementation BPCheckbox

- (instancetype)initWithTitle:(NSString *)title symbol:(NSString *)symbol {
    self = [super initWithTitle:title symbol:symbol];
    if (self) {
        [self setButtonType:NSButtonTypeSwitch];
    }
    return self;
}

- (void)drawRect:(NSRect)dirtyRect {
    BOOL on = self.state == NSControlStateValueOn;
    NSColor *fill = on ? BPToken(self.enabled ? BP_ACCENT_HEX : BP_DISABLED_HEX) : BPFillColor(self.enabled);
    if (self.enabled && self.highlighted) {
        fill = [fill blendedColorWithFraction:0.16 ofColor:BPGray(0)];
    }
    if (self.window.firstResponder == self) BPDrawFocus(self.bounds);
    NSRect box = NSMakeRect(8, floor(NSMidY(self.bounds)) - 10, 20, 20);
    BPDrawBox(box, 4, fill, on ? fill : BPBorder());
    if (on) BPDrawContent(BPSymbol(@"checkmark"), @"", self.font, BPToken(BP_SURFACE_HEX), box, YES);
    NSRect rest = NSMakeRect(36, 0, NSWidth(self.bounds) - 44, NSHeight(self.bounds));
    BPDrawContent(nil, self.title, self.font, BPTextColor(self.enabled), rest, NO);
}

@end

@interface BPPopUp : NSPopUpButton
@end

@implementation BPPopUp

- (instancetype)initWithFrame:(NSRect)frame pullsDown:(BOOL)pullsDown {
    self = [super initWithFrame:frame pullsDown:pullsDown];
    if (self) {
        self.bordered = NO;
        self.focusRingType = NSFocusRingTypeNone;
        self.font = [NSFont systemFontOfSize:13];
    }
    return self;
}

- (NSEdgeInsets)alignmentRectInsets {
    return NSEdgeInsetsZero;
}

- (BOOL)wantsUpdateLayer {
    return NO;
}

- (BOOL)acceptsFirstResponder {
    return self.enabled;
}

- (BOOL)canBecomeKeyView {
    return self.enabled && !self.hiddenOrHasHiddenAncestor;
}

- (BOOL)becomeFirstResponder {
    self.needsDisplay = YES;
    return [super becomeFirstResponder];
}

- (BOOL)resignFirstResponder {
    self.needsDisplay = YES;
    return [super resignFirstResponder];
}

- (void)drawRect:(NSRect)dirtyRect {
    NSRect bounds = self.bounds;
    NSColor *text = BPTextColor(self.enabled);
    BPDrawBox(bounds, BP_RADIUS, BPFillColor(self.enabled), BPBorder());
    if (self.window.firstResponder == self) BPDrawFocus(bounds);
    BPDrawContent(nil, self.titleOfSelectedItem ?: @"", self.font, text,
                  NSMakeRect(12, 0, NSWidth(bounds) - 44, NSHeight(bounds)), NO);
    BPDrawContent(BPSymbol(@"chevron.up.chevron.down"), @"", self.font, text,
                  NSMakeRect(NSWidth(bounds) - 28, 0, 16, NSHeight(bounds)), YES);
}

@end

#pragma mark - Text entry

// The gray selection of an inactive window is too faint alone, so an underline also marks its extent.
// The system's selection colors stay as they are.
static void BPUnderlineSelection(NSText *editor, BOOL underline) {
    if (![editor isKindOfClass:NSTextView.class]) return;
    NSTextView *view = (NSTextView *)editor;
    NSMutableDictionary<NSAttributedStringKey, id> *attributes = [view.selectedTextAttributes mutableCopy];
    if (!attributes) return;
    attributes[NSUnderlineStyleAttributeName] = underline ? @(NSUnderlineStyleThick) : nil;
    view.selectedTextAttributes = attributes;
}

// Centers one line of text in a field as tall as the buttons beside it.
@interface BPFieldCell : NSTextFieldCell
@end

@implementation BPFieldCell

- (NSText *)setUpFieldEditorAttributes:(NSText *)editor {
    NSText *ready = [super setUpFieldEditorAttributes:editor];
    BPUnderlineSelection(ready, YES);
    return ready;
}

// The window shares one editor among its fields, so hand it back without the underline.
- (void)endEditing:(NSText *)editor {
    [super endEditing:editor];
    BPUnderlineSelection(editor, NO);
}

- (NSRect)drawingRectForBounds:(NSRect)bounds {
    NSRect rect = [super drawingRectForBounds:bounds];
    CGFloat line = ceil(self.font.ascender - self.font.descender + self.font.leading) + 2;
    CGFloat extra = NSHeight(rect) - line;
    return extra > 0 ? NSInsetRect(rect, 0, floor(extra / 2)) : rect;
}

- (void)drawWithFrame:(NSRect)frame inView:(NSView *)view {
    BPDrawBox(frame, BP_RADIUS, BPFillColor(self.enabled), BPBorder());
    if ([view isKindOfClass:NSTextField.class] && ((NSTextField *)view).currentEditor) BPDrawFocus(frame);
    [self drawInteriorWithFrame:frame inView:view];
}

- (void)drawInteriorWithFrame:(NSRect)frame inView:(NSView *)view {
    if (self.enabled) {
        [super drawInteriorWithFrame:frame inView:view];
        return;
    }
    NSString *text = self.stringValue.length ? self.stringValue : self.placeholderAttributedString.string;
    BPDrawContent(nil, text ?: @"", self.font, BPTextColor(NO),
                  NSInsetRect([self drawingRectForBounds:frame], 2, 0), NO);
}

@end

@interface BPField : NSTextField
- (instancetype)initWithPlaceholder:(NSString *)placeholder;
@end

@implementation BPField

+ (Class)cellClass {
    return BPFieldCell.class;
}

- (instancetype)initWithPlaceholder:(NSString *)placeholder {
    self = [super initWithFrame:NSZeroRect];
    if (self) {
        self.font = [NSFont monospacedDigitSystemFontOfSize:13 weight:NSFontWeightRegular];
        self.bezelStyle = NSTextFieldRoundedBezel; // Supplies the text insets. The cell draws the border.
        self.drawsBackground = NO;
        self.focusRingType = NSFocusRingTypeNone;
        self.textColor = BPTextColor(YES);
        self.placeholderAttributedString = [[NSAttributedString alloc] initWithString:placeholder attributes:@{
            NSFontAttributeName : self.font,
            NSForegroundColorAttributeName : BPToken(BP_MUTED_HEX),
        }];
        self.cell.usesSingleLineMode = YES;
        self.cell.scrollable = YES;
    }
    return self;
}

- (BOOL)becomeFirstResponder {
    self.needsDisplay = YES;
    return [super becomeFirstResponder];
}

- (void)textDidEndEditing:(NSNotification *)notification {
    [super textDidEndEditing:notification];
    self.needsDisplay = YES;
}

@end
