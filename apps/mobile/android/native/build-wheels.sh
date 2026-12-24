#!/usr/bin/env bash
# Build what PyPI has no Android wheel of: this repository's own engine,
# pydantic-core and rapidfuzz. Everything else the engine imports is pure Python.
#
#   ANDROID_NDK_HOME=... apps/mobile/android/native/build-wheels.sh [minos]
#
# With `minos`, rebuild only the engine wheel. Needs uv, Python 3.14, curl and
# unzip; the full build also needs CMake 3.28+, a Rust toolchain with both
# Android targets, and maturin. Wheels go to native/wheels/, which Git ignores.
set -euo pipefail

PYDANTIC=2.50.5
PYDANTIC_URL=https://files.pythonhosted.org/packages/fb/63/0ceb815a7762576027ce388544c573d440574f95afb1302a2496b96db548/pydantic_core-2.50.5.tar.gz
PYDANTIC_SHA256=1e740886083ff95530d694e6a3f09ed914bcf92a496d16acd307c6c3484fc36d
RAPIDFUZZ=4.0.1
RAPIDFUZZ_URL=https://files.pythonhosted.org/packages/6a/17/033148c9d1e6564ddd13b942ede94ce389ec21c6034bfcdcc4589e6d3b81/rapidfuzz-4.0.1.tar.gz
RAPIDFUZZ_SHA256=e8605966c19d216f498e28e8f52ff9f9446dfb2df75666869bf5a8140d50216a
TARGET=3.14.8-0
API=26
MAVEN=${MAVEN:-https://repo1.maven.org/maven2}
MATURIN=${MATURIN:-maturin}
UV=${UV:-uv}
PYTHON=${PYTHON:-python3.14}

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
wheels="$here/wheels"
mkdir -p "$wheels"

rm -f "$wheels"/minos_health-*.whl
"$UV" build --wheel --python "$PYTHON" --out-dir "$wheels" "$root"
if [ "${1:-}" = minos ]; then exit 0; fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
tools="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/$(uname -s | tr '[:upper:]' '[:lower:]')-x86_64/bin"

fetch() {
  curl -fsSL -o "$work/$1.tar.gz" "$2"
  echo "$3  $work/$1.tar.gz" | sha256sum --check --quiet
  mkdir -p "$work/$1"
  tar -xzf "$work/$1.tar.gz" -C "$work/$1" --strip-components=1
}
fetch pydantic-core "$PYDANTIC_URL" "$PYDANTIC_SHA256"
fetch rapidfuzz "$RAPIDFUZZ_URL" "$RAPIDFUZZ_SHA256"

pydantic_core() {
  local abi=$1 triple=$2 headers=$3
  cat > "$work/pyo3-$abi.txt" <<EOF
implementation=CPython
version=3.14
shared=true
abi3=false
lib_name=python3.14
lib_dir=$headers/jniLibs/$abi
pointer_width=64
build_flags=
suppress_build_script_link_lines=false
EOF
  local name=${triple//-/_}
  (
    cd "$work/pydantic-core"
    export PYO3_CONFIG_FILE="$work/pyo3-$abi.txt" ANDROID_API_LEVEL=$API
    export "CC_$name=$tools/$triple$API-clang" "AR_$name=$tools/llvm-ar"
    export "CARGO_TARGET_${name^^}_LINKER=$tools/$triple$API-clang"
    # Why: Android 15 devices may map memory in 16 KB pages.
    export "CARGO_TARGET_${name^^}_RUSTFLAGS=-C link-arg=-Wl,-z,max-page-size=16384 -L native=$headers/jniLibs/$abi -l dylib=python3.14"
    "$MATURIN" build --release --target "$triple" --interpreter "$PYTHON" --out "$wheels"
  )
}

rapidfuzz() {
  local abi=$1 triple=$2 headers=$3 source="$work/rapidfuzz-$1" built="$work/built-$1"
  local library="$headers/jniLibs/$abi/libpython3.14.so"
  cp -r "$work/rapidfuzz" "$source"
  (
    cd "$source"
    export SETUPTOOLS_EXT_SUFFIX=".cpython-314-$triple.so"
    export CMAKE_ARGS="-DCMAKE_TOOLCHAIN_FILE=$ANDROID_NDK_HOME/build/cmake/android.toolchain.cmake -DANDROID_ABI=$abi -DANDROID_PLATFORM=android-$API -DANDROID_STL=c++_static -DANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES=ON -DPython_INCLUDE_DIR=$headers/include/python3.14 -DPython_LIBRARY=$library -DPython3_EXECUTABLE=$(command -v "$PYTHON") -DCMAKE_MODULE_LINKER_FLAGS=$library"
    "$UV" build --wheel --python "$PYTHON" --out-dir "$built" .
  )
  # Why: the build names the wheel after the host; its modules are for the phone.
  "$UV" tool run wheel tags --remove --platform-tag "android_${API}_${abi//-/_}" "$built"/*.whl
  cp "$built"/*.whl "$wheels/"
}

for pair in arm64-v8a:aarch64-linux-android x86_64:x86_64-linux-android; do
  abi=${pair%%:*}
  headers="$work/target-$abi"
  mkdir -p "$headers"
  curl -fsSL -o "$headers.zip" "$MAVEN/com/chaquo/python/target/$TARGET/target-$TARGET-$abi.zip"
  unzip -q "$headers.zip" -d "$headers"
  pydantic_core "$abi" "${pair#*:}" "$headers"
  rapidfuzz "$abi" "${pair#*:}" "$headers"
done
ls -l "$wheels"
