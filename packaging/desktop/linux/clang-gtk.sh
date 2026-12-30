#!/bin/sh
set -ef
flags=$(pkg-config --cflags gtk+-3.0 cairo libjpeg)
# Split the system flags into arguments and preserve Blood's arguments verbatim.
exec /usr/bin/clang $flags "$@"
