/* Checks that the lossy photo warning is shown once, and only while photos remain. Included once, by
 * linux_bounds.c, just before main. */
#ifndef BP_LINUX_WARNING_H
#define BP_LINUX_WARNING_H

/* Written out, because the caller sends exactly these bytes after the status of a lossy job with photos. */
#define WARNING_TAIL "    Detail may be lost"
#define WARNING_LOSSY "--preset\tlossy"

typedef struct {
    const char *stage, *options, *status, *kept; /* The kept text is what the status label must show. */
    int pages;
    gboolean lossy, shown;
} WarningStep;

/* The order matters: each step starts from the state the previous one left. */
static const WarningStep warning_steps[] = {
    {"lossless photo", "--preset\tlossless", "Photo settings applied.", "Photo settings applied.", PAGES, FALSE, FALSE},
    {"lossy photo", WARNING_LOSSY, "Photo settings applied." WARNING_TAIL, "Photo settings applied.", PAGES, TRUE, TRUE},
    {"last photo deleted", WARNING_LOSSY, "Page deleted.", "Page deleted.", PAGES - 1, TRUE, FALSE},
    {"last photo restored", WARNING_LOSSY, "Undone." WARNING_TAIL, "Undone.", PAGES, TRUE, TRUE},
    {"warning text inside a message", WARNING_LOSSY, "Added a" WARNING_TAIL ".pdf", "Added a" WARNING_TAIL ".pdf",
     PAGES, TRUE, FALSE},
    {"warning text after one space", WARNING_LOSSY, "Added. Detail may be lost", "Added. Detail may be lost",
     PAGES, TRUE, FALSE},
    {"warning text twice", WARNING_LOSSY, "Added a" WARNING_TAIL WARNING_TAIL, "Added a" WARNING_TAIL,
     PAGES, TRUE, TRUE},
    {"photo options cleared", "", "Ready.", "Ready.", PAGES, FALSE, FALSE},
};

/* Counts the labels on screen that contain the warning. */
static void count_warnings(GtkWidget *widget, gpointer data) {
    int *count = data;
    if (!gtk_widget_get_mapped(widget)) return;
    if (GTK_IS_LABEL(widget) && strstr(gtk_label_get_text(GTK_LABEL(widget)), PHOTO_LOSSY_NOTICE)) (*count)++;
    if (GTK_IS_CONTAINER(widget)) gtk_container_foreach(GTK_CONTAINER(widget), count_warnings, data);
}

static void check_warning_step(const WarningStep *step, int selected, uint64_t flags) {
    /* The status has no terminator, so the byte after it must not be read as part of the ending. */
    char *status = g_strconcat(step->status, "!", NULL);
    int found = 0, expected = (step->shown ? 1 : 0) + (strstr(step->kept, PHOTO_LOSSY_NOTICE) ? 1 : 0);
    stage = step->stage;
    /* Same order as the caller: options first, then status. */
    bp_ui_photo_options((const uint8_t *)step->options, strlen(step->options));
    bp_ui_update((uint64_t)step->pages, (uint64_t)selected, flags, (const uint8_t *)status, strlen(step->status));
    g_free(status);
    drain_input();
    check((photo.applied.pick[PICK_PRESET] == PRESET_LOSSY) == step->lossy, "the photo preset is applied");
    check(gtk_widget_get_mapped(ui.notice) == step->shown, "the photo warning matches the remaining photos");
    check(strcmp(gtk_label_get_text(GTK_LABEL(ui.notice)), PHOTO_LOSSY_NOTICE) == 0, "the photo warning keeps its text");
    check(gtk_widget_get_mapped(ui.status), "the status stays visible");
    if (!check(strcmp(gtk_label_get_text(GTK_LABEL(ui.status)), step->kept) == 0, "only the warning ending is omitted"))
        fprintf(stderr, "  the status is \"%s\"\n", gtk_label_get_text(GTK_LABEL(ui.status)));
    count_warnings(ui.window, &found);
    if (!check(found == expected, "the warning is not repeated"))
        fprintf(stderr, "  %d visible labels contain it instead of %d\n", found, expected);
}

/* Leaves the pages, status, photo options and warning as they were. */
static void check_single_warning(void) {
    const char *before = stage;
    PhotoChoice applied = photo.applied;
    char *status = g_strdup(gtk_label_get_text(GTK_LABEL(ui.status)));
    gboolean shown = gtk_widget_get_visible(ui.notice);
    int pages = view.pages, selected = view.selected;
    uint64_t flags = ui.flags;
    for (size_t i = 0; i < G_N_ELEMENTS(warning_steps); i++) check_warning_step(&warning_steps[i], selected, flags);
    photo.applied = applied;
    bp_ui_update((uint64_t)pages, (uint64_t)selected, flags, (const uint8_t *)status, strlen(status));
    gtk_widget_set_visible(ui.notice, shown);
    g_free(status);
    settle();
    stage = before;
}

#endif
