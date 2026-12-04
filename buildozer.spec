[buildozer]
log_level = 2
warn_on_root = 1

[app]
title = Hibi — 日々
package.name = Hibi
package.domain = ir.x017
source.dir = src
source.include_exts = py
version = 0.1.0

# Kivy drives the Android window/event loop; `nexaui` is the custom recipe in
# p4a-recipes/ that cross-compiles nexa's C99 engine for Android (headless,
# software rasterizer, embedded fonts + Persian shaping).
requirements = python3,kivy==2.3.1,nexaui

# (str) Application entry point: src/main.py imports hibi.android_host
orientation = landscape
fullscreen = 1

#
# Android platform tuning
#
android.api = 34
android.minapi = 24
android.ndk_api = 24
android.archs = arm64-v8a
# Add `x86_64` to android.archs to also build an emulator APK (doubles build time)
android.permissions = INTERNET
android.allow_backup = True
android.add_src = 

#
# Exclusions to keep the APK lean
#
exclude_dirs = tests,.git,.venv,android,dist,bin,.buildozer,__pycache__

[logger]
log_level = 2
