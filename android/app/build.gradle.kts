import org.gradle.api.GradleException
import org.gradle.api.tasks.Sync
import java.io.File

plugins {
    id("com.android.application")
}

fun requiredDirectory(propertyName: String, environmentName: String): File {
    val value = providers.gradleProperty(propertyName)
        .orElse(providers.environmentVariable(environmentName))
        .orNull
        ?.takeIf { it.isNotBlank() }
        ?: throw GradleException("Set $propertyName or $environmentName before building the Android app")
    val directory = file(value)
    if (!directory.isDirectory) {
        throw GradleException("$propertyName is not a directory: ${directory.absolutePath}")
    }
    return directory
}

val repositoryRoot = rootProject.projectDir.parentFile
val pythonPrefix = requiredDirectory("gameAndroidPythonPrefix", "GAME_ANDROID_PYTHON_PREFIX")
val dependencyPrefix = requiredDirectory("gameAndroidDependencyPrefix", "GAME_ANDROID_DEPENDENCY_PREFIX")
val sdlJavaDir = requiredDirectory("gameAndroidSdlJavaDir", "GAME_ANDROID_SDL_JAVA_DIR")

val pythonIncludeDir = File(pythonPrefix, "include").listFiles()
    ?.singleOrNull { it.isDirectory && it.name.startsWith("python3.") }
    ?: throw GradleException("Expected exactly one prefix/include/python3.* directory under ${pythonPrefix.absolutePath}")
val pythonLibrary = File(pythonPrefix, "lib/lib${pythonIncludeDir.name}.so")
    .takeIf { it.isFile }
    ?: throw GradleException("Missing lib${pythonIncludeDir.name}.so under ${pythonPrefix.absolutePath}/lib")
val pythonStdlibDir = File(pythonPrefix, "lib").listFiles()
    ?.singleOrNull { it.isDirectory && it.name.startsWith("python3.") }
    ?: throw GradleException("Expected exactly one Python standard-library directory under ${pythonPrefix.absolutePath}/lib")

val generatedAssetsDir = layout.buildDirectory.dir("generated/fallOfNouraajd/assets")
val generatedJniLibsDir = layout.buildDirectory.dir("generated/fallOfNouraajd/jniLibs")

val prepareRuntimeAssets by tasks.registering(Sync::class) {
    into(generatedAssetsDir)
    from(File(repositoryRoot, "res")) {
        into("runtime")
    }
    from(File(repositoryRoot, "quest_state.py")) {
        into("runtime")
    }
    from(pythonStdlibDir) {
        into("python/lib/${pythonStdlibDir.name}")
    }
}

val prepareNativeLibraries by tasks.registering(Sync::class) {
    into(generatedJniLibsDir.map { it.dir("arm64-v8a") })
    from(File(pythonPrefix, "lib")) {
        include("lib*_python.so", "libpython3.so")
    }
    from(File(dependencyPrefix, "lib")) {
        include("*.so")
        // CMake owns the linked interpreter, SDL3 libraries and the NDK C++ runtime.
        exclude("libpython*.so", "lib*_python.so")
        // The bundled CPython extensions need neither vcpkg's libb2 nor libmpdec.
        // SDL_image and FreeType link to libpng16.so directly, so omit the libpng.so alias.
        exclude("libb2.so", "libmpdec.so", "libpng.so")
        exclude("libSDL3.so", "libSDL3_image.so", "libSDL3_ttf.so", "libc++_shared.so")
    }
}

android {
    namespace = "com.lisu188.fallofnouraajd"
    compileSdk = 37
    ndkVersion = "29.0.14206865"

    defaultConfig {
        applicationId = "com.lisu188.fallofnouraajd"
        minSdk = 28
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"

        ndk {
            abiFilters += "arm64-v8a"
        }

        externalNativeBuild {
            cmake {
                arguments += listOf(
                    "-DANDROID_STL=c++_shared",
                    "-DGAME_ANDROID_PYTHON_INCLUDE_DIR=${pythonIncludeDir.absolutePath}",
                    "-DGAME_ANDROID_PYTHON_LIBRARY=${pythonLibrary.absolutePath}",
                    "-DGAME_ANDROID_DEPENDENCY_PREFIX=${dependencyPrefix.absolutePath}"
                )
            }
        }
    }

    externalNativeBuild {
        cmake {
            version = "3.31.5"
            path = File(repositoryRoot, "android/CMakeLists.txt")
        }
    }

    sourceSets.getByName("main") {
        java.srcDir(sdlJavaDir)
        assets.srcDir(generatedAssetsDir.get().asFile)
        jniLibs.srcDir(generatedJniLibsDir.get().asFile)
    }

    androidResources {
        ignoreAssetsPattern = "fall-of-nouraajd-dont-ignore-anything"
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

tasks.named("preBuild") {
    dependsOn(prepareRuntimeAssets)
    dependsOn(prepareNativeLibraries)
}
