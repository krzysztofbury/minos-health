plugins { id("org.jetbrains.kotlin.jvm") }

val repository = rootProject.layout.projectDirectory.dir("../../..")

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin.compilerOptions.jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17

tasks.processResources {
    // Why: the phone asks the site's own SQL and reads its pinned vocabulary; the analyzer's answers carry its licences.
    val queries = repository.dir("database/reference/sqlite/queries")
    from(queries.dir("shared")) { into("minos/sql") }
    from(queries) {
        include("tree_attributes.sql", "tree_canonical.sql", "tree_codes.sql", "tree_find_code.sql", "tree_owner_*.sql", "tree_unplaced.sql")
        include("hierarchy_nodes.sql", "hierarchy_parents.sql")
        into("minos/sql")
    }
    from(repository.dir("src/minos/store/data")) { into("minos/data") }
    from(repository.dir("src/minos/licenses")) { include("*.txt"); into("minos/licenses") }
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
