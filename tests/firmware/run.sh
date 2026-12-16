#!/bin/sh
# Builds and runs the host tests of the sketch. Needs only a C++17 compiler.
set -e
here=$(cd "$(dirname "$0")" && pwd)
sketch="$here/../../firmware/HarveyRobot"
tmp=$(mktemp -d)
extra=""
if [ ! -f "$sketch/secrets.h" ]; then
  cp "$sketch/secrets.example.h" "$tmp/secrets.h"
  extra="-I$tmp"
fi
for test in "$here"/test_*.cpp; do
  echo "$(basename "$test"):"
  ${CXX:-g++} -std=c++17 -Wall -I"$here/stubs" -I"$sketch" $extra -x c++ -o "$tmp/t" "$test"
  "$tmp/t"
done
