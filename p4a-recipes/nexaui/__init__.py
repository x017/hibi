"""python-for-android recipe: build nexa-ui's C99 engine for Android.

nexa-ui (https://pypi.io/project/nexa-ui/) is a ctypes-bound immediate-mode UI
toolkit whose engine is a single self-contained C99 shared library
(``libnexa_cui.so``). The PyPI sdist ships the full sources under ``csrc/``.

This recipe installs the Python side and then recompiles the native library
with the NDK toolchain as a **headless** engine:

- no windowing (Kivy owns the window & event loop),
- no OpenGL (frames are CPU-rasterized by nexa's software renderer and blitted
  into a Kivy Texture),
- embedded fonts + Persian text shaping + software rasterizer kept intact.

The result is dropped over the wheel's desktop binary inside the target
site-packages; ``nexa._lib.locate_library`` loads it directly (with no
``csrc/`` directory around it never tries to rebuild on-device).
"""

from __future__ import annotations

import subprocess  # noqa: S404 - build-time only, runs on the host machine
from pathlib import Path

from pythonforandroid.recipe import PythonRecipe


class NexaUIRecipe(PythonRecipe):
    version = "1.4.0"
    name = "nexaui"
    url = "https://pypi.io/packages/source/n/nexa-ui/nexa_ui-{version}.tar.gz"
    depends = []
    conflicts = []
    patches = []

    """Cross-compile libnexa_cui.so for this arch after the Python install."""
    def build_arch(self, arch) -> None:
        super().build_arch(arch)

        env = self.get_env(arch)
        # build_native honors CC and NEXA_CFLAGS/NEXA_LDFLAGS; NDK clang needs
        # libm linked explicitly for the software rasterizer's math.
        env.setdefault("NEXA_LDFLAGS", "-lm")
        env["NEXA_PLATFORM"] = "headless"
        env["NEXA_WITH_APP"] = "0"
        env["NEXA_WITH_GL"] = "0"
        env["NEXA_WITH_SW"] = "1"
        env["NEXA_LTO"] = "1"

        build_script = (
            "import sys\n"
            "from pathlib import Path\n"
            "from nexa.build import build_native\n"
            "out = Path(sys.argv[1])\n"
            "build_native(\n"
            "    output_path=out,\n"
            "    backend='headless',\n"
            "    with_app=False,\n"
            "    with_gl=False,\n"
            "    with_sw=True,\n"
            "    text_shaping=True,\n"
            "    default_fonts=True,\n"
            "    lto=True,\n"
            ")\n"
            "print('nexa: rebuilt', out)\n"
        )

        site_packages: Path
        try:
            site_packages = Path(self.ctx.get_site_packages_dir(arch.arch))
        except TypeError:
            site_packages = Path(self.ctx.get_site_packages_dir())
        target = site_packages / "nexa" / "_native" / "libnexa_cui.so"
        target.parent.mkdir(parents=True, exist_ok=True)

        subprocess.run(
            [str(self.ctx.hostpython), "-c", build_script, str(target)],
            env=env,
            check=True,
        )


recipe = NexaUIRecipe()
