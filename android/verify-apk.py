import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

ABI = "arm64-v8a"
REQUIRED = {"libmain.so", "libSDL3.so", "libSDL3_image.so", "libSDL3_ttf.so", "libc++_shared.so"}
PYTHON_LIBRARY = re.compile(r"libpython3\.\d+\.so")


def inspect_elf(readelf, path):
    result = subprocess.run([str(readelf), "-h", "-d", str(path)], check=True,
                            capture_output=True, text=True, timeout=60)
    output = result.stdout
    if not (re.search(r"^\s*Class:\s+ELF64\b", output, re.M)
            and re.search(r"^\s*Machine:\s+AArch64\b", output, re.M)
            and re.search(r"^\s*Type:\s+DYN\b", output, re.M)):
        raise ValueError("expected an AArch64 ELF64 shared object")
    needed = set(re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", output))
    sonames = re.findall(r"\(SONAME\).*?\[([^\]]+)\]", output)
    return needed, sonames[0] if sonames else None


def verify_apk(apk, readelf, system_libraries):
    errors = []
    with zipfile.ZipFile(apk) as archive, tempfile.TemporaryDirectory() as temporary:
        entries = [info for info in archive.infolist() if not info.is_dir()]
        native = [
            info
            for info in entries
            if info.filename.startswith("lib/")
            or (info.filename.startswith("assets/") and info.filename.endswith(".so"))
        ]
        counts = collections.Counter(info.filename for info in native)
        errors.extend(f"duplicate APK entry: {name}" for name, count in counts.items() if count > 1)
        packaged = set()
        for info in native:
            path = PurePosixPath(info.filename)
            if path.parts[0] == "lib":
                if len(path.parts) != 3 or path.parts[1] != ABI or path.suffix != ".so":
                    errors.append(f"unexpected JNI path: {info.filename}")
                else:
                    packaged.add(path.name)
        errors.extend(f"missing JNI library: {name}" for name in sorted(REQUIRED - packaged))
        interpreters = sorted(name for name in packaged if PYTHON_LIBRARY.fullmatch(name))
        if len(interpreters) != 1:
            errors.append(f"expected exactly one CPython interpreter, found {interpreters}")
        errors.extend(f"legacy SDL2 library: {name}" for name in sorted(packaged) if name.startswith("libSDL2"))
        soname_owners = {}
        for index, info in enumerate(native):
            name = PurePosixPath(info.filename).name
            if not name.endswith(".so"):
                continue
            extracted = Path(temporary) / f"{index}.so"
            try:
                with archive.open(info) as source, extracted.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
                needed, soname = inspect_elf(readelf, extracted)
                if info.filename.startswith(f"lib/{ABI}/") and soname:
                    if soname != name:
                        errors.append(f"{info.filename}: SONAME {soname} differs from filename")
                    previous = soname_owners.setdefault(soname, info.filename)
                    if previous != info.filename:
                        errors.append(f"duplicate SONAME {soname}: {previous}, {info.filename}")
                for dependency in sorted(needed - packaged - system_libraries):
                    errors.append(f"{info.filename}: missing DT_NEEDED {dependency}")
                print(f"{info.filename}: {', '.join(sorted(needed)) or '(no DT_NEEDED)'}")
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                errors.append(f"{info.filename}: {error}")
            finally:
                extracted.unlink(missing_ok=True)
    if errors:
        raise ValueError("APK verification failed:\n" + "\n".join(errors))
    print(f"Verified {len(native)} native objects; {len(packaged)} JNI libraries for {ABI}.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("apk", type=Path)
    parser.add_argument("--ndk", type=Path, default=os.environ.get("ANDROID_NDK_HOME"))
    parser.add_argument("--min-api", type=int, default=28)
    args = parser.parse_args()
    if args.ndk is None:
        parser.error("set ANDROID_NDK_HOME or pass --ndk")
    readelf = list((args.ndk / "toolchains/llvm/prebuilt").glob("*/bin/llvm-readelf"))
    if len(readelf) != 1:
        parser.error(f"expected one NDK llvm-readelf, found {readelf}")
    try:
        metadata = json.loads((args.ndk / "meta/system_libs.json").read_text())
        system_libraries = {name for name, api in metadata.items() if int(api) <= args.min_api}
        verify_apk(args.apk, readelf[0], system_libraries)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
