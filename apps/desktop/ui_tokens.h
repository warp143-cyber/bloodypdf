/* Shared logical dimensions and sRGB colors for the native desktop shells. */
#ifndef BP_UI_TOKENS_H
#define BP_UI_TOKENS_H

#define BP_HIT 48
#define BP_MARGIN 16
#define BP_GAP 8
#define BP_RADIUS 12

#define BP_MUTED_HEX "#465462"
#define BP_BORDER_HEX "#637180"
#define BP_FOCUS_HEX "#1557a0"
#define BP_ACCENT_HEX "#1557a0"
#define BP_TEXT_HEX "#1f2933"
#define BP_BASE_HEX "#f4f6f8"
#define BP_SURFACE_HEX "#ffffff"
#define BP_ACTION_HEX "#ffffff"
#define BP_DISABLED_HEX "#465462"

#ifdef _WIN32
#define BP_MUTED_RGB RGB(70, 84, 98)
#define BP_BORDER_RGB RGB(99, 113, 128)
#define BP_FOCUS_RGB RGB(21, 87, 160)
#define BP_ACCENT_RGB RGB(21, 87, 160)
#define BP_TEXT_RGB RGB(31, 41, 51)
#define BP_BASE_RGB RGB(244, 246, 248)
#define BP_SURFACE_RGB RGB(255, 255, 255)
#define BP_ACTION_RGB RGB(255, 255, 255)
#define BP_DISABLED_RGB RGB(70, 84, 98)
#endif

#endif
