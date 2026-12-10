#!/usr/bin/env bash
# Builds and tests the Java client with the JDK alone (no Maven or Gradle needed).
set -euo pipefail
cd "$(dirname "$0")"
rm -rf build && mkdir -p build/classes build/test
javac --release 17 -Xlint:all -Werror -d build/classes $(find src/main -name '*.java')
javac --release 17 -cp build/classes -d build/test $(find src/test -name '*.java')
java -cp build/classes:build/test dev.tatkalrush.JsonTest
jar --create --file build/tatkal-cli.jar --main-class dev.tatkalrush.Cli -C build/classes .
echo "built build/tatkal-cli.jar"
