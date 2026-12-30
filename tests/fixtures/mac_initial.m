// Checks when the real desktop controller creates its PDFKit views, without showing a window.
// Usage: mac_initial SCENARIO
// Prints "passed". Exits with 2 if a check fails.
#import <AppKit/AppKit.h>
#import <PDFKit/PDFKit.h>
#import <objc/runtime.h>

// Reuse the helpers of the thumbnail fixture, but not its entry point.
#define main BPThumbnailMain
#include "mac_thumbnail.m"
#undef main

// Implemented by BPController without a public declaration.
@interface BPController (InitialTest)
- (void)pageChanged:(NSNotification *)note;
- (void)visiblePagesChanged:(NSNotification *)note;
- (void)thumbnailsEdited:(NSNotification *)note;
- (void)finishThumbnailDrag;
- (void)compare:(uint64_t)mode pdf:(const uint8_t *)pdf length:(size_t)n;
@end

// Counts deliveries, so a missing or repeated observer is visible.
@interface BPCountingController : BPOffscreenController
@property(nonatomic) NSUInteger deliveries;
@end

@implementation BPCountingController

- (void)pageChanged:(NSNotification *)note {
    self.deliveries++;
    [super pageChanged:note];
}

- (void)visiblePagesChanged:(NSNotification *)note {
    self.deliveries++;
    [super visiblePagesChanged:note];
}

- (void)thumbnailsEdited:(NSNotification *)note {
    self.deliveries++;
    [super thumbnailsEdited:note];
}

@end

#pragma mark Helpers

static void BPStayOffscreen(id window, SEL command, id sender) {
}

static void BPPump(void) {
    [NSRunLoop.currentRunLoop runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.01]];
}

// The real launch path. Only the call that would show the window does nothing.
static BPCountingController *BPLaunch(void) {
    Method show = class_getInstanceMethod(NSWindow.class, @selector(makeKeyAndOrderFront:));
    method_setImplementation(show, (IMP)BPStayOffscreen);
    BPCountingController *controller = [[BPCountingController alloc] init];
    [controller open];
    // Without a screen, the controller cannot choose a useful size.
    [controller.window setContentSize:NSMakeSize(1120, 760)];
    [controller.view layoutSubtreeIfNeeded];
    return controller;
}

static void BPLoad(BPController *controller, NSData *data, NSUInteger pages, NSUInteger selected) {
    controller.previewData = data;
    controller.pages = pages;
    controller.selected = selected;
    [controller loadPreview];
    [controller refresh];
    [controller showSelection];
    [controller.view layoutSubtreeIfNeeded];
}

static NSData *BPDamagedPDF(void) {
    return [@"not a PDF" dataUsingEncoding:NSUTF8StringEncoding];
}

// Searches the view tree, so a view that no property names is found too.
static NSArray<NSView *> *BPPDFKitViews(NSView *root) {
    if ([root isKindOfClass:PDFView.class] || [root isKindOfClass:PDFThumbnailView.class]) return @[ root ];
    NSMutableArray<NSView *> *found = [NSMutableArray array];
    for (NSView *child in root.subviews) [found addObjectsFromArray:BPPDFKitViews(child)];
    return found;
}

static NSRect BPPlace(BPController *controller, NSView *view) {
    return [view.superview convertRect:view.frame toView:controller.view];
}

static BOOL BPNear(CGFloat a, CGFloat b) {
    return fabs(a - b) < 0.75;
}

static BOOL BPSameRect(NSRect a, NSRect b) {
    return BPNear(NSMinX(a), NSMinX(b)) && BPNear(NSMinY(a), NSMinY(b)) &&
           BPNear(NSWidth(a), NSWidth(b)) && BPNear(NSHeight(a), NSHeight(b));
}

// The opaque comparison panel must not be placed over the empty message.
static BOOL BPIsInFront(NSView *front, NSView *back) {
    NSView *shared = [front ancestorSharedWithView:back];
    if (!shared || shared == back) return shared != nil;
    NSUInteger frontIndex = 0, backIndex = 0;
    for (NSUInteger i = 0; i < shared.subviews.count; i++) {
        if ([front isDescendantOf:shared.subviews[i]]) frontIndex = i;
        if ([back isDescendantOf:shared.subviews[i]]) backIndex = i;
    }
    return frontIndex > backIndex;
}

static void BPCheckEmpty(BPWorkspaceView *view, BOOL failed) {
    NSString *title = failed ? @"Preview unavailable" : @"Add files to start";
    NSString *detail =
        failed ? @"This document could not be displayed." : @"Drop PDFs or photos here, or choose Add files.";
    BPCheck(!view.empty.isHiddenOrHasHiddenAncestor, "the empty message is hidden");
    BPCheck([view.emptyTitle.stringValue isEqualToString:title], "the empty title is wrong");
    BPCheck([view.emptyDetail.stringValue isEqualToString:detail], "the empty detail is wrong");
    for (NSView *pane in BPPDFKitViews(view)) {
        BPCheck(pane.isHiddenOrHasHiddenAncestor, "a PDFKit view is visible without a document");
    }
    BPCheck(!view.compare || BPIsInFront(view.empty, view.compare), "the comparison covers the empty message");
}

static void BPCheckNotCreated(BPWorkspaceView *view) {
    BPCheck(BPPDFKitViews(view).count == 0, "a PDFKit view exists before a usable PDF");
    BPCheck(!view.preview && !view.thumbnails && !view.compare, "a PDFKit pane exists before a usable PDF");
}

static void BPCheckShown(BPController *controller, NSUInteger pages) {
    BPWorkspaceView *view = controller.view;
    BPCheckRestored(controller, pages);
    BPCheck(view.empty.hidden, "the empty message covers the document");
    BPCheck(view.preview.window == controller.window, "the preview is not in the window");
    BPCheck(view.thumbnails.window == controller.window, "the thumbnails are not in the window");
    BPCheck(!view.preview.isHiddenOrHasHiddenAncestor, "the preview is hidden");
    BPCheck(!view.thumbnails.isHiddenOrHasHiddenAncestor, "the thumbnails are hidden");
    BPCheck(view.thumbnails.PDFView == view.preview, "the thumbnails follow another view");
    BPCheck(view.preview.delegate == controller, "links are not handled by the controller");
    BPCheck(BPPDFKitViews(view).count == 3, "expected two previews and one thumbnail strip");
}

static void BPCheckStrip(BPController *controller) {
    BPWorkspaceView *view = controller.view;
    NSRect sidebar = BPPlace(controller, view.split.arrangedSubviews[0]);
    NSRect strip = BPPlace(controller, view.thumbnails);
    NSRect badge = BPPlace(controller, view.pageLabel.superview);
    BPCheck(BPNear(NSMinX(strip), NSMinX(sidebar)) && BPNear(NSWidth(strip), NSWidth(sidebar)),
            "the thumbnails do not match the sidebar width");
    BPCheck(BPNear(NSMinY(strip), NSMinY(sidebar)), "the thumbnails do not reach the sidebar bottom");
    BPCheck(BPNear(NSMaxY(strip), NSMinY(badge)), "the thumbnails do not start below the selection badge");
    BPCheck(NSHeight(strip) > 100, "the thumbnails have no usable height");
}

// Notifications are delivered synchronously, so only these posts are counted.
static NSUInteger BPDeliveries(BPCountingController *controller, NSNotificationName name, id sender) {
    NSUInteger before = controller.deliveries;
    [NSNotificationCenter.defaultCenter postNotificationName:name object:sender];
    NSUInteger received = controller.deliveries - before;
    [controller finishThumbnailDrag];
    return received;
}

static void BPCheckObservers(BPCountingController *controller, NSUInteger expected) {
    BPWorkspaceView *view = controller.view;
    BPCheck(BPDeliveries(controller, PDFViewPageChangedNotification, view.preview) == expected,
            "wrong number of page observers");
    BPCheck(BPDeliveries(controller, PDFViewVisiblePagesChangedNotification, view.preview) == expected,
            "wrong number of visible page observers");
    BPCheck(BPDeliveries(controller, PDFThumbnailViewDocumentEditedNotification, view.thumbnails) == expected,
            "wrong number of thumbnail observers");
    BPCheck(BPDeliveries(controller, PDFViewPageChangedNotification, view.compare.after) == 0,
            "the second pane changes the selection");
    BPCheck(BPDeliveries(controller, PDFViewVisiblePagesChangedNotification, view.compare.after) == 0,
            "the second pane is observed as the preview");
}

static void BPCheckCurrent(PDFView *pane, NSUInteger index) {
    PDFPage *page = [pane.document pageAtIndex:index];
    for (int i = 0; i < 100 && pane.currentPage != page; i++) BPPump();
    BPCheck(page && pane.currentPage == page, "a pane shows the wrong page");
}

// Runs a View menu item as a click would, with the keyboard focus on Add files.
static void BPChooseView(BPController *controller, NSString *title) {
    NSMenuItem *item = [[NSApp.mainMenu itemWithTitle:@"View"].submenu itemWithTitle:title];
    BPCheck(item != nil, "a View menu item is missing");
    BOOL handled = item.target ? [NSApp sendAction:item.action to:item.target from:item]
                               : [controller.view.buttons[BPCommandAdd] tryToPerform:item.action with:item];
    BPCheck(handled, "a View menu item has no receiver");
}

#pragma mark Scenarios

static void BPTestLaunch(BPCountingController *controller) {
    BPWorkspaceView *view = controller.view;
    BPCheckNotCreated(view);
    BPCheckEmpty(view, NO);
    BPCheck(view.split.arrangedSubviews.count == 2, "the workspace split is missing");
    CGFloat sidebar = NSWidth(view.split.arrangedSubviews[0].frame);
    BPCheck(!NSScreen.mainScreen || BPNear(sidebar, 240), "the sidebar has the wrong width at launch");
    BPCheck(view.buttons.count == BPCommandPhoto + 1, "a toolbar button is missing");
    for (BPButton *button in view.buttons) {
        BPCheck(button.window == controller.window, "a toolbar button is not in the window");
    }
    BPCheck(controller.window.firstResponder == view.buttons[BPCommandAdd], "Add files does not start with the focus");
    BPCheck(view.targetField.acceptsFirstResponder, "the size limit cannot be reached");
    // Requests that arrive before any document.
    [controller showSelection];
    [controller compare:0 pdf:NULL length:0];
    [controller compare:1 pdf:NULL length:0];
    [view fitPage:nil];
    BPLoad(controller, nil, 0, 0);
    BPCheckNotCreated(view);
    BPCheckEmpty(view, NO);
}

static void BPTestFailed(BPCountingController *controller) {
    BPLoad(controller, BPDamagedPDF(), 1, 0);
    BPCheckNotCreated(controller.view);
    BPCheckEmpty(controller.view, YES);
    BPLoad(controller, nil, 0, 0);
    BPCheckNotCreated(controller.view);
    BPCheckEmpty(controller.view, NO);
    BPLoad(controller, BPBlankPDF(2), 2, 1);
    BPCheckShown(controller, 2);
    BPCheckCurrent(controller.view.preview, 1);
    BPCheckObservers(controller, 1);
}

static void BPTestLoad(BPCountingController *controller) {
    BPWorkspaceView *view = controller.view;
    [controller.window makeFirstResponder:view.buttons[BPCommandAdd]];
    NSResponder *focus = controller.window.firstResponder;
    NSRect split = view.split.frame, sidebar = view.split.arrangedSubviews[0].frame;
    NSRect canvas = view.split.arrangedSubviews[1].frame, add = view.buttons[BPCommandAdd].frame;

    BPLoad(controller, BPBlankPDF(3), 3, 0);
    BPCheckShown(controller, 3);
    BPCheckCurrent(view.preview, 0);
    BPCheckStrip(controller);
    BPCheck(BPSameRect(BPPlace(controller, view.preview), BPPlace(controller, view.split.arrangedSubviews[1])),
            "the preview does not fill the canvas");
    BPCheck(BPSameRect(split, view.split.frame) && BPSameRect(add, view.buttons[BPCommandAdd].frame),
            "loading moved the workspace");
    BPCheck(BPSameRect(sidebar, view.split.arrangedSubviews[0].frame) &&
                BPSameRect(canvas, view.split.arrangedSubviews[1].frame),
            "loading moved the divider");
    BPCheck(controller.window.firstResponder == focus, "loading moved the keyboard focus");
    BPCheckObservers(controller, 1);
    [controller close];
    BPCheckObservers(controller, 0);
}

static void BPTestReload(BPCountingController *controller) {
    BPWorkspaceView *view = controller.view;
    BPLoad(controller, BPBlankPDF(3), 3, 0);
    NSArray<NSView *> *panes = BPPDFKitViews(view);
    BPLoad(controller, BPBlankPDF(4), 4, 1);
    BPLoad(controller, BPBlankPDF(4), 4, 1);
    BPCheckShown(controller, 4);
    BPCheck([BPPDFKitViews(view) isEqualToArray:panes], "a reload replaced the PDFKit views");
    BPCheckCurrent(view.preview, 1);
    BPCheckStrip(controller);
    BPCheckObservers(controller, 1);

    // Moving through the preview selects the page once for the caller.
    [controller.queue removeAllObjects];
    [view.preview goToPage:controller.loadedPages[3]];
    BPCheckCurrent(view.preview, 3);
    [NSNotificationCenter.defaultCenter postNotificationName:PDFViewPageChangedNotification object:view.preview];
    BPCheck(controller.selected == 3 && controller.queue.count == 1, "page navigation did not select once");
    BPEvent *event = controller.queue.firstObject;
    BPCheck(event.action == BPActionSelect && event.a == 3, "page navigation sent the wrong action");
}

static void BPTestClear(BPCountingController *controller) {
    BPWorkspaceView *view = controller.view;
    BPLoad(controller, BPBlankPDF(3), 3, 2);
    NSArray<NSView *> *panes = BPPDFKitViews(view);
    view.preview.scaleFactor = 1.5;
    for (int failed = 0; failed <= 1; failed++) {
        BPLoad(controller, failed ? BPDamagedPDF() : nil, (NSUInteger)failed, 0);
        BPCheckEmpty(view, failed);
        BPCheck(!view.preview.document && controller.loadedPages.count == 0, "the old document is still loaded");
        BPLoad(controller, BPBlankPDF(2), 2, 1);
        BPCheckShown(controller, 2);
        BPCheck([BPPDFKitViews(view) isEqualToArray:panes], "reopening replaced the PDFKit views");
        BPCheck(view.preview.autoScales, "a reopened document does not fit the preview");
        BPCheckCurrent(view.preview, 1);
        BPCheckStrip(controller);
        BPCheckObservers(controller, 1);
    }
}

static void BPTestCompare(BPCountingController *controller) {
    BPWorkspaceView *view = controller.view;
    BPLoad(controller, BPBlankPDF(3), 3, 0);
    PDFView *after = view.compare.after;
    BPCheck(after.hidden && !after.document, "the second pane is shown before a comparison");
    [controller compare:1 pdf:NULL length:0];
    [view layoutSubtreeIfNeeded];
    BPCheck(!after.isHiddenOrHasHiddenAncestor && after.document.pageCount == 3, "the comparison is not shown");
    NSRect left = BPPlace(controller, view.preview), right = BPPlace(controller, after);
    // A screen without Retina rounds each pane to whole points.
    BPCheck(fabs(NSWidth(left) - NSWidth(right)) <= 1 && NSWidth(left) > 100, "the panes have different widths");
    BPCheck(BPNear(NSMinY(left), NSMinY(right)) && BPNear(NSMaxY(left), NSMaxY(right)), "the panes are not level");
    BPCheck(NSMaxX(left) <= NSMinX(right), "the panes overlap");
    BPCheckStrip(controller);

    view.preview.scaleFactor = 1.25;
    controller.selected = 2;
    [controller showSelection];
    BPCheckCurrent(view.preview, 2);
    BPCheckCurrent(after, 2);
    BPCheck(fabs(after.scaleFactor - view.preview.scaleFactor) < 0.001, "the panes have different zoom");

    NSData *other = BPBlankPDF(2);
    [controller compare:2 pdf:other.bytes length:other.length];
    BPCheck(after.hidden && !view.compare.failure.hidden, "a comparison with missing pages is not reported");
    [controller compare:0 pdf:NULL length:0];
    [view layoutSubtreeIfNeeded];
    BPCheck(after.hidden && !after.document && view.compare.failure.hidden, "the comparison did not close");
    BPCheck(BPSameRect(BPPlace(controller, view.preview), BPPlace(controller, view.split.arrangedSubviews[1])),
            "the preview does not fill the canvas after a comparison");
    BPCheckShown(controller, 3);
}

static void BPTestZoom(BPCountingController *controller) {
    BPWorkspaceView *view = controller.view;
    BPLoad(controller, BPBlankPDF(2), 2, 0);
    BPCheck(view.preview.autoScales, "the first document does not fit the preview");
    view.preview.scaleFactor = 1;
    BPChooseView(controller, @"Zoom In");
    CGFloat larger = view.preview.scaleFactor;
    BPCheck(larger > 1, "Zoom In did not enlarge the page");
    BPLoad(controller, BPBlankPDF(2), 2, 0);
    BPCheck(fabs(view.preview.scaleFactor - larger) < 0.001, "a reload changed the zoom");
    BPChooseView(controller, @"Zoom Out");
    BPCheck(view.preview.scaleFactor < larger, "Zoom Out did not reduce the page");
    BPChooseView(controller, @"Fit Page");
    BPCheck(view.preview.autoScales, "Fit Page did not fit the page");
}

static void BPTestDrag(BPCountingController *controller) {
    BPLoad(controller, BPBlankPDF(3), 3, 2);
    [controller.queue removeAllObjects];
    BPMovePage(controller, 2, 0);
    [NSNotificationCenter.defaultCenter postNotificationName:PDFThumbnailViewDocumentEditedNotification
                                                      object:controller.view.thumbnails];
    BPCheck(controller.dragPending, "the drag was not observed");
    [controller finishThumbnailDrag];
    BPCheckShown(controller, 3);
    BPEvent *event = controller.queue.firstObject;
    BPCheck(controller.queue.count == 1 && event.action == BPActionMove && event.a == 2 && event.b == 0,
            "the drag did not request one move");
}

// The view also creates its panes when used without a controller.
static void BPTestView(BPCountingController *controller) {
    BPWorkspaceView *view = [[BPWorkspaceView alloc] initWithActions:controller];
    BPCheckNotCreated(view);
    [view showDocument:nil failed:YES];
    BPCheckNotCreated(view);
    BPCheckEmpty(view, YES);
    PDFDocument *document = [[PDFDocument alloc] initWithData:BPBlankPDF(2)];
    [view showDocument:document failed:NO];
    BPCheck(view.preview.document == document && !view.preview.hidden, "the view did not show the document");
    NSArray<NSView *> *panes = BPPDFKitViews(view);
    BPCheck(panes.count == 3, "the view did not create its panes");
    [view preparePreview];
    [view preparePreview];
    BPCheck([BPPDFKitViews(view) isEqualToArray:panes], "preparing again changed the panes");
    BPCheck(view.preview.document == document, "preparing again dropped the document");
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        NSDictionary<NSString *, void (^)(BPCountingController *)> *scenarios = @{
            @"launch" : ^(BPCountingController *c) { BPTestLaunch(c); },
            @"failed" : ^(BPCountingController *c) { BPTestFailed(c); },
            @"load" : ^(BPCountingController *c) { BPTestLoad(c); },
            @"reload" : ^(BPCountingController *c) { BPTestReload(c); },
            @"clear" : ^(BPCountingController *c) { BPTestClear(c); },
            @"compare" : ^(BPCountingController *c) { BPTestCompare(c); },
            @"zoom" : ^(BPCountingController *c) { BPTestZoom(c); },
            @"drag" : ^(BPCountingController *c) { BPTestDrag(c); },
            @"view" : ^(BPCountingController *c) { BPTestView(c); },
        };
        void (^run)(BPCountingController *) = argc == 2 ? scenarios[@(argv[1])] : nil;
        BPCheck(run != nil, "expected a known SCENARIO");
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
        BPCountingController *controller = BPLaunch();
        run(controller);
        BPCheck(!controller.window.visible, "the test showed a window");
        puts("passed");
    }
    return 0;
}
