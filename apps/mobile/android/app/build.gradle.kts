plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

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
            // Why: development and test runs must not count as visits unless a build asks for it.
            buildConfigField("String", "REPORTS", "\"${findProperty("minos.reports") ?: ""}\"")
        }
        release {
            buildConfigField("boolean", "ALLOW_UNSIGNED_IMPORT", "false")
            buildConfigField("String", "REPORTS", "\"app.minoshealth.pl\"")
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "keep.pro")
        }
        // Why: Android runs a debuggable app without most optimisations, so the owner tries the release code, with debug's rights and key.
        create("preview") {
            initWith(getByName("release"))
            signingConfig = signingConfigs.getByName("debug")
            buildConfigField("boolean", "ALLOW_UNSIGNED_IMPORT", "true")
            buildConfigField("String", "REPORTS", "\"${findProperty("minos.reports") ?: ""}\"")
            matchingFallbacks += "release"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    testOptions.unitTests {
        isReturnDefaultValues = true
        isIncludeAndroidResources = true
        all { test ->
            (findProperty("minos.package") as String?)?.let { test.systemProperty("minos.package", it); test.inputs.file(it) }
            (findProperty("minos.pictures") as String?)?.let { test.systemProperty("minos.pictures", it) }
            test.testLogging.showStandardStreams = true
            test.maxHeapSize = "2g"
            test.maxParallelForks = 2
        }
    }
}

// Why: the screens run on this computer's JVM in tests, which needs the driver's desktop build.
configurations.matching { it.name.endsWith("UnitTestRuntimeClasspath") }.configureEach {
    resolutionStrategy.dependencySubstitution {
        substitute(module("androidx.sqlite:sqlite-bundled")).using(module("androidx.sqlite:sqlite-bundled-jvm:2.7.1"))
        substitute(module("androidx.sqlite:sqlite")).using(module("androidx.sqlite:sqlite-jvm:2.7.1"))
    }
}

dependencies {
    implementation(project(":reference"))
    val compose = platform("androidx.compose:compose-bom:2026.12.00")
    implementation(compose)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.activity:activity-compose:1.13.1")
    implementation("androidx.core:core-ktx:1.20.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.11.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.11.1")
    implementation("androidx.work:work-runtime:2.12.0")
    implementation("androidx.profileinstaller:profileinstaller:1.4.1")
    androidTestImplementation(compose)
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.7.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
    testImplementation("junit:junit:4.13.2")
    testImplementation(compose)
    testImplementation("androidx.compose.ui:ui-test-junit4")
    testImplementation("org.robolectric:robolectric:4.17")
    testImplementation("org.json:json:20250517")
}
