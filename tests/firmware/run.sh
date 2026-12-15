#!/bin/sh
# Builds and runs the host test of the start boost. Needs only a C++17 compiler.
set -e
here=$(cd "$(dirname "$0")" && pwd)
sketch="$here/../../firmware/HarveyRobot"
tmp=$(mktemp -d)
extra=""
if [ ! -f "$sketch/secrets.h" ]; then
  cp "$sketch/secrets.example.h" "$tmp/secrets.h"
  extra="-I$tmp"
fi
${CXX:-g++} -std=c++17 -Wall -I"$here/stubs" -I"$sketch" $extra -x c++ -o "$tmp/t" "$here/test_start_boost.cpp"
"$tmp/t"
