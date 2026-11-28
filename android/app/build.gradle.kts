plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.cityexplorer.recorder"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.cityexplorer.recorder"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    testOptions {
        unitTests.all {
            // The end-to-end test runs only when these are set (see scripts/e2e.sh).
            it.environment("CITY_EXPLORER_E2E_URL", System.getenv("CITY_EXPLORER_E2E_URL") ?: "")
            it.environment("CITY_EXPLORER_E2E_TOKEN", System.getenv("CITY_EXPLORER_E2E_TOKEN") ?: "")
            it.testLogging { events("passed", "skipped", "failed"); showStandardStreams = true }
        }
    }
}

dependencies {
    // No runtime dependencies: the app uses only the Android framework.
    testImplementation("junit:junit:4.13.2")
    // The real org.json for JVM tests (android.jar only has stubs).
    testImplementation("org.json:json:20240303")
}
