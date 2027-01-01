/* The companion opens saved files independently of the workspace document. */
#ifndef BP_LINUX_TOOLS_H
#define BP_LINUX_TOOLS_H

#include <spawn.h>
#include <sys/stat.h>
#include <sys/wait.h>

extern char **environ;

static gboolean tools_executable(const char *path) {
    struct stat candidate, desktop;
    return path && g_path_is_absolute(path) && stat(path, &candidate) == 0 && S_ISREG(candidate.st_mode) &&
           g_file_test(path, G_FILE_TEST_IS_EXECUTABLE) && stat("/proc/self/exe", &desktop) == 0 &&
           (candidate.st_dev != desktop.st_dev || candidate.st_ino != desktop.st_ino);
}

static char *tools_cli(void) {
    const char *configured = g_getenv("BLOODYPDF_CLI");
    if (configured) return g_strdup(configured);
    g_autofree char *desktop = g_file_read_link("/proc/self/exe", NULL);
    if (!desktop) return NULL;
    g_autofree char *dir = g_path_get_dirname(desktop);
    char *nested = g_build_filename(dir, "cli", "bloodypdf", NULL);
    if (tools_executable(nested)) return nested;
    g_free(nested);
    return g_build_filename(dir, "bloodypdf", NULL);
}

static void tools_error(const char *detail) {
    GtkWidget *dialog = gtk_message_dialog_new(GTK_WINDOW(ui.window), GTK_DIALOG_DESTROY_WITH_PARENT | GTK_DIALOG_MODAL,
        GTK_MESSAGE_OTHER, GTK_BUTTONS_CLOSE, "Could not open Document Tools");
    gtk_message_dialog_format_secondary_text(GTK_MESSAGE_DIALOG(dialog), "%s", detail);
    g_signal_connect_swapped(dialog, "response", G_CALLBACK(gtk_widget_destroy), dialog);
    gtk_widget_show(dialog);
}

static void tools_closed(GPid pid, gint status, gpointer window) {
    g_spawn_close_pid(pid);
    if (ui.window != window || !gtk_widget_get_visible(ui.window)) return;
    ui.tools_open = FALSE;
    refresh_controls();
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0)
        tools_error("Document Tools exited unexpectedly. Check that the Python environment in "
                    "BLOODYPDF_PYTHON includes Tk and the BloodyPDF protection package.");
}

static void open_document_tools(void) {
    const char *python = g_getenv("BLOODYPDF_PYTHON");
    if (!tools_executable(python)) {
        tools_error("Set BLOODYPDF_PYTHON to the absolute path of the Python executable with Tk "
                    "and the BloodyPDF protection package installed.");
        return;
    }
    g_autofree char *cli = tools_cli();
    if (!tools_executable(cli)) {
        tools_error("Set BLOODYPDF_CLI to the absolute path of the BloodyPDF command-line executable.");
        return;
    }
    char *args[] = {(char *)python, "-I", "-m", "bloodypdf_protection.desktop", "--cli", cli, NULL};
    pid_t pid;
    if (posix_spawn(&pid, python, NULL, NULL, args, environ) != 0) {
        tools_error("Could not start the Python executable. Check BLOODYPDF_PYTHON and its permissions.");
        return;
    }
    ui.tools_open = TRUE;
    refresh_controls();
    g_child_watch_add_full(G_PRIORITY_DEFAULT, pid, tools_closed, g_object_ref(ui.window), g_object_unref);
}

#endif
