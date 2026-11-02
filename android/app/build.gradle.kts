plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

// Settings are shared with the Python app: read them from the project's root .env file.
val rootEnv: Map<String, String> = rootProject.file("../.env").takeIf { it.exists() }?.readLines()
    ?.map { it.trim() }
    ?.filter { it.isNotEmpty() && !it.startsWith("#") && "=" in it }
    ?.associate { it.substringBefore("=").trim() to it.substringAfter("=").trim() }
    ?: emptyMap()

fun env(name: String, default: String = ""): String = rootEnv[name] ?: default

android {
    namespace = "com.example.spotifyrj"
    // Station jingles (made by jingle.py --use) are shared with the PC: audio/jingles/ -> assets/jingles/.
    sourceSets["main"].assets.srcDir("../../audio")
    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId = "com.example.spotifyrj"
        minSdk = 26
        targetSdk = 37
        versionCode = 1
        versionName = "1.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"

        buildConfigField("String", "SPOTIFY_CLIENT_ID", "\"${env("SPOTIFY_CLIENT_ID")}\"")
        buildConfigField("String", "SPOTIFY_REDIRECT_URI", "\"${env("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback")}\"")
        // Personal build only: the API key is compiled into the app, so don't share the APK.
        buildConfigField("String", "ANTHROPIC_API_KEY", "\"${env("ANTHROPIC_API_KEY")}\"")
        buildConfigField("String", "RJ_MODEL", "\"${env("RJ_MODEL", "claude-opus-5-5")}\"")
        // Hosts: which one starts selected, and each one's voice speed (Settings default) and pitch.
        buildConfigField("String", "RJ_HOST", "\"${env("RJ_HOST", "rock")}\"")
        buildConfigField("float", "RJ_ROCK_VOICE_SPEED", "${env("RJ_ROCK_VOICE_SPEED", "1.2")}f")
        buildConfigField("float", "RJ_ROCK_VOICE_PITCH", "${env("RJ_ROCK_VOICE_PITCH", "1.0")}f")
        buildConfigField("float", "RJ_POP_VOICE_SPEED", "${env("RJ_POP_VOICE_SPEED", "1.08")}f")
        buildConfigField("float", "RJ_POP_VOICE_PITCH", "${env("RJ_POP_VOICE_PITCH", "1.04")}f")
        buildConfigField("float", "RJ_HIPHOP_VOICE_SPEED", "${env("RJ_HIPHOP_VOICE_SPEED", "1.12")}f")
        buildConfigField("float", "RJ_HIPHOP_VOICE_PITCH", "${env("RJ_HIPHOP_VOICE_PITCH", "0.90")}f")
        // Normal-link transition timing, shared with phase3.py (defaults for the Settings screen).
        buildConfigField("float", "RJ_TALK_OVER_SECONDS", "${env("RJ_TALK_OVER_SECONDS", "11")}f")
        buildConfigField("float", "RJ_OVERLAP_SECONDS", "${env("RJ_OVERLAP_SECONDS", "5")}f")

        // sherpa-onnx ships native libraries for 4 CPU types; the phone only needs 64-bit ARM.
        ndk { abiFilters += "arm64-v8a" }
    }

    buildTypes {
        release {
            optimization {
                enable = true
                packageScope = setOf("androidx.**", "kotlin.**", "kotlinx.**")
            }
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.browser)
    implementation(libs.anthropic.java)
    // sherpa-onnx 1.13.8 (on-device Kokoro TTS), from github.com/k2-fsa/sherpa-onnx/releases
    implementation(files("libs/sherpa-onnx-1.13.8.aar"))
    testImplementation(libs.junit)
    testImplementation(libs.org.json) // Android's org.json is only a stub in JVM unit tests
    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation(libs.androidx.compose.ui.test.junit4)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(libs.androidx.junit)
    debugImplementation(libs.androidx.compose.ui.test.manifest)
    debugImplementation(libs.androidx.compose.ui.tooling)
}