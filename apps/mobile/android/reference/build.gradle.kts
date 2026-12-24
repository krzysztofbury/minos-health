plugins { id("org.jetbrains.kotlin.jvm") }

val repository = rootProject.layout.projectDirectory.dir("../../..")

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin.compilerOptions.jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17

tasks.processResources {
    // Why: the phone asks the site's own SQL and reads its pinned vocabulary, never a copy.
    from(repository.dir("database/reference/sqlite/queries/shared")) { into("minos/sql") }
    from(repository.dir("src/minos/store/data")) { into("minos/data") }
}

tasks.test {
    val parity = findProperty("minos.parity") as String?
    parity?.let { systemProperty("minos.parity", it); inputs.dir(it) }
    testLogging { showStandardStreams = true }
    maxHeapSize = "1g"
}

dependencies {
    api("androidx.sqlite:sqlite-bundled:2.7.1")
    compileOnly("org.json:json:20250517")
    testImplementation("org.json:json:20250517")
    testImplementation("junit:junit:4.13.2")
}
