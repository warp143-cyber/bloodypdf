/* Takes the place of an installed program in a test installer. Never ends and opens no window.
   Built once as a window program and once as a console program. */
#include <windows.h>

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR line, int show) {
    (void)instance, (void)previous, (void)line, (void)show;
    Sleep(INFINITE);
    return 0;
}
