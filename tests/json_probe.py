# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import subprocess
import unittest
from functools import cache
from pathlib import Path


@cache
def jsonCompiler(*, native=False):
    if os.name != "posix":
        raise unittest.SkipTest("The JSON probe requires a POSIX C++ compiler")
    source = b'void unused() = delete("C++26");' if native else b""
    for name in (os.environ.get("CXX"), "g++-15", "g++-16", "clang++", "clang++-20", "c++"):
        if name and (compiler := shutil.which(name)):
            command = [compiler, "-std=c++26", "-I" + str(Path(__file__).resolve().parents[1] / "src")]
            probe = subprocess.run(
                [*command, "-fsyntax-only", "-x", "c++", "-"], input=source, capture_output=True, timeout=15
            )
            if probe.returncode == 0:
                return command
    raise unittest.SkipTest("No compiler supports the required C++26 syntax for the JSON probe")


def checkJsonSyntax(test, source):
    result = subprocess.run(
        [*jsonCompiler(), "-fsyntax-only", "-x", "c++", "-"], input=source, text=True, capture_output=True, timeout=30
    )
    test.assertEqual(0, result.returncode, result.stderr)
