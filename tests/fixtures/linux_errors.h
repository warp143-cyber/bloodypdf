/* Included by linux_bounds.c. Long errors may be shortened on screen, but the full
 * message must still be available to a screen reader and on hover. */
static void check_error(const char *text) {
    bp_ui_update(PAGES, 0, CAN_SAVE | CAN_UNDO | CAN_REDO, (const uint8_t *)text, strlen(text));
    settle();
    check_window();
    check_controls();
    check_strip();
    check_preview();
    check_text(ui.position, 1, "the position fits beside the error");
    PangoLayout *layout = gtk_label_get_layout(GTK_LABEL(ui.status));
    int height;
    pango_layout_get_pixel_size(layout, NULL, &height);
    check(pango_layout_get_line_count(layout) <= 3, "errors take at most three lines");
    check(height > 0 && height <= gtk_widget_get_allocated_height(ui.status), "all rendered lines fit");
    check(g_strcmp0(gtk_label_get_text(GTK_LABEL(ui.status)), text) == 0, "the label keeps all the text");
    check(g_strcmp0(atk_object_get_name(gtk_widget_get_accessible(ui.status)), text) == 0, "full accessible name");
    /* GTK normalizes CRLF and CR to LF in tooltips. */
    char **parts = g_strsplit(text, "\r\n", -1);
    char *expected = g_strjoinv("\n", parts);
    g_strfreev(parts);
    g_strdelimit(expected, "\r", '\n');
    char *tip = gtk_widget_get_tooltip_text(ui.status);
    check(g_strcmp0(tip, expected) == 0, "the tooltip contains the full error");
    g_free(tip);
    g_free(expected);
}

/* The underlying text includes the hidden range. Count only suffix bytes that Pango draws. */
static gboolean shows_reason(PangoLayout *layout) {
    static const char reason[] = "(input_too_large)";
    const char *text = pango_layout_get_text(layout);
    if (!g_str_has_suffix(text, reason)) return FALSE;
    int start = (int)(strlen(text) - strlen(reason)), visible = 0;
    PangoLayoutIter *iter = pango_layout_get_iter(layout);
    do {
        PangoLayoutRun *run = pango_layout_iter_get_run_readonly(iter);
        if (!run || (run->item->analysis.flags & PANGO_ANALYSIS_FLAG_IS_ELLIPSIS)) continue;
        int end = run->item->offset + run->item->length;
        if (end > start) visible += end - MAX(start, run->item->offset);
    } while (pango_layout_iter_next_run(iter));
    pango_layout_iter_free(iter);
    return visible == (int)strlen(reason);
}

static void check_import_errors(void) {
    static const struct { const char *stage, *folder; int digits; } errors[] = {
        {"import error, long path", "scans", 1200},
        {"import error, line breaks", "scans\n\n<b>A & B</b>\n1\n2\n3", 1},
        {"import error, CRLF", "a\r\nb\r\nc\r\nd", 1},
        {"import error, other line breaks", "a\rb\342\200\250c\342\200\251d\re", 1},
        {"import errors, long path and line breaks", "a.pdf (decode_failed)    Could not open /b\n\nc", 1200},
    };
    int width = 0, height = 0, now_width = 0, now_height = 0;
    gtk_window_get_size(GTK_WINDOW(ui.window), &width, &height);
    for (guint i = 0; i < G_N_ELEMENTS(errors); i++) {
        char *text = g_strdup_printf("Could not open /%s/%0*d.pdf (input_too_large)",
                                     errors[i].folder, errors[i].digits, 0);
        stage = errors[i].stage;
        check_error(text);
        check(shows_reason(gtk_label_get_layout(GTK_LABEL(ui.status))), "the final reason is rendered");
        g_free(text);
        const char *shown = gtk_label_get_text(GTK_LABEL(ui.status));
        gboolean marked = strstr(shown, "…") || pango_layout_is_ellipsized(gtk_label_get_layout(GTK_LABEL(ui.status)));
        check(g_str_has_prefix(shown, "Could not open"), "the error starts with what failed");
        check(marked || errors[i].digits == 1, "a cut error includes an ellipsis");
        check(strcmp(gtk_label_get_text(GTK_LABEL(ui.position)), "Page 1 of 12") == 0, "the page count is kept");
        stage = "status after an import error";
        set_status("Adding files…"); /* The next import shows this without bp_ui_update. */
        check(g_strcmp0(atk_object_get_name(gtk_widget_get_accessible(ui.status)), "Adding files…") == 0, "no old name");
        check_message("The copy was saved.", 1, 0);
        check(g_strcmp0(atk_object_get_name(gtk_widget_get_accessible(ui.status)), "The copy was saved.") == 0,
              "the next success replaces the error");
    }
    gtk_window_get_size(GTK_WINDOW(ui.window), &now_width, &now_height);
    check(now_width == width && now_height == height, "import errors keep the window size");
}
