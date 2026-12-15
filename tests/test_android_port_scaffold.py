import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


class AndroidPortScaffoldTest(unittest.TestCase):
    def test_android_native_host_embeds_existing_game_module(self):
        source = (ROOT / "src/platform/android/CAndroidMain.cpp").read_text(encoding="utf-8")
        self.assertIn('PyImport_AppendInittab("_game", &PyInit__game)', source)
        self.assertIn("CResourcesProvider::configurePlatformRoots(runtimeRoot.string(), writableRoot.string())", source)
        self.assertIn('std::getenv("TMPDIR")', source)
        self.assertIn('::setenv("TMPDIR", tempRoot.string().c_str(), 0)', source)
        self.assertIn("PyConfig_SetBytesString(&config, &config.home, pythonRoot.string().c_str())", source)
        self.assertIn("PyList_Insert(sysPath, 0, runtimePath.ptr())", source)
        self.assertIn('PyImport_ImportModule("game")', source)
        self.assertIn('PyObject_CallMethod(gameModule.ptr(), "new", nullptr)', source)
        self.assertIn('filesRoot / "runtime"', source)
        self.assertIn('filesRoot / "user"', source)
        self.assertIn('filesRoot / "python"', source)
        self.assertNotIn("module_search_paths_set", source)

    def test_android_cmake_builds_monolithic_sdl_main_without_duplicate_module_entry(self):
        cmake = (ROOT / "android/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("add_library(main SHARED ${GAME_ANDROID_SRC})", cmake)
        self.assertNotIn("src/core/CModuleEntry\\\\.cpp$", cmake)
        entry = (ROOT / "src/core/CModuleEntry.cpp").read_text(encoding="utf-8")
        self.assertEqual(1, entry.count("PYBIND11_MODULE(_game, m)"))
        self.assertIn("game_android_python", cmake)
        self.assertIn("pybind11::headers", cmake)
        self.assertIn("${SDL3_ANDROID_LIBS}", cmake)
        self.assertIn("SDL3::SDL3-shared", cmake)
        self.assertIn("SDL3_image::SDL3_image-shared", cmake)
        self.assertIn("SDL3_ttf::SDL3_ttf-shared", cmake)
        android_main = (ROOT / "src/platform/android/CAndroidMain.cpp").read_text(encoding="utf-8")
        self.assertIn("#include <SDL3/SDL_main.h>", android_main)

    def testAndroidCmakeFindsTargetPackagesOutsideTheSysroot(self):
        cmake = shutil.which("cmake")
        if cmake is None:
            self.skipTest("CMake is required for Android package-discovery regression")
        source = (ROOT / "android/CMakeLists.txt").read_text(encoding="utf-8")
        discovery = source[source.index("get_filename_component(") : source.index("add_library(simdjson_android")]
        with tempfile.TemporaryDirectory(prefix="nouraajd-android-packages-") as temporary:
            project = Path(temporary)
            prefix = project / "target dependencies"
            sysroot = project / "sysroot"
            host_prefix = project / "host"
            sysroot.mkdir()
            python_include = prefix / "include/python3.14"
            python_include.mkdir(parents=True)
            python_library = prefix / "lib/libpython3.14.so"
            python_library.parent.mkdir()
            python_library.touch()
            packages = {
                "pybind11": ("pybind11::headers",),
                "SDL3": ("SDL3::SDL3-shared",),
                "SDL3_image": ("SDL3_image::SDL3_image-shared",),
                "SDL3_ttf": ("SDL3_ttf::SDL3_ttf-shared",),
            }
            for package, targets in packages.items():
                package_dir = prefix / "share" / package
                package_dir.mkdir(parents=True)
                (package_dir / f"{package}Config.cmake").write_text(
                    "".join(f"add_library({target} INTERFACE IMPORTED)\n" for target in targets), encoding="utf-8"
                )
                (package_dir / f"{package}ConfigVersion.cmake").write_text(
                    "set(PACKAGE_VERSION 3.4.18)\nset(PACKAGE_VERSION_COMPATIBLE TRUE)\n",
                    encoding="utf-8",
                )
            host_package = host_prefix / "share/HostOnly"
            host_package.mkdir(parents=True)
            (host_package / "HostOnlyConfig.cmake").write_text("set(HostOnly_FOUND TRUE)\n", encoding="utf-8")
            (project / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.20)\n"
                "project(android_package_lookup LANGUAGES NONE)\n"
                f'set(CMAKE_FIND_ROOT_PATH "{sysroot.as_posix()}")\n'
                f'set(CMAKE_PREFIX_PATH "{prefix.as_posix()}")\n'
                f'set(CMAKE_SYSTEM_PREFIX_PATH "{host_prefix.as_posix()}")\n'
                "set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)\n"
                "set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)\n"
                "set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)\n"
                "set(CMAKE_FIND_USE_CMAKE_ENVIRONMENT_PATH FALSE)\n"
                "set(CMAKE_FIND_USE_PACKAGE_REGISTRY FALSE)\n"
                "set(CMAKE_FIND_USE_SYSTEM_PACKAGE_REGISTRY FALSE)\n"
                f'set(GAME_ANDROID_DEPENDENCY_PREFIX "{prefix.as_posix()}" CACHE PATH "Fixture prefix")\n'
                f'set(GAME_ANDROID_PYTHON_INCLUDE_DIR "{python_include.as_posix()}" CACHE PATH "Fixture headers")\n'
                f'set(GAME_ANDROID_PYTHON_LIBRARY "{python_library.as_posix()}" CACHE FILEPATH "Fixture library")\n'
                + discovery
                + "\nget_target_property(imports game_android_python IMPORTED_CONFIGURATIONS)\n"
                'if (NOT "RELEASE" IN_LIST imports)\n'
                'message(FATAL_ERROR "The Python runtime must declare its Release import")\nendif ()\n'
                "get_target_property(release_path game_android_python IMPORTED_LOCATION_RELEASE)\n"
                "if (NOT release_path STREQUAL GAME_ANDROID_PYTHON_LIBRARY)\n"
                'message(FATAL_ERROR "Release does not use the selected Python library")\nendif ()\n'
                'file(GENERATE OUTPUT "${CMAKE_BINARY_DIR}/python-$<CONFIG>.txt" '
                'CONTENT "$<TARGET_FILE:game_android_python>")\n'
                + "".join(
                    f'if (NOT TARGET {target})\nmessage(FATAL_ERROR "Missing target package: {target}")\nendif ()\n'
                    for targets in packages.values()
                    for target in targets
                )
                + f'if (NOT "{sysroot.as_posix()}" IN_LIST CMAKE_FIND_ROOT_PATH)\n'
                'message(FATAL_ERROR "Original sysroot was discarded")\nendif ()\n'
                "foreach (kind PACKAGE LIBRARY INCLUDE)\n"
                'if (NOT CMAKE_FIND_ROOT_PATH_MODE_${kind} STREQUAL "ONLY")\n'
                'message(FATAL_ERROR "Host lookup was enabled for ${kind}")\nendif ()\nendforeach ()\n'
                "find_package(HostOnly CONFIG QUIET)\n"
                'if (HostOnly_FOUND)\nmessage(FATAL_ERROR "Host-only package escaped target isolation")\nendif ()\n'
                'message(STATUS "Android target packages resolved without host fallback")\n',
                encoding="utf-8",
            )
            build = project / "build"
            configurations = ("Debug", "Release", "RelWithDebInfo", "MinSizeRel")
            for config in configurations:
                with self.subTest(config=config):
                    resolved = build / f"python-{config}.txt"
                    # Multi-config generators write all four results in the first configure.
                    if not resolved.is_file():
                        completed = subprocess.run(
                            [
                                cmake,
                                "-S",
                                str(project),
                                "-B",
                                str(build),
                                f"-DCMAKE_BUILD_TYPE={config}",
                                f"-DCMAKE_CONFIGURATION_TYPES={';'.join(configurations)}",
                            ],
                            capture_output=True,
                            text=True,
                            timeout=60,
                        )
                        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
                        self.assertIn("Android target packages resolved without host fallback", completed.stdout)
                    self.assertEqual(python_library, Path(resolved.read_text(encoding="utf-8")))

    def testAndroidCmakeRequiresTheGameCxx26Standard(self):
        source = (ROOT / "android/CMakeLists.txt").read_text(encoding="utf-8")
        standard = re.search(r"target_compile_features\(main\s+PRIVATE\s+cxx_std_(\d+)\)", source)
        self.assertIsNotNone(standard, "The game must explicitly select its C++ standard")
        self.assertEqual("26", standard.group(1), "Android must accept the C++26 syntax used by game headers")
        self.assertIn("CXX_STANDARD_REQUIRED ON", source)
        self.assertIn("CXX_EXTENSIONS OFF", source)

    def testAndroidGradlePinsCmakeWithCxx26Support(self):
        gradle = (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
        versions = re.findall(r'^\s*version\s*=\s*"([0-9.]+)"', gradle, re.MULTILINE)
        self.assertEqual(1, len(versions), "Pin Gradles native CMake instead of its pre-C++26 default")
        version = versions[0]
        self.assertGreaterEqual(tuple(map(int, version.split("."))), (3, 30))
        cmake = (ROOT / "android/CMakeLists.txt").read_text(encoding="utf-8")
        required = re.search(r"cmake_minimum_required\(VERSION ([0-9.]+)\)", cmake)
        self.assertIsNotNone(required)
        self.assertGreaterEqual(tuple(map(int, required.group(1).split("."))), (3, 30))
        for workflow in ("android.yml", "release.yml"):
            source = (ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8")
            self.assertIn(f"${{ANDROID_HOME}}/cmake/{version}", source)

    def testAndroidToolchainProbePrecedesDependencyBuilds(self):
        for name in ("android.yml", "release.yml"):
            with self.subTest(workflow=name):
                source = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
                self.assertLess(
                    source.index("bash android/check-toolchain.sh"),
                    source.index("sudo apt-get update", source.index("Verify preinstalled Android toolchain")),
                )
                self.assertLess(
                    source.index("bash android/check-toolchain.sh"), source.index("bash android/bootstrap-deps.sh")
                )

    def testAndroidNativeToolchainProbeExecutesMoveOwnedCallbacks(self):
        if not (ROOT / "vstd/vtask.h").is_file():
            self.skipTest("The vstd submodule is required for the native Android callback probe")
        features = """
            #include <coroutine>
            #include <expected>
            #include <type_traits>
            #if __cplusplus <= 202302L
            #error C++26 is required
            #endif
            template <typename... Types> using SelectedType = Types...[1];
            static_assert(std::is_same_v<SelectedType<int, long>, long>);
            void unsafe() = delete("compile probe");
            int main() { std::expected<int, int> result = 7; return *result - 7; }
        """
        candidates = (
            os.environ.get("CXX", ""),
            "g++-15",
            "g++-16",
            "clang++-21",
            "clang++-22",
            "clang++",
            "g++",
            "c++",
        )
        compiler = None
        checked = set()
        for candidate in candidates:
            executable = shutil.which(candidate) if candidate else None
            if executable is None or executable in checked:
                continue
            checked.add(executable)
            supported = subprocess.run(
                [executable, "-std=c++26", "-pedantic-errors", "-fsyntax-only", "-x", "c++", "-"],
                input=features,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if supported.returncode == 0:
                compiler = executable
                break
        if compiler is None:
            self.skipTest("A host compiler with C++26 pack indexing, deletion reasons, and expected is required")
        with tempfile.TemporaryDirectory(prefix="nouraajd-android-callbacks-") as temporary:
            binary = Path(temporary) / ("toolchain.exe" if os.name == "nt" else "toolchain")
            for mode in ("automatic", "portable"):
                with self.subTest(mode=mode):
                    command = [compiler, "-std=c++26", "-pedantic-errors", "-pthread", "-I", str(ROOT / "vstd")]
                    if mode == "portable":
                        command.append("-DVSTD_FORCE_PORTABLE_MOVE_ONLY_FUNCTION")
                    compiled = subprocess.run(
                        command + [str(ROOT / "android/tests/toolchain.cpp"), "-o", str(binary)],
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                    self.assertEqual(0, compiled.returncode, compiled.stdout + compiled.stderr)
                    completed = subprocess.run([str(binary)], capture_output=True, text=True, timeout=15)
                    self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)

    def test_gradle_stages_game_and_cpython_payloads(self):
        gradle = (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
        self.assertIn('File(repositoryRoot, "res")', gradle)
        self.assertIn('File(repositoryRoot, "quest_state.py")', gradle)
        self.assertIn('into("python/lib/${pythonStdlibDir.name}")', gradle)
        self.assertIn('include("lib*_python.so", "libpython3.so")', gradle)
        self.assertIn('exclude("libpython*.so", "lib*_python.so")', gradle)
        self.assertIn('"-DANDROID_STL=c++_shared"', gradle)
        self.assertIn('from(File(dependencyPrefix, "lib"))', gradle)
        self.assertIn('include("*.so")', gradle)
        self.assertIn('exclude("libb2.so", "libmpdec.so", "libpng.so")', gradle)
        self.assertIn('ignoreAssetsPattern = "fall-of-nouraajd-dont-ignore-anything"', gradle)
        self.assertIn('File(repositoryRoot, "android/CMakeLists.txt")', gradle)
        self.assertIn('abiFilters += "arm64-v8a"', gradle)
        self.assertIn("minSdk = 28", gradle)
        self.assertIn('"-DGAME_ANDROID_DEPENDENCY_PREFIX=${dependencyPrefix.absolutePath}"', gradle)

    def testGradleSelectsTheLibraryMatchingPythonHeaders(self):
        gradle = shutil.which("gradle")
        if gradle is None and os.environ.get("GRADLE_HOME"):
            executable = "gradle.bat" if os.name == "nt" else "gradle"
            candidate = Path(os.environ["GRADLE_HOME"]) / "bin" / executable
            if candidate.is_file():
                gradle = str(candidate)
        if gradle is None:
            self.skipTest("Gradle is required to execute the Android Kotlin selector regression")

        source = (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
        start = source.index("val pythonIncludeDir =")
        end = source.index("val generatedAssetsDir =", start)
        selector = source[start:end]
        staging_start = source.index("val prepareRuntimeAssets by", end)
        android_start = source.index("\nandroid {", staging_start)
        generated_directories = source[end:staging_start]
        staging_tasks = source[staging_start:android_start]
        source_arguments = dict(re.findall(r"^\s*(assets|jniLibs)\.srcDir\((.+)\)\s*$", source, re.MULTILINE))
        self.assertEqual({"assets", "jniLibs"}, set(source_arguments))
        staging_dependencies = source[source.index('tasks.named("preBuild")') :]
        with tempfile.TemporaryDirectory(prefix="nouraajd-python-selector-") as temporary:
            project = Path(temporary)
            for name, version in (
                ("official", "3.14"),
                ("alternate", "3.15"),
                ("missing", "3.14"),
                ("directory", "3.14"),
            ):
                prefix = project / name
                (prefix / "include" / f"python{version}").mkdir(parents=True)
                (prefix / "lib" / f"python{version}").mkdir(parents=True)
                (prefix / "lib" / "libpython3.so").touch()
                (prefix / "lib" / "libpython3.13.so").touch()
                if name in ("official", "alternate"):
                    (prefix / "lib" / f"libpython{version}.so").touch()
                elif name == "directory":
                    (prefix / "lib" / f"libpython{version}.so").mkdir()
            dependency_libs = project / "dependencies/lib"
            dependency_libs.mkdir(parents=True)
            (dependency_libs / "libpython3.14.so").write_text("vcpkg Python runtime", encoding="utf-8")
            (dependency_libs / "libpython3.15.so").touch()
            (dependency_libs / "libcrypto_python.so").write_text("vcpkg Python support", encoding="utf-8")
            (dependency_libs / "libc++_shared.so").touch()
            for name in ("libb2.so", "libmpdec.so", "libpng.so"):
                (dependency_libs / name).touch()
            for name in ("libSDL3.so", "libSDL3_image.so", "libSDL3_ttf.so"):
                (dependency_libs / name).write_text(f"release {name}", encoding="utf-8")
            preserved_libraries = {
                "libpng16.so": "image dependency",
                "libfreetype.so": "font dependency",
                "libSDL3_mixer.so": "other runtime dependency",
            }
            for name, content in preserved_libraries.items():
                (dependency_libs / name).write_text(content, encoding="utf-8")
            (project / "official/lib/libcrypto_python.so").write_text("Python extension dependency", encoding="utf-8")
            (project / "official/lib/libpython3.14.so").write_text("Python runtime", encoding="utf-8")
            (project / "settings.gradle.kts").write_text(
                'rootProject.name = "python-library-selector-regression"\n', encoding="utf-8"
            )
            (project / "build.gradle.kts").write_text(
                "import java.io.File\n"
                "import org.gradle.api.GradleException\n"
                "import org.gradle.api.tasks.Sync\n"
                "fun selectPythonLibrary(pythonPrefix: File): File {\n"
                + selector
                + "return pythonLibrary\n}\n"
                + generated_directories
                + 'val repositoryRoot = file("repository")\n'
                'val pythonPrefix = file("official")\n'
                "val pythonLibrary = selectPythonLibrary(pythonPrefix)\n"
                'val dependencyPrefix = file("dependencies")\n'
                'val pythonStdlibDir = file("official/lib/python3.14")\n'
                + staging_tasks
                + 'tasks.register("preBuild")\n'
                + staging_dependencies
                + "\n"
                'tasks.register("verifyPythonLibrarySelection") {\n'
                '    dependsOn("preBuild")\n'
                "    doLast {\n"
                '        check(selectPythonLibrary(file("official")) == file("official/lib/libpython3.14.so"))\n'
                '        check(selectPythonLibrary(file("alternate")) == file("alternate/lib/libpython3.15.so"))\n'
                '        for (name in listOf("missing", "directory")) {\n'
                "            val error = runCatching { selectPythonLibrary(file(name)) }.exceptionOrNull()\n"
                '            check(error is GradleException) { "Expected a missing-library error for $name" }\n'
                "        }\n"
                + f'        val assetsSource: Any = {source_arguments["assets"]}\n'
                + f'        val nativeSource: Any = {source_arguments["jniLibs"]}\n'
                + '        check(assetsSource is File) { "assets.srcDir requires a concrete File" }\n'
                '        check(nativeSource is File) { "jniLibs.srcDir requires a concrete File" }\n'
                "        check(assetsSource == generatedAssetsDir.get().asFile)\n"
                "        check(nativeSource == generatedJniLibsDir.get().asFile)\n"
                '        val preBuild = tasks.getByName("preBuild")\n'
                "        val dependencies = preBuild.taskDependencies.getDependencies(preBuild)\n"
                "        check(dependencies.contains(prepareRuntimeAssets.get()))\n"
                "        check(dependencies.contains(prepareNativeLibraries.get()))\n"
                "        check(prepareRuntimeAssets.get().destinationDir == assetsSource)\n"
                '        check(prepareNativeLibraries.get().destinationDir == File(nativeSource, "arm64-v8a"))\n'
                '        val staged = File(nativeSource, "arm64-v8a")\n'
                '        for (name in listOf("libSDL3.so", "libSDL3_image.so", "libSDL3_ttf.so", "libc++_shared.so", "libpython3.14.so", "libpython3.13.so", "libpython3.15.so")) {\n'
                '            check(!File(staged, name).exists()) { "Unexpected staged library $name" }\n'
                "        }\n"
                '        for (name in listOf("libb2.so", "libmpdec.so", "libpng.so")) {\n'
                '            check(!File(staged, name).exists()) { "Unexpected unused library or alias $name" }\n'
                "        }\n"
                '        for (name in listOf("libpng16.so", "libfreetype.so", "libSDL3_mixer.so")) {\n'
                '            check(File(staged, name).readBytes().contentEquals(File(dependencyPrefix, "lib/$name").readBytes()))\n'
                "        }\n"
                '        for (name in listOf("libpython3.so", "libcrypto_python.so")) {\n'
                '            check(File(staged, name).readBytes().contentEquals(File(pythonPrefix, "lib/$name").readBytes()))\n'
                "        }\n"
                '        println("Python library selection regression passed")\n'
                "    }\n}\n",
                encoding="utf-8",
            )
            completed = subprocess.run(
                [gradle, "--offline", "--no-daemon", "--console=plain", "verifyPythonLibrarySelection"],
                cwd=project,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
            self.assertIn("Python library selection regression passed", completed.stdout)

    def testAndroidNdkPinsMatchAcrossBuildEntrypoints(self):
        bootstrap = (ROOT / "android/bootstrap-deps.sh").read_text(encoding="utf-8")
        required = re.search(r'^ANDROID_NDK_VERSION="([0-9.]+)"$', bootstrap, re.MULTILINE)
        self.assertIsNotNone(required, "Bootstrap must declare its required Android NDK revision")
        version = required.group(1)
        gradle = (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
        self.assertIn(f'ndkVersion = "{version}"', gradle)
        for workflow in ("android.yml", "release.yml"):
            with self.subTest(workflow=workflow):
                source = (ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8")
                selected_versions = re.findall(r"ANDROID_HOME\}/ndk/([0-9.]+)", source)
                self.assertTrue(selected_versions, "Workflow must select the bootstrap NDK")
                self.assertEqual({version}, set(selected_versions))

    def testAndroidBootstrapChecksNdkBeforeDownloadsOrDependencyBuilds(self):
        if os.name != "posix":
            self.skipTest("Android bootstrap guard uses POSIX shell tooling")
        for command in ("bash", "awk", "find", "sed", "sha256sum", "tar"):
            if shutil.which(command) is None:
                self.skipTest(f"Android bootstrap guard requires {command}")
        gradle = (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
        version = re.search(r'ndkVersion\s*=\s*"([0-9.]+)"', gradle).group(1)
        bootstrap = (ROOT / "android/bootstrap-deps.sh").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="nouraajd-ndk-guard-") as temporary:
            project = Path(temporary)
            script = project / "android/bootstrap-deps.sh"
            script.parent.mkdir()
            script.write_text(bootstrap, encoding="utf-8")
            fake_bin = project / "bin"
            fake_bin.mkdir()
            for command in ("curl", "git"):
                executable = fake_bin / command
                executable.write_text(
                    '#!/bin/sh\nprintf "%s\\n" "$0" >> "$GAME_TEST_DOWNLOAD_LOG"\nexit 97\n', encoding="utf-8"
                )
                executable.chmod(0o755)
            for case, revision in (("old", "28.2.13676358"), ("missing", None), ("matching", version)):
                with self.subTest(case=case):
                    ndk = project / case
                    ndk.mkdir()
                    if revision is not None:
                        (ndk / "source.properties").write_text(f"Pkg.Revision = {revision}\n", encoding="utf-8")
                    dependencies = project / f"dependencies-{case}"
                    download_log = project / f"downloads-{case}.log"
                    environment = os.environ | {
                        "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"],
                        "ANDROID_NDK_HOME": str(ndk),
                        "GAME_ANDROID_DEPS_DIR": str(dependencies),
                        "GAME_TEST_DOWNLOAD_LOG": str(download_log),
                    }
                    completed = subprocess.run(
                        [shutil.which("bash"), str(script)],
                        cwd=project,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    if case == "matching":
                        self.assertEqual(97, completed.returncode, completed.stdout + completed.stderr)
                        self.assertTrue(dependencies.is_dir())
                        self.assertIn("curl", download_log.read_text(encoding="utf-8"))
                    else:
                        self.assertEqual(3, completed.returncode, completed.stdout + completed.stderr)
                        self.assertIn("Android NDK", completed.stderr)
                        self.assertFalse(dependencies.exists(), "Reject incompatible NDK before dependency setup")
                        self.assertFalse(download_log.exists(), "Reject incompatible NDK before network access")

    def testAndroidBootstrapChecksOutTheManifestBaseline(self):
        if os.name != "posix" or shutil.which("bash") is None or shutil.which("git") is None:
            self.skipTest("Android registry checkout requires POSIX shell and Git")
        bootstrap = (ROOT / "android/bootstrap-deps.sh").read_text(encoding="utf-8")
        checkout = bootstrap[bootstrap.index('\nVCPKG_ROOT="') : bootstrap.index('\nif [[ ! -x "${VCPKG_ROOT}/vcpkg"')]
        with tempfile.TemporaryDirectory(prefix="nouraajd-android-registry-") as temporary:
            project = Path(temporary)
            registry = project / "registry"

            def git(*arguments):
                return subprocess.run(
                    ["git", "-C", str(registry), *arguments],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=10,
                ).stdout.strip()

            registry.mkdir()
            git("init")
            git("config", "user.name", "Registry fixture")
            git("config", "user.email", "registry@example.invalid")
            versions = registry / "versions/baseline.json"
            versions.parent.mkdir()
            versions.write_text('{"default":{"pybind11":{"baseline":"3.0.1"}}}\n', encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "Original registry")
            original = git("rev-parse", "HEAD")
            git("tag", "-a", "2026.05.25", "-m", "Fallback registry")
            versions.write_text('{"default":{"pybind11":{"baseline":"3.1.0"}}}\n', encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "Manifest registry")
            baseline = git("rev-parse", "HEAD")
            environment = os.environ | {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.{registry.as_uri()}.insteadOf",
                "GIT_CONFIG_VALUE_0": "https://github.com/microsoft/vcpkg.git",
                "GIT_ALLOW_PROTOCOL": "file",
            }
            environment.pop("GAME_ANDROID_VCPKG_REF", None)
            for name, manifest_baseline, override, expected in (
                ("baseline", baseline, None, baseline),
                ("fallback", None, None, original),
                ("override", baseline, "2026.05.25", original),
            ):
                with self.subTest(case=name):
                    case = project / name
                    case.mkdir()
                    manifest = {"builtin-baseline": manifest_baseline} if manifest_baseline else {}
                    (case / "vcpkg.json").write_text(json.dumps(manifest), encoding="utf-8")
                    selected_environment = environment | {"REPO_ROOT": str(case), "DEPS_ROOT": str(case / "deps")}
                    if override:
                        selected_environment["GAME_ANDROID_VCPKG_REF"] = override
                    script = (
                        'set -euo pipefail\nVCPKG_REF="${GAME_ANDROID_VCPKG_REF:-2026.05.25}"\n'
                        + checkout
                        + '\ngit -C "${VCPKG_ROOT}" rev-parse HEAD\n'
                    )
                    for attempt in range(2):
                        completed = subprocess.run(
                            ["bash", "-c", script],
                            env=selected_environment,
                            capture_output=True,
                            text=True,
                            timeout=15,
                        )
                        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
                        self.assertEqual(expected, completed.stdout.splitlines()[-1], f"{name} attempt {attempt}")
                        selected = case / "deps/vcpkg/versions/baseline.json"
                        expected_version = "3.1.0" if expected == baseline else "3.0.1"
                        self.assertEqual(
                            expected_version, json.loads(selected.read_text())["default"]["pybind11"]["baseline"]
                        )
            mismatch = project / "baseline/deps/vcpkg"
            selected_environment = environment | {
                "REPO_ROOT": str(project / "baseline"),
                "DEPS_ROOT": str(project / "baseline/deps"),
            }
            subprocess.run(
                ["git", "-C", str(mismatch), "fetch", "--depth", "1", "origin", "2026.05.25"],
                env=selected_environment,
                capture_output=True,
                check=True,
                timeout=10,
            )
            subprocess.run(
                ["git", "-C", str(mismatch), "checkout", "--detach", "FETCH_HEAD"],
                capture_output=True,
                check=True,
                timeout=10,
            )
            completed = subprocess.run(
                ["bash", "-c", script],
                env=selected_environment,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(7, completed.returncode, completed.stdout + completed.stderr)
            self.assertIn("Existing", completed.stderr)

    def test_dependency_bootstrap_pins_python_and_dynamic_sdl(self):
        bootstrap = (ROOT / "android/bootstrap-deps.sh").read_text(encoding="utf-8")
        triplet = (ROOT / "android/triplets/arm64-android-dynamic.cmake").read_text(encoding="utf-8")
        self.assertIn('PYTHON_VERSION="${GAME_ANDROID_PYTHON_VERSION:-3.14.7}"', bootstrap)
        self.assertIn("6d50cc3aa66e414a439594089bcdfb5f1264358155c70c1f00471c24cfb477fb", bootstrap)
        self.assertIn('VCPKG_REF="${GAME_ANDROID_VCPKG_REF:-2026.05.25}"', bootstrap)
        self.assertIn('VCPKG_TRIPLET="arm64-android-dynamic"', bootstrap)
        self.assertIn('--overlay-triplets="${SCRIPT_DIR}/triplets"', bootstrap)
        self.assertIn('--x-manifest-root="${REPO_ROOT}"', bootstrap)
        self.assertNotIn('"pybind11:${VCPKG_TRIPLET}"', bootstrap)
        for dependency in (
            "boost-algorithm",
            "boost-filesystem",
            "boost-pool",
            "pybind11",
            "sdl3",
            "sdl3-image",
            "sdl3-ttf",
        ):
            self.assertIn(dependency, bootstrap)
        self.assertIn("lib/libSDL3.so", bootstrap)
        self.assertIn("set(VCPKG_LIBRARY_LINKAGE dynamic)", triplet)
        self.assertIn("set(VCPKG_CMAKE_SYSTEM_NAME Android)", triplet)
        self.assertIn("set(VCPKG_CMAKE_SYSTEM_VERSION 28)", triplet)
        self.assertIn("set(VCPKG_CMAKE_CONFIGURE_OPTIONS -DANDROID_ABI=arm64-v8a)", triplet)

    def test_manifest_launches_sdl_activity_in_landscape(self):
        root = ET.parse(ROOT / "android/app/src/main/AndroidManifest.xml").getroot()
        application = root.find("application")
        self.assertIsNotNone(application)
        activities = application.findall("activity")
        self.assertEqual(1, len(activities))
        activity = activities[0]
        self.assertEqual(".FallOfNouraajdActivity", activity.attrib[ANDROID_NS + "name"])
        self.assertEqual("landscape", activity.attrib[ANDROID_NS + "screenOrientation"])
        self.assertEqual("true", activity.attrib[ANDROID_NS + "exported"])

    def test_android_registers_gameplay_types_without_dynamic_plugins(self):
        loader = (ROOT / "src/core/CLoader.cpp").read_text(encoding="utf-8")
        registrar = (ROOT / "src/core/CGameplayTypeRegistration.cpp").read_text(encoding="utf-8")
        build = (ROOT / "android/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("type_registration::registerGameplayTypes(game)", loader)
        self.assertIn("FN_GAMEPLAY_TYPES(FN_TYPE, FN_WRAPPED)", registrar)
        self.assertIn("file(GLOB_RECURSE GAME_ANDROID_SRC CONFIGURE_DEPENDS", build)
        self.assertFalse((ROOT / "src/plugin/CNativePluginRuntime.cpp").exists())

    def test_platform_resource_roots_are_explicit_and_reversible(self):
        header = (ROOT / "src/core/CProvider.h").read_text(encoding="utf-8")
        source = (ROOT / "src/core/CPlatformResources.cpp").read_text(encoding="utf-8")
        self.assertIn("configurePlatformRoots", header)
        self.assertIn("clearPlatformRoots", header)
        self.assertIn("searchPath.push_front(*packaged)", source)
        self.assertIn("searchPath.push_front(*writable)", source)
        self.assertLess(
            source.index("searchPath.push_front(*packaged)"), source.index("searchPath.push_front(*writable)")
        )


if __name__ == "__main__":
    unittest.main()
