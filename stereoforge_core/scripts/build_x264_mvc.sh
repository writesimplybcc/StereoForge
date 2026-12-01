#!/usr/bin/env bash
# Builds real x264-mvc static library and links it into stereoforge_core/bin/libstereoforge_mvc.{so,dylib}
# Tested on Linux (x86_64/arm64) and macOS (Apple Silicon/Intel).
set -euo pipefail

CORE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PATCH_FILE="$CORE_DIR/patches/0001-x264-mvc-interview.patch"
SRC_DIR="$CORE_DIR/subprojects/x264"
BUILD_DIR="$CORE_DIR/build/x264_mvc"
BIN_DIR="$CORE_DIR/bin"

mkdir -p "$CORE_DIR/subprojects" "$BUILD_DIR" "$BIN_DIR"

if [ ! -d "$SRC_DIR/.git" ]; then
    echo "[build_x264_mvc] Cloning upstream x264..."
    git clone --depth 1 https://code.videolan.org/videolan/x264.git "$SRC_DIR"
    echo "[build_x264_mvc] Applying StereoForge Annex H MVC inter-view patch..."
    git -C "$SRC_DIR" apply "$PATCH_FILE"
fi

echo "[build_x264_mvc] Configuring static 8-bit PIC libx264-mvc..."
cd "$BUILD_DIR"
"$SRC_DIR/configure" \
    --enable-static \
    --enable-pic \
    --bit-depth=8 \
    --chroma-format=420 \
    --disable-cli \
    --disable-opencl \
    --disable-avs \
    --disable-swscale \
    --disable-lavf \
    --disable-ffms \
    --disable-gpac \
    --disable-lsmash

NPROC="$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 4)"
echo "[build_x264_mvc] Building libx264.a with $NPROC threads..."
make -j"$NPROC" libx264.a

UNAME_S="$(uname -s)"
CC_BIN="${CC:-cc}"
if [ "$UNAME_S" = "Darwin" ]; then
    OUT_LIB="$BIN_DIR/libstereoforge_mvc.dylib"
    SHARED_FLAGS="-dynamiclib"
else
    OUT_LIB="$BIN_DIR/libstereoforge_mvc.so"
    SHARED_FLAGS="-shared"
fi

echo "[build_x264_mvc] Linking $OUT_LIB..."
"$CC_BIN" $SHARED_FLAGS -fPIC -O3 \
    -DSTEREOFORGE_USE_X264 \
    -I"$CORE_DIR/include" \
    -I"$CORE_DIR/src" \
    -I"$SRC_DIR" \
    -I"$BUILD_DIR" \
    "$CORE_DIR/src/stereoforge_mvc.c" \
    "$CORE_DIR/src/annex_h_writer.c" \
    "$CORE_DIR/src/inter_view_encoder.c" \
    "$BUILD_DIR/libx264.a" \
    -lpthread -lm \
    -o "$OUT_LIB"

echo "[build_x264_mvc] Built $OUT_LIB successfully!"
