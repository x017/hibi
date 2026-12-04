"""python-for-android entry point.

buildozer/p4a loads ``main.py`` from the packaged ``source.dir`` (``src/``).
It boots the Kivy-hosted bridge that renders Hibi offscreen with nexa's
software rasterizer (see ``hibi/android_host.py``).
"""

from hibi.android_host import run

if __name__ == "__main__":
    run()
