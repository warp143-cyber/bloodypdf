// On a case-insensitive volume, "bloodypdf" may name the desktop app itself.
static BOOL BPToolsExecutable(NSString *path) {
    if (![path hasPrefix:@"/"] || ![NSFileManager.defaultManager isExecutableFileAtPath:path]) return NO;
    struct stat candidate, app;
    NSString *desktop = NSBundle.mainBundle.executablePath;
    return desktop && stat(path.fileSystemRepresentation, &candidate) == 0 && S_ISREG(candidate.st_mode) &&
           stat(desktop.fileSystemRepresentation, &app) == 0 &&
           (candidate.st_dev != app.st_dev || candidate.st_ino != app.st_ino);
}

- (void)toolsError:(NSString *)message {
    if (self.quitting) return;
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"Could not open Document Tools";
    alert.informativeText = message;
    [alert beginSheetModalForWindow:self.window completionHandler:nil];
}

- (void)openDocumentTools:(id)sender {
    if (self.toolsOpen || ![self canReceiveFiles] || [self isStaleMenuClick:NSApp.currentEvent]) return;
    NSDictionary *environment = NSProcessInfo.processInfo.environment;
    NSString *python = environment[@"BLOODYPDF_PYTHON"];
    if (!BPToolsExecutable(python)) {
        [self toolsError:@"Set BLOODYPDF_PYTHON to the full path of the Python executable with "
                         @"Tk and the BloodyPDF provider installed. Then restart BloodyPDF."];
        return;
    }
    NSString *cli = environment[@"BLOODYPDF_CLI"];
    if (!cli) {
        NSString *folder = NSBundle.mainBundle.executablePath.stringByDeletingLastPathComponent;
        // Only a packaged app has Helpers. A source build must not search its parent folder.
        if ([folder hasSuffix:@"/Contents/MacOS"]) {
            cli = [folder.stringByDeletingLastPathComponent stringByAppendingPathComponent:@"Helpers/bloodypdf"];
        }
        if (!BPToolsExecutable(cli)) cli = [folder stringByAppendingPathComponent:@"cli/bloodypdf"];
        if (!BPToolsExecutable(cli)) cli = [folder stringByAppendingPathComponent:@"bloodypdf"];
    }
    if (!BPToolsExecutable(cli)) {
        [self toolsError:@"Set BLOODYPDF_CLI to the full path of the BloodyPDF command-line executable. "
                         @"Then restart BloodyPDF."];
        return;
    }

    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:python];
    task.arguments = @[@"-I", @"-m", @"bloodypdf_protection.desktop", @"--cli", cli];
    task.standardInput = NSFileHandle.fileHandleWithNullDevice;
    __weak BPController *controller = self;
    task.terminationHandler = ^(NSTask *finished) {
        dispatch_async(dispatch_get_main_queue(), ^{
            controller.toolsOpen = NO;
            if (finished.terminationStatus == 0) return;
            [controller toolsError:@"Document Tools exited unexpectedly. Check that the Python selected by "
                                   @"BLOODYPDF_PYTHON has Tk and the BloodyPDF provider installed."];
        });
    };
    self.toolsOpen = [task launchAndReturnError:nil];
    if (!self.toolsOpen) {
        [self toolsError:@"Python could not start. Check BLOODYPDF_PYTHON and executable permissions."];
    }
}
