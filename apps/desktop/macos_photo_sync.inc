#pragma mark - Photo options in effect

// Splits WIDTHxHEIGHTmm into the custom size fields. Named papers stay as they are.
static BOOL BPPhotoReadPaper(NSMutableDictionary<NSString *, NSString *> *values) {
    NSString *paper = values[@"--paper"];
    if (![paper hasSuffix:@"mm"]) {
        return YES;
    }
    NSArray<NSString *> *sides = [[paper substringToIndex:paper.length - 2] componentsSeparatedByString:@"x"];
    if (sides.count != 2) {
        return NO;
    }
    NSString *width = BPPhotoNumber(sides[0], BPPhotoRangeFor(BPPhotoWidth));
    NSString *height = BPPhotoNumber(sides[1], BPPhotoRangeFor(BPPhotoHeight));
    if (!width || !height) {
        return NO;
    }
    values[@"--paper"] = BPPhotoCustom;
    values[BPPhotoWidth] = width;
    values[BPPhotoHeight] = height;
    return YES;
}

// Turns the options built by BPPhotoForm back into its values. Returns nil for malformed text.
static NSMutableDictionary<NSString *, NSString *> *BPPhotoRead(NSString *text) {
    NSMutableDictionary<NSString *, NSString *> *values = [NSMutableDictionary dictionary];
    NSArray<NSString *> *tokens = text.length ? [text componentsSeparatedByString:@"\t"] : @[];
    NSArray<NSString *> *options = BPPhotoOptions();
    for (NSUInteger i = 0; i < tokens.count; i++) {
        NSString *key = tokens[i];
        if (![options containsObject:key] || values[key]) {
            return nil;
        }
        if ([key isEqualToString:@"--grayscale"]) {
            values[key] = @"on";
            continue;
        }
        i++;
        if (i == tokens.count || !tokens[i].length) {
            return nil;
        }
        values[key] = tokens[i];
    }
    return BPPhotoReadPaper(values) ? values : nil;
}

// Replaces the values shown by the next photo dialog. Sends no event.
// Empty or malformed text resets them.
void bp_ui_photo_options(const uint8_t *text, size_t n) {
    @autoreleasepool {
        NSString *options = text && n > 0
            ? [[NSString alloc] initWithBytes:text length:n encoding:NSUTF8StringEncoding] : nil;
        NSMutableDictionary<NSString *, NSString *> *values = BPPhotoRead(options);
        // Keep an unused custom size, so choosing Custom again brings it back.
        if (values.count > 0 && !values[BPPhotoWidth]) {
            values[BPPhotoWidth] = BPShared.photoValues[BPPhotoWidth];
            values[BPPhotoHeight] = BPShared.photoValues[BPPhotoHeight];
        }
        BPShared.photoValues = values ?: @{};
    }
}
