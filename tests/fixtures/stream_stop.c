/*
 * Raise SIGTERM after a complete row reaches the pipe but before disarming.
 * From the repository root on POSIX systems, run
 * cc -std=c11 -pthread libs/output/publish.c tests/fixtures/stream_stop.c -o stream_stop && ./stream_stop
 */
#define _POSIX_C_SOURCE 200809L
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int32_t bp_watch_cancel(void);
int32_t bp_stream_fd(int32_t fd);
int32_t bp_begin_notice(int32_t fd, uint64_t size);

static void require(int ok, const char *message) {
    if (!ok) {
        fprintf(stderr, "stream_stop: %s\n", message);
        exit(EXIT_FAILURE);
    }
}

int main(void) {
    static const char row[] = "[{\"index\":1}\n";
    static const char report[] = "[{\"index\":1}\n]\n";
    int ends[2];
    require(pipe(ends) == 0 && ends[0] > STDERR_FILENO, "pipe setup failed");
    require(dup2(ends[1], STDOUT_FILENO) == STDOUT_FILENO, "dup2 failed");
    require(close(ends[1]) == 0, "close failed");
    require(bp_watch_cancel() == 0, "signal setup failed");
    require(bp_stream_fd(STDOUT_FILENO) == 0, "stdout could not be armed");
    require(write(STDOUT_FILENO, row, sizeof row - 1) == sizeof row - 1, "row failed");
    require(raise(SIGTERM) == 0, "raise failed");
    require(bp_stream_fd(-1) != 0, "cancellation was lost");
    require(bp_begin_notice(STDOUT_FILENO, 2), "bp_begin_notice refused the closing bracket");
    require(write(STDOUT_FILENO, "]\n", 2) == 2, "closing bracket failed");
    require(bp_stream_fd(-1) != 0, "notice cleared cancellation");
    require(close(STDOUT_FILENO) == 0, "close stdout failed");

    // A leaked copy of the writer must fail the check instead of hanging it.
    require(fcntl(ends[0], F_SETFL, O_NONBLOCK) == 0, "nonblocking read setup failed");
    char received[sizeof report];
    require(read(ends[0], received, sizeof received) == sizeof report - 1 &&
            memcmp(received, report, sizeof report - 1) == 0, "wrong report");
    require(read(ends[0], received, 1) == 0, "pipe still open");
    return 0;
}
