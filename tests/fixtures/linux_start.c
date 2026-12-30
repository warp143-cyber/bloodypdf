/* Checks that opening the GTK workspace loads no 3D graphics driver. The window never draws with one, and
 * reading the driver and its compiler from disk takes seconds on the first start after a restart.
 *
 * Set BLOODYPDF_LINUX_PDFIUM to the application's libpdfium.so. Build from the repository root:
 *   out="$(mktemp -d)"
 *   cp "$BLOODYPDF_LINUX_PDFIUM" "$out/libpdfium.so"
 *   cc -Wall -Wextra tests/fixtures/linux_start.c -o "$out/linux_start" \
 *      apps/desktop/linux_pdfium.c $(pkg-config --cflags --libs gtk+-3.0) -lm -ldl
 * Run on a fresh private X display with GLX and Mesa installed. The result is 2 when no driver could load:
 *   GDK_BACKEND=x11 xvfb-run -a -s "-screen 0 1440x960x24" "$out/linux_start" */
#include <stdio.h>
#include <stdlib.h>

#include "../../apps/desktop/linux.c"

static const char *const drivers[] = {"libGLX_", "libgallium", "libLLVM", "_dri.so"};

/* Counts the drivers in this process. Prints each one when a prefix is given. */
static int loaded_drivers(const char *prefix) {
    char line[4096];
    int count = 0;
    gboolean seen[G_N_ELEMENTS(drivers)] = {FALSE};
    FILE *maps = fopen("/proc/self/maps", "r");
    if (!maps) return -1;
    while (fgets(line, sizeof line, maps))
        for (guint i = 0; i < G_N_ELEMENTS(drivers); i++)
            if (strstr(line, drivers[i])) seen[i] = TRUE;
    fclose(maps);
    for (guint i = 0; i < G_N_ELEMENTS(drivers); i++) {
        if (!seen[i]) continue;
        if (prefix) printf("%s %s\n", prefix, drivers[i]);
        count++;
    }
    return count;
}

int main(int argc, char **argv) {
    g_unsetenv("GDK_GL");
    if (argc > 1) { /* The control: GTK alone, as it starts without the setting. */
        if (!gtk_init_check(NULL, NULL)) return 1;
        return loaded_drivers(NULL) > 0 ? 0 : 1;
    }
    if (bp_ui_open() != 1) {
        fprintf(stderr, "linux_start: the workspace did not open\n");
        return 1;
    }
    /* Give the window time to appear and draw. */
    for (gint64 end = g_get_monotonic_time() + G_USEC_PER_SEC / 2; g_get_monotonic_time() < end;)
        if (!g_main_context_iteration(NULL, FALSE)) g_usleep(1000);
    int failures = loaded_drivers("FAIL the window loaded");
    if (failures < 0) return 1;
    bp_ui_close();
    if (failures) {
        printf("linux_start: %d checks, %d failed\n", (int)G_N_ELEMENTS(drivers), failures);
        return 1; /* A loaded driver proves that one can load. */
    }
    /* GTK keeps its answer on the display, so the control must run last. */
    char *control[] = {argv[0], "control", NULL};
    int status = 1;
    g_unsetenv("GDK_GL");
    if (!g_spawn_sync(NULL, control, NULL, 0, NULL, NULL, NULL, NULL, &status, NULL) || status != 0) {
        fprintf(stderr, "linux_start: cannot check, this display loads no 3D graphics driver\n");
        return 2;
    }
    printf("linux_start: %d checks, 0 failed\n", (int)G_N_ELEMENTS(drivers));
    return 0;
}
