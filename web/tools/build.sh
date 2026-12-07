#!/usr/bin/env bash
# Builds hibi.wasm — the hibi desktop app ported to CUI (plain clang, no
# Emscripten, no sysroot) and the static site that serves it.
#
#   web/tools/build.sh           build web/site/wasm/hibi.wasm
#
# Environment overrides (used by CI and for local tooling):
#   CC      C compiler with wasm32 output support (default: clang)
#   TARGET  target triple flag passed to CC     (default: --target=wasm32)
#   JOBS    parallel compile jobs               (default: nproc)
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"   # web/
CUI="$HERE/vendor/cui"
SITE="$HERE/site"
OUT="$HERE/build"
mkdir -p "$OUT/obj" "$SITE/wasm"

CC=${CC:-clang}
TARGET=${TARGET:---target=wasm32}
JOBS=${JOBS:-$(nproc 2>/dev/null || echo 4)}
read -ra TARGET_ARR <<< "$TARGET"
CFLAGS=("${TARGET_ARR[@]}" -O2 -std=c99 -g0
        -mbulk-memory -mnontrapping-fptoint -msign-ext -msimd128
        -fno-stack-protector -fno-exceptions -ffunction-sections -fdata-sections
        -isystem "$HERE/shim/include" -I "$CUI/include" -I "$CUI/src"
        -Wno-unused-function -Wno-unused-variable -Wno-unused-but-set-variable -Wno-c11-extensions)
LDFLAGS=(-nostdlib -Wl,--no-entry -Wl,--gc-sections -Wl,--strip-all \
         -Wl,-z,stack-size=4194304 -Wl,--initial-memory=16777216)

read -ra CC_ARR <<< "$CC"

# Debian/Ubuntu put wasm-ld in the versioned LLVM bindir (e.g.
# /usr/lib/llvm-19/bin) which is not always on PATH; clang fails
# with "posix_spawn failed" when it cannot exec it. Only clang
# goes through wasm-ld — other compilers (e.g. zig cc) ship their
# own linker, so leave them alone.
case "${CC_ARR[0]}" in
    *clang*)
        case "$TARGET" in
            *wasm*)
                if ! command -v wasm-ld >/dev/null 2>&1; then
                    # Debian/Ubuntu: /usr/lib/llvm-19/bin · Arch/Manjaro: /usr/lib/llvm/bin
                    llvm_bin=$(for d in /usr/lib/llvm-*/bin /usr/lib/llvm/bin /usr/lib/llvm*/bin; do [ -x "$d/wasm-ld" ] && echo "$d"; done | sort -V | tail -1)
                    if [ -n "$llvm_bin" ] && [ -x "$llvm_bin/wasm-ld" ]; then
                        PATH="$llvm_bin:$PATH"
                        export PATH
                        echo "note: wasm-ld not on PATH; using $llvm_bin/wasm-ld"
                    else
                        echo "error: wasm-ld not found; install it (Debian/Ubuntu: sudo apt-get install -y lld llvm · Arch/Manjaro: sudo pacman -S lld llvm)" >&2
                        exit 1
                    fi
                fi
                ;;
        esac
        ;;
esac

if ! command -v "${CC_ARR[0]}" >/dev/null 2>&1; then
    echo "error: compiler not found: ${CC_ARR[0]}" >&2
    echo "Debian/Ubuntu: sudo apt-get install -y clang lld llvm · Arch/Manjaro: sudo pacman -S clang lld llvm" >&2
    exit 1
fi

compile() {   # src obj [extra flags...]
    local src=$1 obj=$2; shift 2
    "${CC_ARR[@]}" "${CFLAGS[@]}" "$@" -c "$src" -o "$obj"
}

pids=()
LIB_OBJS=()
for s in "$CUI"/src/cui_*.c "$CUI"/src/render/cui_render_sw.c; do
    o="$OUT/obj/lib_$(basename "${s%.c}").o"
    LIB_OBJS+=("$o")
    compile "$s" "$o" &
    pids+=($!)
    if (( ${#pids[@]} >= JOBS )); then wait "${pids[0]}"; pids=("${pids[@]:1}"); fi
done
compile "$HERE/shim/libc.c" "$OUT/obj/libc.o" -fno-builtin &
pids+=($!)
compile "$HERE/host/web_host.c" "$OUT/obj/web_host.o" &
pids+=($!)
compile "$HERE/host/web_app.c" "$OUT/obj/web_app.o" &
pids+=($!)
compile "$HERE/src/hibi.c" "$OUT/obj/hibi.o" -Dmain=web_app_main &
pids+=($!)
for p in "${pids[@]}"; do wait "$p"; done

"${CC_ARR[@]}" "${TARGET_ARR[@]}" "${LDFLAGS[@]}" \
    "$OUT/obj/hibi.o" "$OUT/obj/web_host.o" "$OUT/obj/web_app.o" \
    "${LIB_OBJS[@]}" "$OUT/obj/libc.o" \
    -o "$SITE/wasm/hibi.wasm"

printf '  %-12s %6d KB\n' "hibi.wasm" $(( $(stat -c %s "$SITE/wasm/hibi.wasm") / 1024 ))
echo "built: $SITE/wasm/hibi.wasm"
