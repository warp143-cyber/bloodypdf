// Runs one thumbnail drag through the real desktop controller and PDFKit, without a window.
// Usage: mac_thumbnail PAGES SELECTED FROM TO MODE
// Prints one "Action a b" line for each queued event. Exits with 2 if a check fails.
#include <stdio.h>
#include <stdlib.h>
#include "../../apps/desktop/macos.m"

@interface BPOffscreenController : BPController
@end

@implementation BPOffscreenController
// Keep the test from posting application events.
- (void)wake {
}
@end

static void BPCheck(BOOL passed, const char *message) {
    if (passed) return;
    fprintf(stderr, "%s\n", message);
    exit(2);
}

// Each page has its own width, so its identity survives a reload.
static CGFloat BPWidth(NSUInteger index) {
    return 200 + 10 * (CGFloat)index;
}

static NSData *BPBlankPDF(NSUInteger pages) {
    NSMutableData *data = [NSMutableData data];
    CGDataConsumerRef consumer = CGDataConsumerCreateWithCFData((__bridge CFMutableDataRef)data);
    CGContextRef context = CGPDFContextCreate(consumer, NULL, NULL);
    BPCheck(context != NULL, "could not create the PDF");
    for (NSUInteger i = 0; i < pages; i++) {
        CGRect box = CGRectMake(0, 0, BPWidth(i), 300);
        CGContextBeginPage(context, &box);
        CGContextEndPage(context);
    }
    CGPDFContextClose(context);
    CGContextRelease(context);
    CGDataConsumerRelease(consumer);
    return data;
}

// Exchanging neighbors moves the page and keeps every PDFPage object.
static void BPMovePage(BPController *controller, NSUInteger from, NSUInteger to) {
    PDFDocument *document = controller.view.preview.document;
    PDFPage *moved = controller.loadedPages[from];
    for (NSUInteger at = from; at != to;) {
        NSUInteger next = at < to ? at + 1 : at - 1;
        [document exchangePageAtIndex:at withPageAtIndex:next];
        at = next;
    }
    BPCheck([document pageAtIndex:to] == moved, "PDFKit did not move the page");
    for (PDFPage *page in controller.loadedPages) {
        BPCheck([document indexForPage:page] != NSNotFound, "PDFKit replaced a page object");
    }
    [controller.view.preview goToPage:moved];
}

// PDFKit on macOS 27 inserts a copy of the dragged page, keeps the original and posts no notification.
static void BPDropCopy(BPController *controller, NSUInteger from, NSUInteger to) {
    PDFDocument *document = controller.view.preview.document;
    PDFPage *copy = [controller.loadedPages[from] copy];
    [document insertPage:copy atIndex:to > from ? to + 1 : to];
}

// A page from another file must not enter the caller's document.
static void BPDropForeign(BPController *controller, NSUInteger to) {
    PDFDocument *other = [[PDFDocument alloc] initWithData:BPBlankPDF(1)];
    [controller.view.preview.document insertPage:[[other pageAtIndex:0] copy] atIndex:to];
}

static void BPCheckRestored(BPController *controller, NSUInteger pages) {
    PDFDocument *document = controller.view.preview.document;
    BPCheck(!controller.dragPending, "the drag is still pending");
    BPCheck(document.pageCount == pages && controller.loadedPages.count == pages, "the page count changed");
    for (NSUInteger i = 0; i < pages; i++) {
        PDFPage *page = [document pageAtIndex:i];
        BPCheck(controller.loadedPages[i] == page, "the loaded pages differ from the document");
        BPCheck(fabs([page boundsForBox:kPDFDisplayBoxMediaBox].size.width - BPWidth(i)) < 0.01,
                "the caller's page order was not restored");
    }
}

static void BPPrintEvents(BPController *controller) {
    NSDictionary<NSNumber *, NSString *> *names = @{
        @(BPActionMove) : @"Move", @(BPActionSelect) : @"Select",
        @(BPActionSave) : @"Save", @(BPActionUndo) : @"Undo",
    };
    for (BPEvent *event in controller.queue) {
        NSString *name = names[@(event.action)] ?: @"Other";
        printf("%s %llu %llu\n", name.UTF8String, (unsigned long long)event.a, (unsigned long long)event.b);
    }
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        BPCheck(argc == 6, "expected PAGES SELECTED FROM TO MODE");
        NSUInteger pages = strtoul(argv[1], NULL, 10), selected = strtoul(argv[2], NULL, 10);
        NSUInteger from = strtoul(argv[3], NULL, 10), to = strtoul(argv[4], NULL, 10);
        NSString *mode = @(argv[5]);
        BPCheck(selected < pages && from < pages && to < pages, "a page is out of range");
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];

        BPOffscreenController *controller = [[BPOffscreenController alloc] init];
        controller.queue = [NSMutableArray array];
        controller.view = [[BPWorkspaceView alloc] initWithActions:controller];
        controller.pages = pages;
        controller.selected = selected;
        controller.previewData = BPBlankPDF(pages);
        [controller loadPreview];
        [controller showSelection];
        BPCheckRestored(controller, pages);

        // Actions that were already waiting when the drag ended.
        if ([mode isEqualToString:@"select"]) [controller send:BPActionSelect a:selected b:0 text:nil];
        if ([mode isEqualToString:@"save"]) [controller send:BPActionSave a:0 b:0 text:nil];

        // The app registers this observer when its window opens.
        [NSNotificationCenter.defaultCenter addObserver:controller selector:@selector(thumbnailsEdited:)
                                                   name:PDFThumbnailViewDocumentEditedNotification object:nil];
        if ([mode isEqualToString:@"copy"]) {
            BPDropCopy(controller, from, to);
        } else if ([mode isEqualToString:@"foreign"]) {
            BPDropForeign(controller, to);
        } else {
            BPMovePage(controller, from, to);
            [controller thumbnailsEdited:nil];
        }
        if ([mode isEqualToString:@"twice"]) [controller thumbnailsEdited:nil];
        BPCheck(controller.dragPending, "the drag was not recorded");
        // A later action finishes the drag itself.
        if ([mode isEqualToString:@"undo"]) [controller send:BPActionUndo a:0 b:0 text:nil];
        [controller finishThumbnailDrag];
        if ([mode isEqualToString:@"twice"]) [controller finishThumbnailDrag];

        BPCheckRestored(controller, pages);
        BPPrintEvents(controller);
    }
    return 0;
}
