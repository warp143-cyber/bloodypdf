#!/bin/sh
# BLOOD_CC wrapper for native Mac tests only. Never use it for a release build.
# Links get an rpath to BLOODYPDF_TEST_LIBDIR because Blood clears DYLD_LIBRARY_PATH.
set -u

skip= has_input= no_link=

classify() {
    if [ -n "$skip" ]; then skip=; return; fi
    case $1 in
        -c|-S|-E|-M|-MM|-r|-fsyntax-only|--analyze|--precompile|-emit-ast) no_link=1 ;;
        --compile|--assemble|--preprocess) no_link=1 ;;
        --version|--help|-help|'-###'|-dump*|-print-*|--print-*) no_link=1 ;;
        -o|-x|-l|-L|-I|-D|-U|-F|-T|-u|-z|-e|-arch|-target|-framework|-weak_framework) skip=1 ;;
        -isysroot|-isystem|-iquote|-idirafter|-include|-imacros|-MF|-MT|-MQ|-MJ) skip=1 ;;
        -Xlinker|-Xclang|-Xassembler|-Xpreprocessor|-mllvm|-rpath|-install_name) skip=1 ;;
        -?*|'') ;;
        *) has_input=1 ;;
    esac
}

for arg do
    case $arg in @*) if [ -f "${arg#@}" ]; then
        # xargs splits quotes and backslashes like a clang response file.
        while IFS= read -r token; do classify "$token"; done <<EOF
$(xargs printf '%s\n' <"${arg#@}")
EOF
        continue
    fi ;; esac
    classify "$arg"
done

# A plain "clang -v" has no input, so it is a probe rather than a link.
if [ -n "$no_link" ] || [ -z "$has_input" ]; then exec /usr/bin/clang "$@"; fi

fail() { printf 'test-clang.sh: %s\n' "$1" >&2; exit 1; }
libdir=${BLOODYPDF_TEST_LIBDIR:-}
case $libdir in /*) ;; *) fail "BLOODYPDF_TEST_LIBDIR must be an absolute path, got '$libdir'" ;; esac
for name in libheif.1.dylib libde265.0.dylib libwebpdecoder.3.dylib; do
    [ -f "$libdir/$name" ] || fail "missing test library: $libdir/$name"
done
exec /usr/bin/clang "$@" -Xlinker -rpath -Xlinker "$libdir"
