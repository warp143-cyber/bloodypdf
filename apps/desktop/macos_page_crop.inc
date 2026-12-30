#pragma mark - Crop page form

// Asks how much to hide at each edge of one page. Every opening starts at 0.
@interface BPCropForm : NSObject
@property(nonatomic, strong) NSPanel *panel;
@property(nonatomic, copy) NSArray<BPField *> *fields; // Left, top, right and bottom.
@property(nonatomic, copy) NSString *result; // Empty shows the whole page again.
@end

@implementation BPCropForm

- (instancetype)init {
    self = [super init];
    if (self) {
        [self createPanel];
    }
    return self;
}

- (NSGridView *)createGrid {
    NSMutableArray<BPField *> *fields = [NSMutableArray array];
    NSMutableArray<NSArray<NSView *> *> *rows = [NSMutableArray array];
    for (NSString *title in @[ @"Left", @"Top", @"Right", @"Bottom" ]) {
        NSTextField *label = BPLabel(13, NSFontWeightRegular, 0.25);
        label.stringValue = title;
        label.alignment = NSTextAlignmentRight;
        BPField *field = [[BPField alloc] initWithPlaceholder:@"0"];
        field.stringValue = @"0";
        field.accessibilityLabel = title;
        field.accessibilityIdentifier = [@"crop_page." stringByAppendingString:title.lowercaseString];
        [field.widthAnchor constraintEqualToConstant:120].active = YES;
        [field.heightAnchor constraintEqualToConstant:BPTargetSize].active = YES;
        [fields addObject:field];
        [rows addObject:@[ label, field ]];
    }
    self.fields = fields;
    NSGridView *grid = [NSGridView gridViewWithViews:rows];
    grid.rowSpacing = BPGap;
    grid.columnSpacing = BPGap;
    grid.rowAlignment = NSGridRowAlignmentNone;
    grid.yPlacement = NSGridCellPlacementCenter;
    grid.xPlacement = NSGridCellPlacementFill;
    return grid;
}

- (BPButton *)button:(NSString *)title action:(SEL)action key:(NSString *)key {
    BPButton *button = [[BPButton alloc] initWithTitle:title symbol:nil];
    button.target = self;
    button.action = action;
    button.keyEquivalent = key;
    button.primary = [key isEqualToString:@"\r"];
    [button.widthAnchor constraintGreaterThanOrEqualToConstant:88].active = YES;
    return button;
}

- (void)createPanel {
    NSTextField *title = BPLabel(15, NSFontWeightSemibold, 0.13);
    title.stringValue = @"Crop page";
    NSTextField *help = [NSTextField wrappingLabelWithString:
        @"Hide this much from each edge, in points (72 points = 1 inch). The hidden part stays in the file."];
    help.selectable = NO;
    help.font = [NSFont systemFontOfSize:12];
    help.textColor = BPGray(0.25);
    help.preferredMaxLayoutWidth = 360;
    NSStackView *buttons = BPRow(@[
        [self button:@"Show whole page" action:@selector(showWhole:) key:@""], BPSpacer(),
        [self button:@"Cancel" action:@selector(cancel:) key:@"\033"],
        [self button:@"Crop" action:@selector(crop:) key:@"\r"],
    ]);
    NSStackView *stack = [NSStackView stackViewWithViews:@[ title, help, [self createGrid], buttons ]];
    stack.orientation = NSUserInterfaceLayoutOrientationVertical;
    stack.alignment = NSLayoutAttributeLeading;
    stack.spacing = BPGap;
    [stack setCustomSpacing:BPMargin afterView:stack.arrangedSubviews[2]];
    [stack.widthAnchor constraintEqualToConstant:360].active = YES;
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
    self.panel.title = @"Crop page";
    self.panel.animationBehavior = NSWindowAnimationBehaviorNone;
    self.panel.releasedWhenClosed = NO;
    self.panel.preventsApplicationTerminationWhenModal = NO;
    self.panel.appearance = [NSAppearance appearanceNamed:NSAppearanceNameAqua];
    self.panel.autorecalculatesKeyViewLoop = YES;
    self.panel.contentView = content;
    self.panel.initialFirstResponder = self.fields.firstObject;
}

- (void)finish:(NSString *)result {
    self.result = result;
    [self.panel.sheetParent endSheet:self.panel returnCode:NSModalResponseOK];
}

// The shared editor checks the numbers and explains a problem in the status line.
- (void)crop:(id)sender {
    NSMutableArray<NSString *> *edges = [NSMutableArray array];
    for (BPField *field in self.fields) {
        NSString *text = field.stringValue;
        BOOL blank = [text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet].length == 0;
        [edges addObject:blank ? @"0" : text];
    }
    [self finish:[edges componentsJoinedByString:@","]];
}

- (void)showWhole:(id)sender {
    [self finish:@""];
}

- (void)cancel:(id)sender {
    [self.panel.sheetParent endSheet:self.panel returnCode:NSModalResponseCancel];
}

@end
