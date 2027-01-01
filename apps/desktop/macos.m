// Native Mac adapter for the desktop workspace. It collects user actions and shows the
// document it is given. Page order, history and file writes belong to the caller.
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/stat.h>
#import "macos_view.m"
#include "macos_photo_controls.inc"
#include "macos_page_crop.inc"

// Values returned by bp_ui_next.
typedef NS_ENUM(int32_t, BPAction) {
    BPActionQuit, BPActionAdd, BPActionSave, BPActionMove, BPActionDelete,
    BPActionDuplicate, BPActionUndo, BPActionRedo, BPActionSelect, BPActionTarget, BPActionJPEG, BPActionPNG,
    BPActionPhoto, BPActionTurn, BPActionCrop,
};

static const uint64_t BPCanUndo = 1, BPCanRedo = 2, BPCanSave = 4;

@interface BPEvent : NSObject
@property(nonatomic) BPAction action;
@property(nonatomic) uint64_t a, b;
@property(nonatomic, copy) NSString *text;
@property(nonatomic, copy) NSData *bytes;
@end

@implementation BPEvent
@end

// PDFKit on macOS 27 does not announce a page that it inserts for a thumbnail drag.
@interface BPPreviewDocument : PDFDocument
@end

@implementation BPPreviewDocument
- (void)insertPage:(PDFPage *)page atIndex:(NSUInteger)index {
    [super insertPage:page atIndex:index];
    [NSNotificationCenter.defaultCenter postNotificationName:PDFThumbnailViewDocumentEditedNotification object:self];
}
@end

@interface BPController : NSObject <NSApplicationDelegate, NSWindowDelegate, NSMenuItemValidation,
                                    PDFViewDelegate, BPWorkspaceActions>
@property(nonatomic, strong) NSWindow *window;
@property(nonatomic, strong) BPWorkspaceView *view;
@property(nonatomic, strong) NSMutableArray<BPEvent *> *queue;
@property(nonatomic, strong) BPEvent *current;
@property(nonatomic, strong) NSData *previewData;
@property(nonatomic, copy) NSArray<PDFPage *> *loadedPages;
@property(nonatomic, copy) NSDictionary<NSString *, NSString *> *photoValues;
@property(nonatomic) uint64_t pages, selected, flags;
@property(nonatomic) BOOL syncing, quitting, droppingMouse, dragPending;
@property(nonatomic) BOOL toolsOpen;
@property(nonatomic) BOOL textHeld; // The key being held began in text, so its repeats stay there.
@property(nonatomic) BPScroll scroll;
@property(nonatomic, weak) BPButton *heldFocus; // Lost focus when it was disabled.
@property(nonatomic) NSTimeInterval focusRestoredAt, importedThrough, pressedAt;
- (void)open;
- (void)close;
- (int32_t)nextAction;
- (void)loadPreview;
- (void)showSelection;
- (void)showStatus:(NSString *)status;
@end

@interface BPController (Focus)
- (void)refresh;
- (void)restoreFocus;
- (void)importReturned;
- (BOOL)editText:(BPCommand)command perform:(BOOL)perform;
- (BOOL)ignoresEvent:(NSEvent *)event;
- (BOOL)isStaleMenuClick:(NSEvent *)event;
@end

@implementation BPController

#pragma mark Events

- (void)application:(NSApplication *)app openFiles:(NSArray<NSString *> *)paths {
    if (self.quitting || self.window.attachedSheet || !paths.count) {
        [app replyToOpenOrPrint:NSApplicationDelegateReplyFailure];
        return;
    }
    for (NSString *path in paths) [self send:BPActionAdd a:0 b:0 text:path];
    [app replyToOpenOrPrint:NSApplicationDelegateReplySuccess];
}

- (BOOL)canReceiveFiles {
    return !self.quitting && self.queue.count == 0 && self.window.attachedSheet == nil;
}

// Work queued from a completion handler does not end the event wait by itself.
- (void)wake {
    [NSApp postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined location:NSZeroPoint
                                   modifierFlags:0 timestamp:0 windowNumber:0 context:nil
                                         subtype:0 data1:0 data2:0]
             atStart:NO];
}

- (void)send:(BPAction)action a:(uint64_t)a b:(uint64_t)b text:(NSString *)text {
    [self finishThumbnailDrag]; // A finished drag comes before any later action.
    BPEvent *event = [[BPEvent alloc] init];
    event.action = action;
    event.a = a;
    event.b = b;
    event.text = text;
    event.bytes = [text dataUsingEncoding:NSUTF8StringEncoding];
    [self.queue addObject:event];
    [self wake];
}

- (int32_t)takeEvent {
    self.current = self.queue.firstObject;
    [self.queue removeObjectAtIndex:0];
    if (self.current.action == BPActionAdd) {
        [self showPending:[NSString stringWithFormat:@"Adding %@…", self.current.text.lastPathComponent]];
    } else if (self.current.action == BPActionSave) {
        [self showPending:@"Saving a copy…"];
    } else if (self.current.action == BPActionJPEG || self.current.action == BPActionPNG) {
        [self showPending:@"Saving the page…"];
    }
    return self.current.action;
}

- (int32_t)nextAction {
    BPAction last = self.current.action;
    if (last == BPActionAdd || last == BPActionPhoto) [self importReturned];
    if (last == BPActionSave || last == BPActionJPEG || last == BPActionPNG) {
        [self.view ignoreSaveClicksThrough:NSProcessInfo.processInfo.systemUptime];
    }
    while (!self.quitting) {
        // The wait can last for hours, so each event gets its own pool. Only a number leaves it.
        @autoreleasepool {
            [self finishThumbnailDrag];
            [self restoreFocus];
            BOOL queued = self.queue.count > 0;
            // Between files of one import, handle waiting input so the window can still close.
            if (queued && self.current.action != BPActionAdd) return [self takeEvent];
            if (!queued) self.current = nil;
            NSEvent *event = [NSApp nextEventMatchingMask:NSEventMaskAny
                                                untilDate:queued ? NSDate.distantPast : NSDate.distantFuture
                                                   inMode:NSDefaultRunLoopMode
                                                  dequeue:YES];
            if ([self finishDragBefore:event] || [self ignoresEvent:event]) continue;
            if (event) {
                [NSApp sendEvent:event];
                [NSApp updateWindows];
            } else if (queued && !self.quitting) {
                return [self takeEvent];
            }
        }
    }
    self.current = nil;
    return BPActionQuit;
}

- (void)requestQuit:(id)sender {
    self.quitting = YES;
    [self wake];
}

- (BOOL)windowShouldClose:(NSWindow *)sender {
    [self requestQuit:sender];
    return NO;
}

- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    [self requestQuit:sender];
    return NSTerminateCancel;
}

- (BOOL)applicationSupportsSecureRestorableState:(NSApplication *)app {
    return YES;
}

#pragma mark Commands

- (BOOL)allows:(BPCommand)command {
    switch (command) {
    case BPCommandJPEG:
    case BPCommandPNG: return self.pages > 0 && self.previewData != nil;
    case BPCommandSave: return self.pages > 0 && (self.flags & BPCanSave) != 0;
    case BPCommandUndo: return (self.flags & BPCanUndo) != 0;
    case BPCommandRedo: return (self.flags & BPCanRedo) != 0;
    case BPCommandLeft: return self.pages > 0 && self.selected > 0;
    case BPCommandRight: return self.pages > 0 && self.selected < self.pages - 1;
    case BPCommandRotateLeft:
    case BPCommandRotateRight:
    case BPCommandCrop:
    case BPCommandDuplicate:
    case BPCommandDelete: return self.pages > 0;
    default: return YES;
    }
}

- (BOOL)validateMenuItem:(NSMenuItem *)item {
    if (item.action == @selector(openDocumentTools:)) return !self.toolsOpen && [self canReceiveFiles];
    if (item.action == @selector(openPhotoSettings:)) return [self canReceiveFiles];
    if (item.action == @selector(zoomIn:)) return self.view.preview.canZoomIn;
    if (item.action == @selector(zoomOut:)) return self.view.preview.canZoomOut;
    return item.action != @selector(runCommand:) || [self editText:item.tag perform:NO] ||
           ([self canReceiveFiles] && [self allows:item.tag]);
}

- (void)runCommand:(id)sender {
    BPCommand command = [sender tag];
    if ([sender isKindOfClass:NSMenuItem.class] &&
        ([self editText:command perform:YES] || [self isStaleMenuClick:NSApp.currentEvent])) {
        return;
    }
    if ([self deferPastDrag:sender]) return;
    // An explicit Return while files are queued applies the limit to the finished selection.
    BOOL pendingTarget = command == BPCommandTarget && self.current.action == BPActionAdd &&
                         !self.quitting && !self.window.attachedSheet;
    if ((!pendingTarget && ![self canReceiveFiles]) || ![self allows:command]) return;
    uint64_t page = self.selected;
    switch (command) {
    case BPCommandAdd: [self chooseFiles]; break;
    case BPCommandSave: [self chooseDestination:BPActionSave]; break;
    case BPCommandJPEG: [self chooseDestination:BPActionJPEG]; break;
    case BPCommandPNG: [self chooseDestination:BPActionPNG]; break;
    case BPCommandUndo: [self send:BPActionUndo a:0 b:0 text:nil]; break;
    case BPCommandRedo: [self send:BPActionRedo a:0 b:0 text:nil]; break;
    case BPCommandLeft: [self send:BPActionMove a:page b:page - 1 text:nil]; break;
    case BPCommandRight: [self send:BPActionMove a:page b:page + 1 text:nil]; break;
    // Turns count clockwise, so three quarters is one turn to the left.
    case BPCommandRotateLeft: [self send:BPActionTurn a:page b:3 text:nil]; break;
    case BPCommandRotateRight: [self send:BPActionTurn a:page b:1 text:nil]; break;
    case BPCommandCrop: [self openCropForPage:page]; break;
    case BPCommandDuplicate: [self send:BPActionDuplicate a:page b:0 text:nil]; break;
    case BPCommandDelete: [self send:BPActionDelete a:page b:0 text:nil]; break;
    case BPCommandTarget: [self sendTarget]; break;
    case BPCommandPhoto: [self openPhotoSettings:sender]; break;
    }
}

- (void)chooseFiles {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.allowsMultipleSelection = YES;
    panel.canChooseDirectories = NO;
    panel.allowedContentTypes = BPInputTypes();
    panel.prompt = @"Add files";
    [self present:panel then:^{ [self receiveFiles:panel.URLs]; }];
}

- (void)chooseDestination:(BPAction)action {
    NSSavePanel *panel = [NSSavePanel savePanel];
    panel.message = @"Choose a new name. BloodyPDF keeps existing files unchanged.";
    UTType *type = action == BPActionPNG ? UTTypePNG : action == BPActionJPEG ? UTTypeJPEG : UTTypePDF;
    panel.allowedContentTypes = @[type];
    panel.nameFieldStringValue = action == BPActionSave ? @"Combined copy.pdf" :
        [NSString stringWithFormat:@"Page %llu.%@", (unsigned long long)self.selected + 1,
                                   type.preferredFilenameExtension];
    [self present:panel then:^{
        if (action == BPActionSave) [self sendTarget];
        [self send:action a:0 b:0 text:panel.URL.path];
    }];
}

- (void)present:(NSSavePanel *)panel then:(void (^)(void))accept {
    panel.preventsApplicationTerminationWhenModal = NO;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse response) {
        [panel orderOut:nil];
        [self showSelection];
        if (response == NSModalResponseOK) accept();
    }];
}

- (void)openCropForPage:(uint64_t)page {
    BPCropForm *form = [[BPCropForm alloc] init];
    [self.window beginSheet:form.panel completionHandler:^(NSModalResponse response) {
        [form.panel orderOut:nil];
        if (response == NSModalResponseOK) [self send:BPActionCrop a:page b:0 text:form.result];
    }];
}

- (void)receiveFiles:(NSArray<NSURL *> *)urls {
    for (NSURL *url in urls) {
        [self send:BPActionAdd a:0 b:0 text:url.path];
    }
}

- (void)sendTarget {
    NSString *text = [self.view.targetField.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (text.length && [text rangeOfCharacterFromSet:NSCharacterSet.decimalDigitCharacterSet.invertedSet].location == NSNotFound) {
        text = [text stringByAppendingString:@" MB"];
    }
    [self send:BPActionTarget a:0 b:0 text:text];
}

#include "macos_photo.inc"
#include "macos_preview.inc"
#include "macos_tools.inc"

#pragma mark Display

- (void)showStatus:(NSString *)status {
    NSTextField *label = self.view.statusLabel;
    if ([label.stringValue isEqualToString:status]) return;
    label.stringValue = status;
    label.toolTip = status;
    NSAccessibilityPostNotificationWithUserInfo(self.window, NSAccessibilityAnnouncementRequestedNotification, @{
        NSAccessibilityAnnouncementKey : status,
        NSAccessibilityPriorityKey : @(NSAccessibilityPriorityMedium),
    });
}

// The caller works on this thread, so draw the message before handing over.
- (void)showPending:(NSString *)status {
    [self showStatus:status];
    [self.window displayIfNeeded];
    [NSRunLoop.currentRunLoop runMode:NSDefaultRunLoopMode beforeDate:NSDate.date];
}

#pragma mark Startup

static NSMenuItem *BPItem(NSMenu *menu, NSString *title, SEL action, NSString *key, id target) {
    NSMenuItem *item = [menu addItemWithTitle:title action:action keyEquivalent:key];
    item.target = target;
    return item;
}

static NSMenu *BPSubmenu(NSString *title) {
    NSMenu *menu = [[NSMenu alloc] initWithTitle:title];
    [NSApp.mainMenu addItemWithTitle:title action:nil keyEquivalent:@""].submenu = menu;
    return menu;
}

- (NSMenu *)menu:(NSString *)title from:(BPCommand)first to:(BPCommand)last {
    NSMenu *menu = BPSubmenu(title);
    for (BPCommand command = first; command <= last; command++) {
        BPCommandInfo info = BPCommands[command];
        NSMenuItem *item = BPItem(menu, info.title, @selector(runCommand:), info.key, self);
        item.keyEquivalentModifierMask = info.modifiers;
        item.tag = command;
    }
    return menu;
}

- (void)createMenus {
    NSApp.mainMenu = [[NSMenu alloc] initWithTitle:@""];
    NSMenu *app = BPSubmenu(@"BloodyPDF");
    BPItem(app, @"Hide BloodyPDF", @selector(hide:), @"h", NSApp);
    BPItem(app, @"Quit BloodyPDF", @selector(requestQuit:), @"q", self);
    NSMenu *file = [self menu:@"File" from:BPCommandAdd to:BPCommandSave];
    for (BPCommand cmd = BPCommandJPEG; cmd <= BPCommandPNG; cmd++) {
        NSMenuItem *item = BPItem(file, BPCommands[cmd].title, @selector(runCommand:), @"", self);
        item.tag = cmd;
    }
    BPItem(file, @"Document Tools…", @selector(openDocumentTools:), @"", self);
    BPItem(file, @"Photo settings…", @selector(openPhotoSettings:), @"p", self).keyEquivalentModifierMask =
        NSEventModifierFlagCommand | NSEventModifierFlagShift;
    BPItem(file, @"Close", @selector(requestQuit:), @"w", self);
    NSMenu *edit = [self menu:@"Edit" from:BPCommandUndo to:BPCommandRedo];
    BPItem(edit, @"Cut", @selector(cut:), @"x", nil);
    BPItem(edit, @"Copy", @selector(copy:), @"c", nil);
    BPItem(edit, @"Paste", @selector(paste:), @"v", nil);
    BPItem(edit, @"Select All", @selector(selectAll:), @"a", nil);
    [self menu:@"Page" from:BPCommandLeft to:BPCommandDelete];
    NSMenu *view = BPSubmenu(@"View");
    BPItem(view, @"Zoom In", @selector(zoomIn:), @"+", self);
    BPItem(view, @"Zoom Out", @selector(zoomOut:), @"-", self);
    BPItem(view, @"Fit Page", @selector(fitPage:), @"0", self.view);
    NSApp.windowsMenu = BPSubmenu(@"Window");
    BPItem(NSApp.windowsMenu, @"Minimize", @selector(performMiniaturize:), @"m", nil);
}

- (void)open {
    self.queue = [NSMutableArray array];
    self.view = [[BPWorkspaceView alloc] initWithActions:self];
    NSSize room = NSScreen.mainScreen.visibleFrame.size;
    self.window = [[NSWindow alloc]
        initWithContentRect:NSMakeRect(0, 0, MIN(1120, room.width - 40), MIN(760, room.height - 60))
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                            NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
                    backing:NSBackingStoreBuffered
                      defer:NO];
    self.window.releasedWhenClosed = NO;
    self.window.restorable = NO;
    self.window.animationBehavior = NSWindowAnimationBehaviorNone;
    self.window.appearance = [NSAppearance appearanceNamed:NSAppearanceNameAqua];
    self.window.title = @"BloodyPDF";
    self.window.subtitle = @"Workspace";
    self.window.contentMinSize = NSMakeSize(860, 560);
    self.window.autorecalculatesKeyViewLoop = YES;
    self.window.delegate = self;
    self.window.contentView = self.view;
    self.window.initialFirstResponder = self.view.buttons[BPCommandAdd];
    [self createMenus];
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    [center addObserver:self selector:@selector(thumbnailsEdited:)
                   name:PDFThumbnailViewDocumentEditedNotification object:nil];
    [center addObserver:self selector:@selector(sheetEnded:) name:NSWindowDidEndSheetNotification object:self.window];
    [self refresh];
    [self.window center];
    [self.view layoutSubtreeIfNeeded];
    [self.view.split setPosition:240 ofDividerAtIndex:0];
    // macOS passes over the button and starts in the size limit, which also loads its text input
    // system. The field refuses the focus until the window is up.
    self.view.targetField.refusesFirstResponder = YES;
    [self.window makeKeyAndOrderFront:nil];
    self.view.targetField.refusesFirstResponder = NO;
    [self.window makeFirstResponder:self.view.buttons[BPCommandAdd]];
}

- (void)close {
    [NSNotificationCenter.defaultCenter removeObserver:self];
    if (self.window.attachedSheet) {
        [self.window endSheet:self.window.attachedSheet returnCode:NSModalResponseCancel];
    }
    self.window.delegate = nil;
    [self.window close];
    NSApp.mainMenu = nil;
    NSApp.delegate = nil;
}

@end

#include "macos_bridge.inc"
#include "macos_photo_sync.inc"
