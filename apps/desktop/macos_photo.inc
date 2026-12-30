#pragma mark Photo settings

// Apply replaces every photo option with one event. Cancel keeps the last applied values.
// The caller then reports the options in effect through bp_ui_photo_options, also after undo and redo.
- (void)openPhotoSettings:(id)sender {
    if (![self canReceiveFiles]) {
        return;
    }
    BPPhotoForm *form = [[BPPhotoForm alloc] init];
    [form showValues:self.photoValues ?: @{}];
    [self.window beginSheet:form.panel completionHandler:^(NSModalResponse response) {
        [form.panel orderOut:nil];
        if (response == NSModalResponseOK) {
            self.photoValues = form.values;
            [self send:BPActionPhoto a:0 b:0 text:form.result];
        }
    }];
}
