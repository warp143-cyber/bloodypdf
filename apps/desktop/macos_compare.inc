// Scroll position held by value from a preview reload until the next selection update.
typedef struct {
    BOOL held;
    uint64_t page;
    NSInteger rotation;
    NSRect box;
    CGFloat scale;
    NSPoint origin;
} BPScroll;

// Before and after panes. Included by macos_view.m, after its layout helpers.
#pragma mark - Comparison

static const CGFloat BPCaptionHeight = 28;

static PDFView *BPPane(Class type, NSString *label) {
    PDFView *pane = [[type alloc] initWithFrame:NSZeroRect];
    pane.displayMode = kPDFDisplaySinglePage;
    pane.backgroundColor = BPGray(0.90);
    pane.accessibilityLabel = label;
    pane.translatesAutoresizingMaskIntoConstraints = NO;
    [pane unregisterDraggedTypes];
    return pane;
}

static NSClipView *BPClip(PDFView *pane) {
    return pane.documentView.enclosingScrollView.contentView;
}

// Form entries typed into a preview would never reach the saved copy.
static void BPLockForms(PDFPage *page) {
    for (PDFAnnotation *annotation in page.annotations) {
        if ([annotation.type isEqualToString:@"Widget"]) {
            [annotation setReadOnly:YES];
        }
    }
}

// Shows a document but hands scrolling and zooming to the leading pane.
@interface BPFollowerView : PDFView
@property(nonatomic, weak) PDFView *leader;
@end

@implementation BPFollowerView

- (NSView *)hitTest:(NSPoint)point {
    return [super hitTest:point] ? self : nil;
}

- (BOOL)acceptsFirstResponder {
    return NO;
}

- (BOOL)canBecomeKeyView {
    return NO;
}

- (NSMenu *)menuForEvent:(NSEvent *)event {
    return nil;
}

- (void)scrollWheel:(NSEvent *)event {
    [self.leader.documentView scrollWheel:event];
}

- (void)magnifyWithEvent:(NSEvent *)event {
    self.leader.scaleFactor *= MAX(0.1, 1 + event.magnification);
}

- (void)smartMagnifyWithEvent:(NSEvent *)event {
}

- (void)mouseDown:(NSEvent *)event {
}

- (void)mouseDragged:(NSEvent *)event {
}

- (void)mouseUp:(NSEvent *)event {
}

@end

// One pane by default. During a comparison the second pane copies the first pane's zoom and position.
@interface BPCompareView : BPPanel
@property(nonatomic, strong) PDFView *before;
@property(nonatomic, strong) BPFollowerView *after;
@property(nonatomic, strong) NSTextField *beforeLabel, *afterLabel, *failure;
@property(nonatomic, copy) NSArray<NSLayoutConstraint *> *single, *paired;
@property(nonatomic, strong) PDFPage *shownPage;
@property(nonatomic) BOOL following;
- (void)compareWith:(PDFDocument *)document; // Nil reports a failed display.
- (void)showPage:(NSUInteger)index;
- (void)clear;
@end

@implementation BPCompareView

- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        self.fill = BPGray(0.90);
        self.before = BPPane(PDFView.class, @"Page preview");
        self.before.autoScales = YES;
        self.after = (BPFollowerView *)BPPane(BPFollowerView.class, @"After page preview");
        self.after.autoScales = NO;
        self.after.leader = self.before;
        [self addSubview:self.before];
        [self addSubview:self.after];
        self.beforeLabel = [self caption:@"Before" over:self.before];
        self.afterLabel = [self caption:@"After" over:self.after];
        self.failure = [self caption:@"Preview unavailable" over:self.after];
        [self.failure.centerYAnchor constraintEqualToAnchor:self.after.centerYAnchor].active = YES;
        for (NSTextField *label in @[ self.beforeLabel, self.afterLabel ]) {
            [label.centerYAnchor constraintEqualToAnchor:self.topAnchor constant:BPCaptionHeight / 2].active = YES;
        }
        [self constrainPanes];
        [self clear];
        [self observePanes];
    }
    return self;
}

- (NSTextField *)caption:(NSString *)text over:(NSView *)pane {
    NSTextField *label = BPLabel(12, NSFontWeightMedium, 0.25);
    label.stringValue = text;
    label.translatesAutoresizingMaskIntoConstraints = NO;
    [self addSubview:label];
    [label.centerXAnchor constraintEqualToAnchor:pane.centerXAnchor].active = YES;
    return label;
}

// The hidden second pane lies under the first one until the paired constraints separate them.
- (void)constrainPanes {
    PDFView *before = self.before, *after = self.after;
    [NSLayoutConstraint activateConstraints:@[
        [before.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
        [before.bottomAnchor constraintEqualToAnchor:self.bottomAnchor],
        [after.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
        [after.widthAnchor constraintEqualToAnchor:before.widthAnchor],
        [after.topAnchor constraintEqualToAnchor:before.topAnchor],
        [after.bottomAnchor constraintEqualToAnchor:before.bottomAnchor],
    ]];
    self.single = @[
        [before.topAnchor constraintEqualToAnchor:self.topAnchor],
        [before.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    ];
    self.paired = @[
        [before.topAnchor constraintEqualToAnchor:self.topAnchor constant:BPCaptionHeight],
        [before.trailingAnchor constraintEqualToAnchor:after.leadingAnchor constant:-BPGap],
    ];
}

// PDFKit may replace its inner views, so the handler checks the sender instead of registering one view.
- (void)observePanes {
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    SEL changed = @selector(paneChanged:);
    [center addObserver:self selector:changed name:PDFViewScaleChangedNotification object:self.before];
    [center addObserver:self selector:changed name:NSViewBoundsDidChangeNotification object:nil];
    [center addObserver:self selector:changed name:NSViewFrameDidChangeNotification object:nil];
}

- (void)paneChanged:(NSNotification *)note {
    if (self.following || !self.after.document) {
        return;
    }
    id sender = note.object;
    BOOL leading = sender == self.before || sender == self.before.documentView || sender == BPClip(self.before);
    if (leading || sender == self.after.documentView || sender == BPClip(self.after)) {
        [self follow];
    }
}

// Copies in one direction only. The flag ignores notifications caused by the copy itself.
- (void)follow {
    if (self.following || !self.before.document || !self.after.document) {
        return;
    }
    self.following = YES;
    CGFloat scale = self.before.scaleFactor;
    if (fabs(self.after.scaleFactor - scale) > 0.0001) {
        self.after.scaleFactor = scale;
    }
    NSClipView *from = BPClip(self.before), *to = BPClip(self.after);
    if (from && to) {
        NSRect wanted = to.bounds;
        wanted.origin = from.bounds.origin;
        NSPoint origin = [to constrainBoundsRect:wanted].origin;
        if (fabs(origin.x - NSMinX(to.bounds)) > 0.1 || fabs(origin.y - NSMinY(to.bounds)) > 0.1) {
            [to scrollToPoint:origin];
            [to.enclosingScrollView reflectScrolledClipView:to];
        }
    }
    self.following = NO;
}

- (void)setPaired:(BOOL)paired failed:(BOOL)failed {
    [NSLayoutConstraint deactivateConstraints:paired ? self.single : self.paired];
    [NSLayoutConstraint activateConstraints:paired ? self.paired : self.single];
    self.beforeLabel.hidden = self.afterLabel.hidden = !paired;
    self.after.hidden = !paired || failed;
    self.failure.hidden = !failed;
}

- (void)compareWith:(PDFDocument *)document {
    [self clear];
    [self setPaired:YES failed:document == nil];
    // PDFKit needs the final pane size before it draws the first page.
    [self layoutSubtreeIfNeeded];
    self.after.document = document;
    [self showPage:0];
}

// A new document has no shown page yet, so its first page is always requested explicitly.
- (void)showPage:(NSUInteger)index {
    PDFDocument *document = self.after.document;
    PDFPage *page = index < document.pageCount ? [document pageAtIndex:index] : nil;
    if (!page) {
        return;
    }
    if (page != self.shownPage) {
        BPLockForms(page);
        [self.after goToPage:page];
        self.shownPage = page;
    }
    [self follow];
}

- (void)clear {
    self.shownPage = nil;
    self.after.document = nil;
    [self setPaired:NO failed:NO];
}

@end
