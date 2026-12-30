// Memory-only JPEG and PNG export of one PDF page. Requires ARC.
// Links Foundation, AppKit, CoreGraphics and PDFKit.
//
// Both entry points belong to the main thread. bp_image_start encodes a page
// and returns its byte count. bp_image_copy hands over those bytes and always
// drops them, so a caller that abandons a result can pass NULL and 0.

#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <PDFKit/PDFKit.h>

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#if !__has_feature(objc_arc)
#error "macos_export.m must be compiled with -fobjc-arc"
#endif

uint64_t bp_image_start(const uint8_t *pdf, size_t length, uint64_t index, uint64_t format);
void bp_image_copy(uint8_t *dest, size_t size);

enum { BPImageFormatJPEG = 1, BPImageFormatPNG = 2 };

static const double BPPixelsPerPoint = 2.0;
static const double BPMaxPixels = 40000000.0;
static const double BPJPEGQuality = 0.9;

// Main thread only.
static NSData *bpImageResult = nil;

// Crop box size in points as displayed, after page rotation.
static CGSize BPDisplayedSize(PDFPage *page) {
    CGRect box = CGRectStandardize([page boundsForBox:kPDFDisplayBoxCropBox]);
    BOOL sideways = page.rotation % 180 != 0;
    return sideways ? CGSizeMake(box.size.height, box.size.width) : box.size;
}

// Rounds each axis once, ties upward. Rejects unusable or oversized pages
// before any pixel memory is allocated.
static BOOL BPPixelSize(CGSize points, size_t *width, size_t *height) {
    double w = floor(points.width * BPPixelsPerPoint + 0.5);
    double h = floor(points.height * BPPixelsPerPoint + 0.5);
    if (!isfinite(w) || !isfinite(h) || w < 1 || h < 1 || w * h > BPMaxPixels) {
        return NO;
    }
    *width = (size_t)w;
    *height = (size_t)h;
    return YES;
}

// Opaque white sRGB canvas, released with the current autorelease pool.
static CGContextRef BPWhiteCanvas(size_t width, size_t height) {
    CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    if (space == NULL) {
        return NULL;
    }
    CGBitmapInfo info = (CGBitmapInfo)kCGImageAlphaNoneSkipLast | kCGBitmapByteOrder32Big;
    CGContextRef canvas = CGBitmapContextCreate(NULL, width, height, 8, 0, space, info);
    CGColorSpaceRelease(space);
    if (canvas == NULL) {
        return NULL;
    }
    CFAutorelease(canvas);
    CGContextSetRGBFillColor(canvas, 1, 1, 1, 1);
    CGContextFillRect(canvas, CGRectMake(0, 0, width, height));
    CGContextSetInterpolationQuality(canvas, kCGInterpolationHigh);
    CGContextSetShouldSmoothFonts(canvas, false);
    return canvas;
}

static NSData *BPEncode(CGContextRef canvas, CGSize points, uint64_t format) {
    CGImageRef image = CGBitmapContextCreateImage(canvas);
    if (image == NULL) {
        return nil;
    }
    NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithCGImage:image];
    CGImageRelease(image);
    rep.size = points; // Records the physical size as resolution metadata.
    if (format == BPImageFormatJPEG) {
        return [rep representationUsingType:NSBitmapImageFileTypeJPEG
                                 properties:@{NSImageCompressionFactor : @(BPJPEGQuality)}];
    }
    return [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
}

static NSData *BPRenderPage(PDFPage *page, uint64_t format) {
    CGSize points = BPDisplayedSize(page);
    size_t width = 0;
    size_t height = 0;
    if (!BPPixelSize(points, &width, &height)) {
        return nil;
    }
    CGContextRef canvas = BPWhiteCanvas(width, height);
    if (canvas == NULL) {
        return nil;
    }
    // Fill the rounded canvas exactly, leaving no partial white edge.
    CGContextScaleCTM(canvas, width / points.width, height / points.height);
    // PDFKit applies the crop origin, clipping, rotation and annotations.
    [page drawWithBox:kPDFDisplayBoxCropBox toContext:canvas];
    return BPEncode(canvas, points, format);
}

static NSData *BPExport(const uint8_t *pdf, size_t length, uint64_t index, uint64_t format) {
    NSData *source = [NSData dataWithBytes:pdf length:length];
    PDFDocument *document = [[PDFDocument alloc] initWithData:source];
    if (document == nil || document.isLocked || index >= document.pageCount) {
        return nil;
    }
    PDFPage *page = [document pageAtIndex:(NSUInteger)index];
    return page == nil ? nil : BPRenderPage(page, format);
}

// index is zero based. format is 1 for JPEG or 2 for PNG. Returns 0 on failure.
uint64_t bp_image_start(const uint8_t *pdf, size_t length, uint64_t index, uint64_t format) {
    if (![NSThread isMainThread]) {
        return 0;
    }
    bpImageResult = nil;
    if (pdf == NULL || length == 0 ||
        (format != BPImageFormatJPEG && format != BPImageFormatPNG)) {
        return 0;
    }
    @autoreleasepool {
        // An Objective-C exception must not unwind into the foreign caller.
        @try {
            bpImageResult = BPExport(pdf, length, index, format);
        } @catch (NSException *exception) {
            (void)exception;
            bpImageResult = nil;
        }
    }
    return bpImageResult.length;
}

// Copies only when size matches the result exactly. Always releases the result.
void bp_image_copy(uint8_t *dest, size_t size) {
    if (![NSThread isMainThread]) {
        return;
    }
    NSData *result = bpImageResult;
    bpImageResult = nil;
    if (dest != NULL && result.length > 0 && size == result.length) {
        memcpy(dest, result.bytes, size);
    }
}
