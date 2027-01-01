#pragma mark - Photo settings form

// Controls are keyed by the option they produce. Width and height combine into --paper.
static NSString *const BPPhotoWidth = @"width", *const BPPhotoHeight = @"height";
static NSString *const BPPhotoCustom = @"custom";

typedef struct {
    __unsafe_unretained NSString *key;
    NSInteger low, high; // Hundredths of the unit shown.
    BOOL whole;
    __unsafe_unretained NSString *problem;
} BPPhotoRange;

static const BPPhotoRange BPPhotoRanges[] = {
    {@"width", 1, 508000, NO, @"Enter a width from 0.01 to 5080 mm, with up to 2 decimals."},
    {@"height", 1, 508000, NO, @"Enter a height from 0.01 to 5080 mm, with up to 2 decimals."},
    {@"--margin-mm", 0, 254000, NO, @"Enter a margin from 0 to 2540 mm, with up to 2 decimals."},
    {@"--dpi", 100, 960000, YES, @"Enter a whole resolution from 1 to 9600 DPI."},
    {@"--source-dpi", 100, 960000, YES, @"Enter a whole source DPI from 1 to 9600."},
};

// Every option the form can send, in the order it sends them.
static NSArray<NSString *> *BPPhotoOptions(void) {
    return @[ @"--paper", @"--orientation", @"--margin-mm", @"--align", @"--fit", @"--per-sheet",
              @"--dpi", @"--source-dpi", @"--preset", @"--grayscale", @"--rotate", @"--crop" ];
}

static const BPPhotoRange *BPPhotoRangeFor(NSString *key) {
    for (size_t i = 0; i < sizeof BPPhotoRanges / sizeof BPPhotoRanges[0]; i++) {
        if ([BPPhotoRanges[i].key isEqualToString:key]) return &BPPhotoRanges[i];
    }
    return NULL;
}

// Returns the shortest spelling of an accepted number, or nil. A decimal comma is accepted.
static NSString *BPPhotoNumber(NSString *text, const BPPhotoRange *range) {
    NSString *plain = [text stringByReplacingOccurrencesOfString:@"," withString:@"."];
    NSString *pattern = range->whole ? @"\\A[0-9]{1,4}\\z" : @"\\A[0-9]{1,4}(\\.[0-9]{1,2})?\\z";
    if ([plain rangeOfString:pattern options:NSRegularExpressionSearch].location == NSNotFound) {
        return nil;
    }
    NSArray<NSString *> *parts = [plain componentsSeparatedByString:@"."];
    NSInteger hundredths = parts[0].integerValue * 100;
    if (parts.count > 1) {
        hundredths += [parts[1] stringByPaddingToLength:2 withString:@"0" startingAtIndex:0].integerValue;
    }
    if (hundredths < range->low || hundredths > range->high) {
        return nil;
    }
    long units = hundredths / 100, rest = hundredths % 100;
    if (rest == 0) return [NSString stringWithFormat:@"%ld", units];
    if (rest % 10 == 0) return [NSString stringWithFormat:@"%ld.%ld", units, rest / 10];
    return [NSString stringWithFormat:@"%ld.%02ld", units, rest];
}

// Returns x,y,width,height without spaces or leading zeros, or nil. Each number must fit 32 bits.
static NSString *BPPhotoCrop(NSString *text) {
    NSString *pattern = @"\\A[0-9]{1,10}( *, *[0-9]{1,10}){3}\\z";
    if ([text rangeOfString:pattern options:NSRegularExpressionSearch].location == NSNotFound) {
        return nil;
    }
    NSMutableArray<NSString *> *numbers = [NSMutableArray array];
    for (NSString *part in [text componentsSeparatedByString:@","]) {
        long long number = part.longLongValue;
        BOOL side = numbers.count >= 2;
        if (number > UINT32_MAX || (side && number == 0)) return nil;
        [numbers addObject:[NSString stringWithFormat:@"%lld", number]];
    }
    return [numbers componentsJoinedByString:@","];
}

@interface BPPhotoForm : NSObject <NSTextFieldDelegate>
@property(nonatomic, strong) NSPanel *panel;
@property(nonatomic, strong) NSMutableDictionary<NSString *, NSControl *> *controls;
@property(nonatomic, strong) NSTextField *warning, *problem;
@property(nonatomic, copy) NSString *problemKey; // The field that problem describes, or nil.
@property(nonatomic, copy) NSString *result; // Tab-separated options, set by a valid Apply.
- (NSDictionary<NSString *, NSString *> *)values;
- (void)showValues:(NSDictionary<NSString *, NSString *> *)values; // Missing keys show defaults.
@end

@implementation BPPhotoForm

- (instancetype)init {
    self = [super init];
    if (self) {
        _controls = [NSMutableDictionary dictionary];
        [self createPanel];
        [self showValues:@{}];
    }
    return self;
}

#pragma mark Construction

- (NSArray<NSView *> *)add:(NSControl *)control key:(NSString *)key label:(NSString *)title {
    NSTextField *label = BPLabel(13, NSFontWeightRegular, 0.25);
    label.stringValue = title;
    label.alignment = NSTextAlignmentRight;
    control.accessibilityLabel = title;
    control.accessibilityIdentifier = [@"photo_settings."
        stringByAppendingString:[key stringByReplacingOccurrencesOfString:@"--" withString:@""]];
    [control.widthAnchor constraintEqualToConstant:180].active = YES;
    [control.heightAnchor constraintEqualToConstant:BPTargetSize].active = YES;
    self.controls[key] = control;
    return @[ label, control ];
}

// Choices alternate title and option value. An empty value leaves the option out.
- (NSArray<NSView *> *)popUp:(NSString *)key label:(NSString *)title choices:(NSArray<NSString *> *)choices {
    BPPopUp *popUp = [[BPPopUp alloc] initWithFrame:NSZeroRect pullsDown:NO];
    for (NSUInteger i = 0; i + 1 < choices.count; i += 2) {
        [popUp addItemWithTitle:choices[i]];
        popUp.lastItem.representedObject = choices[i + 1];
    }
    popUp.target = self;
    popUp.action = @selector(changed:);
    return [self add:popUp key:key label:title];
}

- (NSArray<NSView *> *)field:(NSString *)key label:(NSString *)title placeholder:(NSString *)placeholder {
    BPField *field = [[BPField alloc] initWithPlaceholder:placeholder];
    field.delegate = self;
    return [self add:field key:key label:title];
}

- (NSGridView *)createGrid {
    NSArray *paper = [self popUp:@"--paper" label:@"Paper"
        choices:@[ @"Original", @"", @"A4", @"A4", @"A3", @"A3", @"Letter", @"Letter", @"Custom", BPPhotoCustom ]];
    NSArray *orientation = [self popUp:@"--orientation" label:@"Orientation"
        choices:@[ @"Auto", @"", @"Portrait", @"portrait", @"Landscape", @"landscape",
                   @"Same as paper", @"declared" ]];
    NSArray *width = [self field:BPPhotoWidth label:@"Width (mm)" placeholder:@"e.g. 200"];
    NSArray *height = [self field:BPPhotoHeight label:@"Height (mm)" placeholder:@"e.g. 100"];
    NSArray *fit = [self popUp:@"--fit" label:@"Photo fit"
        choices:@[ @"Default", @"", @"Fit inside", @"fit", @"Fill and crop", @"fill",
                   @"Original size", @"original", @"Stretch", @"stretch" ]];
    NSArray *align = [self popUp:@"--align" label:@"Alignment"
        choices:@[ @"Default", @"", @"Center", @"center", @"Top left", @"top-left", @"Top", @"top",
                   @"Top right", @"top-right", @"Left", @"left", @"Right", @"right",
                   @"Bottom left", @"bottom-left", @"Bottom", @"bottom", @"Bottom right", @"bottom-right" ]];
    NSArray *margin = [self field:@"--margin-mm" label:@"Margin (mm)" placeholder:@"Default"];
    NSArray *sheet = [self popUp:@"--per-sheet" label:@"Photos per sheet" choices:@[ @"1", @"", @"2", @"2" ]];
    NSArray *dpi = [self field:@"--dpi" label:@"Resolution (DPI)" placeholder:@"No limit"];
    NSArray *rotate = [self popUp:@"--rotate" label:@"Rotation"
        choices:@[ @"None", @"", @"90° clockwise", @"90", @"180°", @"180", @"270° clockwise", @"270" ]];
    NSArray *preset = [self popUp:@"--preset" label:@"Quality"
        choices:@[ @"Auto", @"", @"Lossless", @"lossless", @"Lossy", @"lossy" ]];
    NSArray *gray = [self add:[[BPCheckbox alloc] initWithTitle:@"Grayscale" symbol:nil]
                          key:@"--grayscale" label:@"Color"];
    self.controls[@"--grayscale"].accessibilityLabel = @"Grayscale";
    NSArray *source = [self field:@"--source-dpi" label:@"Source DPI" placeholder:@"72"];
    NSArray *crop = [self field:@"--crop" label:@"Crop (pixels)" placeholder:@"x,y,width,height"];
    NSString *help = @"x,y,width,height in pixels from the top left, after rotation. Leave empty for no crop.";
    self.controls[@"--crop"].toolTip = help;
    self.controls[@"--crop"].accessibilityHelp = help;

    NSMutableArray<NSArray<NSView *> *> *rows = [NSMutableArray array];
    for (NSArray<NSArray *> *pair in @[ @[ paper, orientation ], @[ width, height ], @[ fit, align ],
                                        @[ margin, sheet ], @[ dpi, source ], @[ rotate, crop ],
                                        @[ preset, gray ] ]) {
        [rows addObject:[pair[0] arrayByAddingObjectsFromArray:pair[1]]];
    }
    NSGridView *grid = [NSGridView gridViewWithViews:rows];
    grid.rowSpacing = BPGap;
    grid.columnSpacing = BPGap;
    grid.rowAlignment = NSGridRowAlignmentNone;
    grid.yPlacement = NSGridCellPlacementCenter;
    grid.xPlacement = NSGridCellPlacementFill;
    [grid columnAtIndex:2].leadingPadding = BPMargin;
    return grid;
}

- (NSButton *)button:(NSString *)title action:(SEL)action key:(NSString *)key {
    BPButton *button = [[BPButton alloc] initWithTitle:title symbol:nil];
    button.target = self;
    button.action = action;
    button.keyEquivalent = key;
    button.primary = [key isEqualToString:@"\r"];
    button.accessibilityIdentifier = [@"photo_settings." stringByAppendingString:title.lowercaseString];
    [button.widthAnchor constraintGreaterThanOrEqualToConstant:88].active = YES;
    return button;
}

- (void)createPanel {
    NSTextField *title = BPLabel(15, NSFontWeightSemibold, 0.13);
    title.stringValue = @"Photo settings";
    NSTextField *scope = BPLabel(12, NSFontWeightRegular, 0.25);
    scope.stringValue = @"These settings apply to every added photo. PDF pages are not changed. "
                        @"Crop applies after rotation.";
    NSGridView *grid = [self createGrid];
    self.warning = BPLabel(12, NSFontWeightSemibold, 0.13);
    self.problem = BPLabel(12, NSFontWeightMedium, 0.13);
    self.problem.textColor = [NSColor colorWithSRGBRed:0.70 green:0.05 blue:0.05 alpha:1];
    NSStackView *buttons = BPRow(@[
        [self button:@"Reset" action:@selector(reset:) key:@""], BPSpacer(),
        [self button:@"Cancel" action:@selector(cancel:) key:@"\033"],
        [self button:@"Apply" action:@selector(apply:) key:@"\r"],
    ]);
    NSStackView *stack = [NSStackView stackViewWithViews:@[
        title, scope, grid, self.warning, self.problem, buttons
    ]];
    stack.orientation = NSUserInterfaceLayoutOrientationVertical;
    stack.alignment = NSLayoutAttributeLeading;
    stack.spacing = BPGap;
    [buttons.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;

    BPPanel *content = [[BPPanel alloc] initWithFrame:NSZeroRect];
    content.fill = BPGray(0.97);
    BPStretch(stack, content, BPMargin);
    [stack.topAnchor constraintEqualToAnchor:content.topAnchor constant:BPMargin].active = YES;
    [stack.bottomAnchor constraintEqualToAnchor:content.bottomAnchor constant:-BPMargin].active = YES;
    NSSize size = content.fittingSize;
    content.frame = NSMakeRect(0, 0, size.width, size.height);
    self.panel = [[NSPanel alloc] initWithContentRect:content.frame styleMask:NSWindowStyleMaskTitled
                                              backing:NSBackingStoreBuffered defer:YES];
    self.panel.title = @"Photo settings";
    self.panel.animationBehavior = NSWindowAnimationBehaviorNone;
    self.panel.releasedWhenClosed = NO;
    self.panel.preventsApplicationTerminationWhenModal = NO;
    self.panel.appearance = [NSAppearance appearanceNamed:NSAppearanceNameAqua];
    self.panel.autorecalculatesKeyViewLoop = YES;
    self.panel.contentView = content;
    self.panel.initialFirstResponder = self.controls[@"--paper"];
}

#pragma mark Values

- (NSString *)valueFor:(NSString *)key {
    NSControl *control = self.controls[key];
    if ([control isKindOfClass:NSPopUpButton.class]) {
        return ((NSPopUpButton *)control).selectedItem.representedObject ?: @"";
    }
    if ([control isKindOfClass:NSButton.class]) {
        return ((NSButton *)control).state == NSControlStateValueOn ? @"on" : @"";
    }
    return [control.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
}

- (NSDictionary<NSString *, NSString *> *)values {
    NSMutableDictionary<NSString *, NSString *> *values = [NSMutableDictionary dictionary];
    for (NSString *key in self.controls) values[key] = [self valueFor:key];
    return values;
}

- (void)showValues:(NSDictionary<NSString *, NSString *> *)values {
    for (NSString *key in self.controls) {
        NSControl *control = self.controls[key];
        NSString *value = values[key] ?: @"";
        if ([control isKindOfClass:NSPopUpButton.class]) {
            NSPopUpButton *popUp = (NSPopUpButton *)control;
            [popUp selectItemAtIndex:MAX(0, [popUp indexOfItemWithRepresentedObject:value])];
        } else if ([control isKindOfClass:NSButton.class]) {
            ((NSButton *)control).state = value.length ? NSControlStateValueOn : NSControlStateValueOff;
        } else {
            control.stringValue = value;
        }
    }
    [self changed:nil];
}

// Returns the accepted spelling of a text field, or nil. Only crop has no range.
- (NSString *)parsedEntryFor:(NSString *)key {
    const BPPhotoRange *range = BPPhotoRangeFor(key);
    NSString *text = [self valueFor:key];
    return range ? BPPhotoNumber(text, range) : BPPhotoCrop(text);
}

// Returns nil and points at the field when its entry cannot be used.
- (NSString *)entryFor:(NSString *)key {
    const BPPhotoRange *range = BPPhotoRangeFor(key);
    NSString *entry = [self parsedEntryFor:key];
    if (!entry) {
        self.problemKey = key;
        [self show:range ? range->problem
                         : @"Enter crop as x,y,width,height in whole pixels. Width and height must be above 0."
                in:self.problem];
        [self.panel makeFirstResponder:self.controls[key]];
    }
    return entry;
}

// Returns an empty value for an option to leave out, or nil when an entry is invalid.
- (NSString *)optionFor:(NSString *)key {
    NSString *value = [self valueFor:key];
    if (!self.controls[key].enabled || !value.length) {
        return @"";
    }
    if ([key isEqualToString:@"--paper"] && [value isEqualToString:BPPhotoCustom]) {
        NSString *width = [self entryFor:BPPhotoWidth];
        NSString *height = width ? [self entryFor:BPPhotoHeight] : nil;
        return height ? [NSString stringWithFormat:@"%@x%@mm", width, height] : nil;
    }
    return [self.controls[key] isKindOfClass:NSTextField.class] ? [self entryFor:key] : value;
}

- (NSString *)arguments {
    NSMutableArray<NSString *> *tokens = [NSMutableArray array];
    for (NSString *key in BPPhotoOptions()) {
        NSString *value = [self optionFor:key];
        if (!value) return nil;
        if (!value.length) continue;
        [tokens addObject:key];
        if (![key isEqualToString:@"--grayscale"]) [tokens addObject:value];
    }
    return [tokens componentsJoinedByString:@"\t"];
}

#pragma mark Actions

- (void)show:(NSString *)text in:(NSTextField *)label {
    BOOL same = [label.stringValue isEqualToString:text];
    label.stringValue = text;
    if (!text.length || (same && label == self.warning)) {
        return;
    }
    NSAccessibilityPostNotificationWithUserInfo(self.panel, NSAccessibilityAnnouncementRequestedNotification, @{
        NSAccessibilityAnnouncementKey : text,
        NSAccessibilityPriorityKey : @(NSAccessibilityPriorityHigh),
    });
}

- (void)clearProblem {
    self.problemKey = nil;
    [self show:@"" in:self.problem];
}

// Apply would still refuse the field that the shown problem describes.
- (BOOL)problemRemains {
    NSString *key = self.problemKey;
    if (!key || !self.controls[key].enabled) return NO;
    // A custom size needs both sides. Any other field can be left empty.
    BOOL required = [key isEqualToString:BPPhotoWidth] || [key isEqualToString:BPPhotoHeight];
    if (!required && ![self valueFor:key].length) return NO;
    return [self parsedEntryFor:key] == nil;
}

- (void)controlTextDidChange:(NSNotification *)notification {
    if (self.problemKey && notification.object == self.controls[self.problemKey] && ![self problemRemains]) {
        [self clearProblem];
    }
}

// Without paper, placement options do not apply. Sending one would select A4.
- (void)changed:(id)sender {
    // End text entry before its field can be disabled.
    if (sender) [self.panel makeFirstResponder:sender];
    NSString *paper = [self valueFor:@"--paper"];
    for (NSString *key in @[ @"--orientation", @"--margin-mm", @"--align", @"--fit", @"--per-sheet" ]) {
        self.controls[key].enabled = paper.length > 0;
    }
    for (NSString *key in @[ BPPhotoWidth, BPPhotoHeight ]) {
        self.controls[key].enabled = [paper isEqualToString:BPPhotoCustom];
    }
    BOOL lossy = [[self valueFor:@"--preset"] isEqualToString:@"lossy"];
    [self show:lossy ? @"Detail may be lost" : @"" in:self.warning];
    // New values start clean. A choice keeps a problem that still applies.
    if (!sender || ![self problemRemains]) [self clearProblem];
}

- (void)reset:(id)sender {
    [self.panel makeFirstResponder:sender];
    [self showValues:@{}];
}

- (void)cancel:(id)sender {
    [self.panel.sheetParent endSheet:self.panel returnCode:NSModalResponseCancel];
}

- (void)apply:(id)sender {
    self.result = [self arguments];
    if (self.result) {
        [self.panel.sheetParent endSheet:self.panel returnCode:NSModalResponseOK];
    }
}

@end
