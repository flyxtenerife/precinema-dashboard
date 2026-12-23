#!/bin/bash
# Builds FlyX-Precinema.apk. Needs JDK 17 + Android SDK (platform 34, build-tools 34.0.0) and the signing key (never commit it).
set -e
JDK="/c/Program Files/Microsoft/jdk-17.0.21.103-hotspot"; SDK="/c/Users/flyxt/android-sdk"; BT="$SDK/build-tools/34.0.0"
KEY="C:/Users/flyxt/flyx-precinema-key.jks"; PW="C:/Users/flyxt/flyx-precinema-key-password.txt"
cd "$(dirname "$0")"; OUT="${1:-build}"; rm -rf "$OUT"; mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"
"$BT/aapt2.exe" compile --dir res -o "$OUT/res.zip"
"$BT/aapt2.exe" link -o "$OUT/base.apk" -I "$SDK/platforms/android-34/android.jar" --manifest AndroidManifest.xml --java "$OUT/gen" "$OUT/res.zip"
"$JDK/bin/javac.exe" -source 8 -target 8 -cp "$SDK/platforms/android-34/android.jar" -d "$OUT/classes" $(find src "$OUT/gen" -name '*.java')
"$BT/d8.bat" --lib "$SDK/platforms/android-34/android.jar" --output "$OUT/dex" $(find "$OUT/classes" -name '*.class')
cp "$OUT/base.apk" "$OUT/unsigned.apk"; (cd "$OUT/dex" && "$JDK/bin/jar.exe" uf ../unsigned.apk classes.dex)
"$BT/zipalign.exe" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
"$BT/apksigner.bat" sign --ks "$KEY" --ks-pass "file:$PW" --out "$OUT/FlyX-Precinema.apk" "$OUT/aligned.apk"
"$BT/apksigner.bat" verify "$OUT/FlyX-Precinema.apk" && echo BUILT "$OUT/FlyX-Precinema.apk"
