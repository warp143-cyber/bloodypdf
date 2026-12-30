// Workspace layout, menus and drawing. Imported by macos.m, which is the only compiled unit.
#import <AppKit/AppKit.h>
#import <PDFKit/PDFKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#include "macos_theme.inc"

typedef NS_ENUM(NSInteger, BPCommand) {
    BPCommandAdd, BPCommandSave, BPCommandUndo, BPCommandRedo, BPCommandLeft,
    BPCommandRight, BPCommandRotateLeft, BPCommandRotateRight, BPCommandCrop, BPCommandDuplicate,
    BPCommandDelete, BPCommandTarget, BPCommandJPEG, BPCommandPNG, BPCommandPhoto,
};

typedef struct {
    __unsafe_unretained NSString *title, *symbol, *key;
    NSEventModifierFlags modifiers;
    __unsafe_unretained NSString *hint;
} BPCommandInfo;

// Indexed by BPCommand. Buttons and menu items share these entries.
static const BPCommandInfo BPCommands[] = {
    {@"Add files", @"plus", @"o", NSEventModifierFlagCommand, @"Add PDFs or photos (⌘O)"},
    {@"Save a copy", @"square.and.arrow.down", @"s", NSEventModifierFlagCommand,
     @"Save all pages as a new PDF (⌘S)"},
    {@"Undo", @"arrow.uturn.backward", @"z", NSEventModifierFlagCommand, @"Undo the last change (⌘Z)"},
    {@"Redo", @"arrow.uturn.forward", @"z", NSEventModifierFlagCommand | NSEventModifierFlagShift,
     @"Redo the last undone change (⇧⌘Z)"},
    {@"Move left", @"arrow.left", @"", NSEventModifierFlagCommand | NSEventModifierFlagOption,
     @"Move the page one place earlier (⌥⌘←)"},
    {@"Move right", @"arrow.right", @"", NSEventModifierFlagCommand | NSEventModifierFlagOption,
     @"Move the page one place later (⌥⌘→)"},
    {@"Rotate left", @"rotate.left", @"l", NSEventModifierFlagCommand, @"Turn the page to the left (⌘L)"},
    {@"Rotate right", @"rotate.right", @"r", NSEventModifierFlagCommand, @"Turn the page to the right (⌘R)"},
    {@"Crop", @"crop", @"c", NSEventModifierFlagCommand | NSEventModifierFlagShift,
     @"Hide the edges of the page (⇧⌘C)"},
    {@"Duplicate", @"plus.square.on.square", @"d", NSEventModifierFlagCommand, @"Duplicate the page (⌘D)"},
    {@"Delete", @"trash", @"\b", NSEventModifierFlagCommand, @"Delete the page (⌘⌫)"},
    {@"Apply", nil, @"", 0, @"Use this target size (Return)"},
    {@"Export page as JPEG…", nil, @"", 0, @"Export just the selected page as a JPEG"},
    {@"Export page as PNG…", nil, @"", 0, @"Export just the selected page as a PNG"},
    {@"Photo settings", nil, @"", 0, @"Choose photo layout and image options (⇧⌘P)"},
};

@protocol BPWorkspaceActions <NSObject>
- (void)runCommand:(id)sender; // The sender's tag is a BPCommand.
- (void)requestQuit:(id)sender;
- (BOOL)canReceiveFiles;
- (void)receiveFiles:(NSArray<NSURL *> *)urls;
@end

static NSArray<UTType *> *BPInputTypes(void) {
    return @[ UTTypePDF, UTTypeImage ];
}

static BPButton *BPCommandButton(BPCommand command, id<BPWorkspaceActions> target) {
    BPCommandInfo info = BPCommands[command];
    BPButton *button = [[BPButton alloc] initWithTitle:info.title symbol:info.symbol];
    button.toolTip = info.hint;
    button.tag = command;
    button.target = target;
    button.action = @selector(runCommand:);
    return button;
}

@interface BPPanel : NSView
@property(nonatomic, strong) NSColor *fill;
@end

@implementation BPPanel
- (void)drawRect:(NSRect)dirtyRect {
    [self.fill setFill];
    NSRectFill(dirtyRect);
}
@end

static const CGFloat BPEmptyIconSize = 48;

// Draw the decorative outline without loading an additional system symbol at startup.
@interface BPEmptyIcon : NSView
@end

@implementation BPEmptyIcon

- (NSSize)intrinsicContentSize {
    return NSMakeSize(BPEmptyIconSize, BPEmptyIconSize);
}

// Whole-point coordinates keep the edges of the 2-point stroke on pixel boundaries.
- (void)drawRect:(NSRect)dirtyRect {
    NSBezierPath *path = [NSBezierPath bezierPath];
    path.lineWidth = 2;
    path.lineCapStyle = NSLineCapStyleRound;
    path.lineJoinStyle = NSLineJoinStyleRound;

    // The back page stops short of the front page, so the canvas shows between them.
    [path moveToPoint:NSMakePoint(13, 13)];
    [path appendBezierPathWithArcFromPoint:NSMakePoint(5, 13) toPoint:NSMakePoint(5, 45) radius:4];
    [path appendBezierPathWithArcFromPoint:NSMakePoint(5, 45) toPoint:NSMakePoint(31, 45) radius:4];
    [path appendBezierPathWithArcFromPoint:NSMakePoint(31, 45) toPoint:NSMakePoint(31, 39) radius:4];
    [path lineToPoint:NSMakePoint(31, 39)];

    // Front page, with its top right corner cut.
    [path moveToPoint:NSMakePoint(30, 3)];
    [path appendBezierPathWithArcFromPoint:NSMakePoint(43, 3) toPoint:NSMakePoint(43, 25) radius:4];
    [path lineToPoint:NSMakePoint(43, 25)];
    [path lineToPoint:NSMakePoint(33, 35)];
    [path appendBezierPathWithArcFromPoint:NSMakePoint(17, 35) toPoint:NSMakePoint(17, 3) radius:4];
    [path appendBezierPathWithArcFromPoint:NSMakePoint(17, 3) toPoint:NSMakePoint(30, 3) radius:4];
    [path closePath];

    // Fold.
    [path moveToPoint:NSMakePoint(33, 35)];
    [path appendBezierPathWithArcFromPoint:NSMakePoint(33, 25) toPoint:NSMakePoint(43, 25) radius:2];
    [path lineToPoint:NSMakePoint(43, 25)];

    [BPToken(BP_MUTED_HEX) setStroke];
    [path stroke];
}

@end

#pragma mark - Layout helpers

static NSTextField *BPLabel(CGFloat size, NSFontWeight weight, CGFloat gray) {
    NSTextField *label = [NSTextField labelWithString:@""];
    label.font = [NSFont monospacedDigitSystemFontOfSize:size weight:weight];
    label.textColor = BPGray(gray);
    return label;
}

static NSStackView *BPRow(NSArray<NSView *> *views) {
    NSStackView *row = [NSStackView stackViewWithViews:views];
    row.distribution = NSStackViewDistributionFill;
    row.alignment = NSLayoutAttributeCenterY;
    row.spacing = BPGap;
    return row;
}

static NSView *BPSpacer(void) {
    NSView *spacer = [[NSView alloc] initWithFrame:NSZeroRect];
    [spacer.widthAnchor constraintGreaterThanOrEqualToConstant:BPGap].active = YES;
    return spacer;
}

static void BPStretch(NSView *child, NSView *parent, CGFloat margin) {
    child.translatesAutoresizingMaskIntoConstraints = NO;
    [parent addSubview:child];
    [child.leadingAnchor constraintEqualToAnchor:parent.leadingAnchor constant:margin].active = YES;
    [child.trailingAnchor constraintEqualToAnchor:parent.trailingAnchor constant:-margin].active = YES;
}

static void BPFillHost(NSView *child, NSView *host) {
    BPStretch(child, host, 0);
    [child.topAnchor constraintEqualToAnchor:host.topAnchor].active = YES;
    [child.bottomAnchor constraintEqualToAnchor:host.bottomAnchor].active = YES;
}

static BPPanel *BPContainer(NSView *child, CGFloat gray, CGFloat minimumWidth) {
    BPPanel *panel = [[BPPanel alloc] initWithFrame:NSMakeRect(0, 0, minimumWidth, 400)];
    panel.fill = BPGray(gray);
    BPFillHost(child, panel);
    [panel.widthAnchor constraintGreaterThanOrEqualToConstant:minimumWidth].active = YES;
    return panel;
}

#include "macos_compare.inc"

#pragma mark - Workspace

@interface BPWorkspaceView : BPPanel
@property(nonatomic, weak) id<BPWorkspaceActions> actions;
@property(nonatomic, copy) NSArray<BPButton *> *buttons; // Indexed by BPCommand.
@property(nonatomic, strong) BPField *targetField;
@property(nonatomic, strong) NSTextField *statusLabel, *pageLabel, *emptyTitle, *emptyDetail;
@property(nonatomic, strong) BPCompareView *compare; // Nil until preparePreview, like the next two.
@property(nonatomic, strong) PDFView *preview; // The leading pane of compare.
@property(nonatomic, strong) PDFThumbnailView *thumbnails;
@property(nonatomic, strong) NSView *previewHost, *thumbnailHost;
@property(nonatomic, strong) NSSplitView *split;
@property(nonatomic, strong) NSStackView *empty;
@property(nonatomic, strong) NSLayoutConstraint *limitBeside, *limitBelow; // One of them is active.
@property(nonatomic) CGFloat oneRowWidth; // Room for the page buttons and the size limit in one row.
- (instancetype)initWithActions:(id<BPWorkspaceActions>)actions;
- (void)preparePreview;
- (void)showDocument:(PDFDocument *)document failed:(BOOL)failed;
- (void)fitPage:(id)sender;
- (void)ignoreSaveClicksThrough:(NSTimeInterval)time;
@end

@implementation BPWorkspaceView

- (instancetype)initWithActions:(id<BPWorkspaceActions>)actions {
    self = [super initWithFrame:NSMakeRect(0, 0, 1120, 760)];
    if (self) {
        _actions = actions;
        self.fill = BPGray(0.97);
        NSMutableArray<BPButton *> *buttons = [NSMutableArray array];
        for (BPCommand command = BPCommandAdd; command <= BPCommandPhoto; command++) {
            [buttons addObject:BPCommandButton(command, actions)];
        }
        self.buttons = buttons;
        buttons[BPCommandAdd].primary = YES;
        buttons[BPCommandAdd].accessibilityIdentifier = @"workspace.add_files";
        buttons[BPCommandSave].accessibilityIdentifier = @"workspace.save_copy";
        // The menu keeps the longer titles from BPCommands.
        buttons[BPCommandJPEG].title = @"Export JPEG";
        buttons[BPCommandJPEG].accessibilityLabel = @"Export JPEG of selected page";
        buttons[BPCommandPNG].title = @"Export PNG";
        buttons[BPCommandPNG].accessibilityLabel = @"Export PNG of selected page";
        [self createLabels];
        [self createDocumentArea];
        [self arrange];
        [self registerForDraggedTypes:@[ NSPasteboardTypeFileURL ]];
        [self showDocument:nil failed:NO];
    }
    return self;
}

- (void)createLabels {
    self.statusLabel = [NSTextField wrappingLabelWithString:@""];
    self.statusLabel.selectable = NO;
    self.statusLabel.font = [NSFont systemFontOfSize:12];
    self.statusLabel.textColor = BPGray(0.25);
    self.statusLabel.maximumNumberOfLines = 2;
    self.statusLabel.cell.truncatesLastVisibleLine = YES;
    NSLayoutConstraintOrientation across = NSLayoutConstraintOrientationHorizontal;
    [self.statusLabel setContentHuggingPriority:1 forOrientation:across];
    [self.statusLabel setContentCompressionResistancePriority:1 forOrientation:across];
    self.pageLabel = BPLabel(13, NSFontWeightSemibold, 1);

    BPField *field = [[BPField alloc] initWithPlaceholder:@"e.g. 2 MB"];
    field.cell.sendsActionOnEndEditing = NO;
    field.tag = BPCommandTarget;
    field.target = self.actions;
    field.action = @selector(runCommand:);
    field.accessibilityLabel = @"Size limit"; // Matches the visible label in arrange.
    field.toolTip = @"Enter 2 MB or 500 KB, or leave empty for no limit";
    [field.widthAnchor constraintEqualToConstant:92].active = YES;
    [field.heightAnchor constraintEqualToConstant:BPTargetSize].active = YES;
    self.targetField = field;
}

// PDFKit's own highlight is faint, more so in an inactive window. This badge names the page
// that commands act on, with the same contrast in both states.
- (BPPanel *)selectionBadge {
    BPPanel *badge = [[BPPanel alloc] initWithFrame:NSZeroRect];
    badge.fill = BPToken(BP_ACCENT_HEX);
    badge.clipsToBounds = YES; // The panel fills its dirty rect, which can extend past its bounds.
    NSTextField *caption = BPLabel(11, NSFontWeightMedium, 1);
    caption.stringValue = @"Selection";
    for (NSTextField *label in @[ caption, self.pageLabel ]) {
        label.textColor = BPToken(BP_SURFACE_HEX);
        label.lineBreakMode = NSLineBreakByTruncatingTail;
        // The text must not affect the sidebar width.
        NSLayoutConstraintOrientation across = NSLayoutConstraintOrientationHorizontal;
        [label setContentHuggingPriority:1 forOrientation:across];
        [label setContentCompressionResistancePriority:1 forOrientation:across];
        BPStretch(label, badge, BPGap);
    }
    [NSLayoutConstraint activateConstraints:@[
        [badge.heightAnchor constraintEqualToConstant:BPTargetSize],
        [caption.topAnchor constraintEqualToAnchor:badge.topAnchor constant:BPGap],
        [self.pageLabel.bottomAnchor constraintEqualToAnchor:badge.bottomAnchor constant:-BPGap],
    ]];
    return badge;
}

- (BPPanel *)sidebar {
    NSView *column = [[NSView alloc] initWithFrame:NSZeroRect];
    BPPanel *badge = [self selectionBadge];
    BPStretch(badge, column, 0);
    self.thumbnailHost = [[NSView alloc] initWithFrame:NSZeroRect];
    BPStretch(self.thumbnailHost, column, 0);
    [NSLayoutConstraint activateConstraints:@[
        [badge.topAnchor constraintEqualToAnchor:column.topAnchor],
        [self.thumbnailHost.topAnchor constraintEqualToAnchor:badge.bottomAnchor],
        [self.thumbnailHost.bottomAnchor constraintEqualToAnchor:column.bottomAnchor],
    ]];
    BPPanel *sidebar = BPContainer(column, 0.95, 140);
    [sidebar.widthAnchor constraintLessThanOrEqualToConstant:420].active = YES;
    return sidebar;
}

// Wait for a usable document before creating PDFKit views.
- (void)preparePreview {
    if (self.preview) return;
    self.compare = [[BPCompareView alloc] initWithFrame:NSZeroRect];
    self.preview = self.compare.before;
    self.thumbnails = [[PDFThumbnailView alloc] initWithFrame:NSZeroRect];
    self.thumbnails.PDFView = self.preview;
    self.thumbnails.thumbnailSize = NSMakeSize(84, 112);
    self.thumbnails.backgroundColor = BPGray(0.95);
    self.thumbnails.allowsDragging = YES;
    self.thumbnails.allowsMultipleSelection = NO;
    self.thumbnails.accessibilityLabel = @"Page thumbnails";
    BPFillHost(self.compare, self.previewHost);
    BPFillHost(self.thumbnails, self.thumbnailHost);
    // PDFKit needs the final pane size before it draws the first page.
    [self layoutSubtreeIfNeeded];
}

- (void)createDocumentArea {
    self.previewHost = [[NSView alloc] initWithFrame:NSZeroRect];
    BPPanel *canvas = BPContainer(self.previewHost, 0.90, 360);
    BPEmptyIcon *icon = [[BPEmptyIcon alloc] initWithFrame:NSZeroRect];
    [icon.widthAnchor constraintEqualToConstant:BPEmptyIconSize].active = YES;
    [icon.heightAnchor constraintEqualToConstant:BPEmptyIconSize].active = YES;
    self.emptyTitle = BPLabel(20, NSFontWeightSemibold, 0.13);
    self.emptyDetail = BPLabel(13, NSFontWeightRegular, 0.30);
    self.empty = [NSStackView stackViewWithViews:@[ icon, self.emptyTitle, self.emptyDetail ]];
    self.empty.orientation = NSUserInterfaceLayoutOrientationVertical;
    self.empty.translatesAutoresizingMaskIntoConstraints = NO;
    [canvas addSubview:self.empty];
    [self.empty.centerXAnchor constraintEqualToAnchor:canvas.centerXAnchor].active = YES;
    [self.empty.centerYAnchor constraintEqualToAnchor:canvas.centerYAnchor].active = YES;

    self.split = [[NSSplitView alloc] initWithFrame:NSZeroRect];
    self.split.vertical = YES;
    self.split.dividerStyle = NSSplitViewDividerStyleThin;
    [self.split addArrangedSubview:[self sidebar]];
    [self.split addArrangedSubview:canvas];
    [self.split setHoldingPriority:NSLayoutPriorityDefaultLow + 10 forSubviewAtIndex:0];
}

// A narrow window has no room for the size limit beside the page buttons, so it moves below them.
// A constraint that keeps the two apart would also stop a wide window from shrinking.
- (void)placeLimit {
    BOOL beside = NSWidth(self.frame) >= self.oneRowWidth;
    (beside ? self.limitBelow : self.limitBeside).active = NO;
    (beside ? self.limitBeside : self.limitBelow).active = YES;
}

- (void)setFrameSize:(NSSize)size {
    [super setFrameSize:size];
    [self placeLimit];
}

- (void)arrange {
    NSArray<BPButton *> *b = self.buttons;
    NSTextField *targetLabel = BPLabel(13, NSFontWeightRegular, 0.25);
    targetLabel.stringValue = @"Size limit";
    NSStackView *files = BPRow(@[ b[BPCommandAdd], b[BPCommandSave], b[BPCommandPhoto], b[BPCommandJPEG],
                                  b[BPCommandPNG], BPSpacer(), b[BPCommandUndo], b[BPCommandRedo] ]);
    [files setCustomSpacing:BPMargin afterView:b[BPCommandSave]];
    NSStackView *pages = BPRow(@[ b[BPCommandLeft], b[BPCommandRight], b[BPCommandRotateLeft],
                                  b[BPCommandRotateRight], b[BPCommandCrop], b[BPCommandDuplicate],
                                  b[BPCommandDelete], BPSpacer() ]);
    NSStackView *limit = BPRow(@[ targetLabel, self.targetField, b[BPCommandTarget] ]);
    limit.translatesAutoresizingMaskIntoConstraints = NO;
    NSStackView *footer = BPRow(@[ self.statusLabel ]);
    NSBox *line = [[NSBox alloc] initWithFrame:NSZeroRect];
    line.boxType = NSBoxSeparator;
    BPStretch(files, self, BPMargin);
    BPStretch(pages, self, BPMargin);
    [self addSubview:limit];
    self.limitBeside = [limit.topAnchor constraintEqualToAnchor:pages.topAnchor];
    self.limitBelow = [limit.topAnchor constraintEqualToAnchor:pages.bottomAnchor constant:BPGap];
    self.oneRowWidth = pages.fittingSize.width + BPGap + limit.fittingSize.width + 2 * BPMargin;
    [self placeLimit];
    BPStretch(line, self, 0);
    BPStretch(self.split, self, 0);
    BPStretch(footer, self, BPMargin);
    [NSLayoutConstraint activateConstraints:@[
        [files.topAnchor constraintEqualToAnchor:self.topAnchor constant:12],
        [pages.topAnchor constraintEqualToAnchor:files.bottomAnchor constant:BPGap],
        [limit.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-BPMargin],
        [line.topAnchor constraintEqualToAnchor:limit.bottomAnchor constant:12],
        [self.split.topAnchor constraintEqualToAnchor:line.bottomAnchor],
        [self.split.bottomAnchor constraintEqualToAnchor:footer.topAnchor],
        [footer.heightAnchor constraintEqualToConstant:BPTargetSize],
        [footer.bottomAnchor constraintEqualToAnchor:self.bottomAnchor],
    ]];
}

- (void)showDocument:(PDFDocument *)document failed:(BOOL)failed {
    if (document) [self preparePreview];
    BOOL fit = self.preview.autoScales || !self.preview.document;
    CGFloat scale = self.preview.scaleFactor;
    self.preview.document = nil;
    self.preview.document = document;
    if (fit) {
        self.preview.autoScales = YES;
    } else {
        self.preview.scaleFactor = scale;
    }
    self.preview.hidden = self.thumbnails.hidden = document == nil;
    self.empty.hidden = document != nil;
    self.emptyTitle.stringValue = failed ? @"Preview unavailable" : @"Add files to start";
    self.emptyDetail.stringValue =
        failed ? @"This document could not be displayed." : @"Drop PDFs or photos here, or choose Add files.";
}

- (void)fitPage:(id)sender {
    self.preview.autoScales = YES;
}

// Clicks queued while a file was being written must not open another save panel.
- (void)ignoreSaveClicksThrough:(NSTimeInterval)time {
    self.buttons[BPCommandSave].ignoreDownThrough = time;
    self.buttons[BPCommandJPEG].ignoreDownThrough = time;
    self.buttons[BPCommandPNG].ignoreDownThrough = time;
}

- (NSArray<NSURL *> *)filesFrom:(id<NSDraggingInfo>)info {
    NSDictionary *options = @{
        NSPasteboardURLReadingFileURLsOnlyKey : @YES,
        NSPasteboardURLReadingContentsConformToTypesKey : [BPInputTypes() valueForKey:@"identifier"],
    };
    return [info.draggingPasteboard readObjectsForClasses:@[ NSURL.class ] options:options] ?: @[];
}

- (NSDragOperation)draggingEntered:(id<NSDraggingInfo>)sender {
    BOOL accepts = [self.actions canReceiveFiles] && [self filesFrom:sender].count > 0;
    return accepts ? NSDragOperationCopy : NSDragOperationNone;
}

- (BOOL)performDragOperation:(id<NSDraggingInfo>)sender {
    BOOL accepts = [self draggingEntered:sender] != NSDragOperationNone;
    if (accepts) {
        [self.actions receiveFiles:[self filesFrom:sender]];
    }
    return accepts;
}

@end
