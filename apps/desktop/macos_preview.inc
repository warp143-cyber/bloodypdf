// PDFKit view synchronization inside BPController.
#pragma mark Preview

// Actions that render the selected page again. Others can put a different page at the same index.
- (BOOL)keepsSelectedPage {
    switch (self.current.action) {
    case BPActionAdd:
    case BPActionSave:
    case BPActionTarget:
    case BPActionJPEG:
    case BPActionPNG:
    case BPActionPhoto: return YES;
    default: return NO;
    }
}

- (BPScroll)currentScroll {
    BPScroll scroll = {0};
    PDFView *preview = self.view.preview;
    PDFPage *page = self.selected < self.loadedPages.count ? self.loadedPages[self.selected] : nil;
    NSClipView *clip = BPClip(preview);
    if (page && clip && preview.currentPage == page && [self keepsSelectedPage]) {
        scroll.held = YES;
        scroll.page = self.selected;
        scroll.rotation = page.rotation;
        scroll.box = [page boundsForBox:preview.displayBox];
        scroll.scale = preview.scaleFactor;
        scroll.origin = clip.bounds.origin;
    }
    return scroll;
}

// Runs after page navigation, which resets the position. The caller sets the syncing flag.
- (void)restoreScroll:(BPScroll)scroll onPage:(PDFPage *)page {
    PDFView *preview = self.view.preview;
    if (!scroll.held || scroll.page != self.selected || scroll.rotation != page.rotation ||
        !NSEqualRects(scroll.box, [page boundsForBox:preview.displayBox])) {
        return;
    }
    [self.view layoutSubtreeIfNeeded];
    [preview layoutDocumentView];
    NSClipView *clip = BPClip(preview);
    // An origin measured at another zoom points at a different part of the page.
    if (!clip || fabs(preview.scaleFactor - scroll.scale) > 0.0001) {
        return;
    }
    NSRect wanted = clip.bounds;
    wanted.origin = scroll.origin;
    [clip scrollToPoint:[clip constrainBoundsRect:wanted].origin];
    [clip.enclosingScrollView reflectScrolledClipView:clip];
}

// The view creates its PDFKit views for the first usable document. Runs once for each workspace view.
- (void)connectPreview {
    [self.view preparePreview];
    PDFView *preview = self.view.preview;
    preview.delegate = self;
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    [center addObserver:self selector:@selector(pageChanged:) name:PDFViewPageChangedNotification object:preview];
    [center addObserver:self selector:@selector(visiblePagesChanged:)
                   name:PDFViewVisiblePagesChangedNotification object:preview];
}

// The menu exists before the preview does, so its zoom items go through the controller.
- (void)zoomIn:(id)sender {
    [self.view.preview zoomIn:sender];
}

- (void)zoomOut:(id)sender {
    [self.view.preview zoomOut:sender];
}

- (void)loadPreview {
    // A second reload before the selection update keeps the position the user chose.
    if (!self.scroll.held) self.scroll = [self currentScroll];
    self.syncing = YES;
    PDFDocument *document = self.previewData ? [[BPPreviewDocument alloc] initWithData:self.previewData] : nil;
    self.loadedPages = [self pagesOf:document];
    BOOL usable = self.loadedPages.count > 0;
    if (usable && !self.view.preview) [self connectPreview];
    [self.view showDocument:usable ? document : nil failed:self.previewData != nil && !usable];
    // PDFKit can report the first page as current before drawing it.
    if (usable) [self.view.preview goToPage:self.loadedPages.firstObject];
    self.syncing = NO;
}

- (NSArray<PDFPage *> *)pagesOf:(PDFDocument *)document {
    NSMutableArray<PDFPage *> *pages = [NSMutableArray array];
    for (NSUInteger i = 0; i < document.pageCount; i++) {
        PDFPage *page = [document pageAtIndex:i];
        if (page) {
            [pages addObject:page];
        }
    }
    return pages;
}

- (void)showSelection {
    PDFPage *page = self.selected < self.loadedPages.count ? self.loadedPages[self.selected] : nil;
    BPScroll scroll = self.scroll;
    self.scroll = (BPScroll){0};
    if (page) {
        self.syncing = YES;
        if (self.view.preview.currentPage != page) [self.view.preview goToPage:page];
        [self restoreScroll:scroll onPage:page];
        self.syncing = NO;
    }
    [self.view.compare showPage:self.selected];
}

// The preview can still scroll behind a sheet. Return to the page that commands act on.
- (void)sheetEnded:(NSNotification *)note {
    [self showSelection];
    [self.window makeKeyWindow]; // Otherwise the next click only gives the window focus.
}

- (void)clearComparison {
    // Release the old document now, before the caller copies the next one.
    @autoreleasepool {
        [self.view.compare clear];
    }
}

// Mode 0 clears, mode 1 shows the original in both panes and mode 2 shows the given PDF as After.
- (void)compare:(uint64_t)mode pdf:(const uint8_t *)pdf length:(size_t)n {
    [self clearComparison];
    if (mode == 0 || self.loadedPages.count == 0) {
        return;
    }
    NSData *data = nil;
    if (mode == 1 && n == 0) {
        data = self.previewData;
    } else if (mode == 2 && pdf && n > 0) {
        data = [[NSData alloc] initWithBytes:pdf length:n];
    }
    PDFDocument *document = data ? [[PDFDocument alloc] initWithData:data] : nil;
    BOOL usable = document && !document.isLocked && [self pagesOf:document].count == self.loadedPages.count;
    self.syncing = YES;
    [self.view.compare compareWith:usable ? document : nil];
    self.syncing = NO;
}

- (void)pageChanged:(NSNotification *)note {
    PDFPage *page = self.view.preview.currentPage;
    if (self.syncing || !page) {
        return;
    }
    NSUInteger index = [self.loadedPages indexOfObjectIdenticalTo:page];
    [self.view.compare showPage:index];
    // After a drop, PDFKit can report pages from an order the caller has not seen yet.
    if (self.dragPending || ![self canReceiveFiles]) {
        return;
    }
    // During a thumbnail drag the shown positions differ from the caller's until it finishes.
    BOOL settled = index != NSNotFound && [self.view.preview.document indexForPage:page] == index;
    if (settled && index != self.selected) {
        self.selected = index;
        [self refresh];
        [self send:BPActionSelect a:index b:0 text:nil];
    }
}

- (void)visiblePagesChanged:(NSNotification *)note {
    for (PDFPage *page in self.view.preview.visiblePages) {
        BPLockForms(page);
    }
}

// Links stay inert because the workspace never opens the network.
- (void)PDFViewWillClickOnLink:(PDFView *)sender withURL:(NSURL *)url {
}

// PDFKit is still handling the drop here, so the document must not be replaced yet. The event
// loop finishes the drag before it handles more input. The wake covers a drop with no input after it.
- (void)thumbnailsEdited:(NSNotification *)note {
    self.dragPending = YES;
    [NSRunLoop.mainRunLoop performInModes:@[ NSDefaultRunLoopMode ] block:^{ [self wake]; }];
}

// The event may have been fetched by the same wait that delivered the drop. Returns YES after
// putting it back, so the caller applies the move first and the event acts on the new order.
- (BOOL)finishDragBefore:(NSEvent *)event {
    if (!self.dragPending) return NO;
    [self finishThumbnailDrag];
    NSEventMask input = NSEventMaskKeyDown | NSEventMaskLeftMouseDown;
    if (!event || self.queue.count == 0 || !(NSEventMaskFromType(event.type) & input)) return NO;
    [NSApp postEvent:event atStart:YES];
    return YES;
}

// Accessibility can run a command inside the event wait. Its page and enabled state are only
// right after the move, so run it again on a later pass of the event loop.
- (BOOL)deferPastDrag:(id)sender {
    if (!self.dragPending) return NO;
    [self performSelector:@selector(runCommand:) withObject:sender afterDelay:0];
    return YES;
}

// The move selects the page it moved, so it replaces selections that PDFKit reported during the
// drag. Any other waiting action means that the workspace was busy, and the drag is not applied.
- (void)sendDragFrom:(NSUInteger)from to:(NSUInteger)to {
    if (self.quitting || self.window.attachedSheet) return;
    for (BPEvent *event in self.queue) {
        if (event.action != BPActionSelect) return;
    }
    [self.queue removeAllObjects];
    [self send:BPActionMove a:from b:to text:nil];
}

// PDFKit on macOS 27 inserts a copy of the dragged page and keeps the original. Both share one
// page reference. A page from another file matches none, so it is not a move.
- (void)sendCopyIn:(NSArray<PDFPage *> *)now of:(NSArray<PDFPage *> *)was {
    NSUInteger to = 0, from = 0;
    while (to < was.count && now[to] == was[to]) to++;
    while (from < was.count && was[from].pageRef != now[to].pageRef) from++;
    if (from == was.count) return;
    if (to > from) to--; // The original leaves its place before the page arrives.
    if (to != from) [self sendDragFrom:from to:to];
}

// Restores the caller's page order, then reports the drag as a move request.
// Does nothing unless a drag is pending. Must not run inside a PDFKit notification.
- (void)finishThumbnailDrag {
    if (!self.dragPending) return;
    self.dragPending = NO; // Cleared first, because sending the move calls this method again.
    NSArray<PDFPage *> *was = self.loadedPages, *now = [self pagesOf:self.view.preview.document];
    if ([now isEqualToArray:was]) {
        return;
    }
    NSUInteger dragged = self.selected; // Captured before restoring the preview can change it.
    [self loadPreview];
    [self showSelection];
    if (now.count == was.count + 1) {
        [self sendCopyIn:now of:was];
        return;
    }
    if (now.count != was.count) {
        return;
    }
    NSUInteger first = 0, last = was.count - 1;
    while (first < last && now[first] == was[first]) {
        first++;
    }
    while (last > first && now[last] == was[last]) {
        last--;
    }
    // Neighbors identify the move even if PDFKit replaced the dragged page object.
    BOOL backward = first < last && now[first + 1] == was[first];
    BOOL forward = first < last && now[last - 1] == was[last];
    // A swap of two neighbors matches both ways. The page selected before the drop was dragged.
    if (backward && forward && last == first + 1) backward = dragged != first;
    if (backward) {
        [self sendDragFrom:last to:first];
    } else if (forward) {
        [self sendDragFrom:first to:last];
    }
}
