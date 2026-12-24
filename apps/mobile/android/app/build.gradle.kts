plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

val wheels = rootProject.layout.projectDirectory.dir("native/wheels").asFile

android {
    namespace = "pl.minoshealth.app"
    compileSdk { version = release(37) { minorApiLevel = 1 } }

    defaultConfig {
        applicationId = "pl.minoshealth.app"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "0.0.1-spike"
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
        buildConfigField("String", "SITE", "\"https://minoshealth.pl\"")
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    buildTypes {
        debug {
            // Why: the owner tests a bundle before a signing key exists; a release build never can.
            buildConfigField("boolean", "ALLOW_UNSIGNED_IMPORT", "true")
        }
        release {
            buildConfigField("boolean", "ALLOW_UNSIGNED_IMPORT", "false")
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    testOptions.unitTests.isReturnDefaultValues = true
}

chaquopy {
    defaultConfig {
        version = "3.14"
        (findProperty("minos.python") as String?)?.let { buildPython(it) }
        pip {
            // Why: the default adds chaquo.com, a second source for names PyPI already answers.
            options("--no-deps", "--index-url", "https://pypi.org/simple", "--find-links", wheels.path)
            install("-r", "requirements.txt")
        }
        // Why: the engine reads its SQL and pinned tables as files beside its modules.
        extractPackages("minos")
    }
    sourceSets.getByName("main") { srcDir("../../engine") }
}

dependencies {
    val compose = platform("androidx.compose:compose-bom:2026.12.00")
    implementation(compose)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.activity:activity-compose:1.13.1")
    implementation("androidx.core:core-ktx:1.20.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.11.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.11.1")
    implementation("androidx.work:work-runtime:2.12.0")
    implementation("androidx.webkit:webkit:1.18.0")
    androidTestImplementation(compose)
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.7.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")
}
