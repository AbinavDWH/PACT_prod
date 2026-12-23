plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
    alias(libs.plugins.room)
}

room {
    // Exported schemas are committed so future migrations can be tested against v1.
    schemaDirectory("$projectDir/schemas")
}

/**
 * Default backend endpoints baked into BuildConfig. Override per machine in
 * ~/.gradle/gradle.properties or with -Ppact.apiBaseUrl=... (never commit real values).
 * The app also lets the user change the server URL at runtime (core/network/ServerConfig).
 */
fun pactProp(name: String, default: String): String =
    (findProperty(name) as String?)?.takeIf { it.isNotBlank() } ?: default

/** Copies shared/taxonomy.json into generated assets so the app never keeps its own copy. */
abstract class CopySharedContracts : DefaultTask() {
    @get:InputFile
    abstract val taxonomy: RegularFileProperty

    @get:OutputDirectory
    abstract val outputDir: DirectoryProperty

    @TaskAction
    fun copy() {
        val out = outputDir.get().asFile
        out.mkdirs()
        taxonomy.get().asFile.copyTo(out.resolve("taxonomy.json"), overwrite = true)
    }
}

val sharedDir = rootProject.layout.projectDirectory.dir("../shared")

val copySharedContracts = tasks.register<CopySharedContracts>("copySharedContracts") {
    taxonomy.set(sharedDir.file("taxonomy.json"))
}

android {
    namespace = "org.humanitarian.fieldapp"
    compileSdk = 36

    defaultConfig {
        applicationId = "org.humanitarian.fieldapp"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "2.0.0-dev"

        buildConfigField("String", "API_BASE_URL", "\"${pactProp("pact.apiBaseUrl", "https://example.invalid/")}\"")
        buildConfigField("String", "WS_GATEWAY_URL", "\"${pactProp("pact.wsGatewayUrl", "wss://example.invalid/")}\"")
        buildConfigField("String", "COGNITO_REGION", "\"${pactProp("pact.cognitoRegion", "ap-south-1")}\"")
        buildConfigField("String", "COGNITO_CLIENT_ID", "\"${pactProp("pact.cognitoClientId", "")}\"")
        // ABE-08: MapLibre style. The demo style is world outlines only; the team's own tile host replaces it.
        buildConfigField("String", "MAP_STYLE_URL", "\"${pactProp("pact.mapStyleUrl", "https://demotiles.maplibre.org/style.json")}\"")
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            // MapLibre's native engine is ~10-13 MB per ABI. Phones are ARM; x86 is only for
            // emulators, which run debug builds (all ABIs).
            ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.all {
            // JVM tests read the real contracts straight from shared/ (golden vector parity, INT-01).
            it.systemProperty("pact.sharedDir", sharedDir.asFile.absolutePath)
            it.systemProperty("pact.srcDir", file("src/main/java").absolutePath)
            it.systemProperty("pact.schemaDir", file("schemas").absolutePath)
            it.inputs.dir(sharedDir)
        }
    }
}

androidComponents {
    onVariants { variant ->
        variant.sources.assets?.addGeneratedSourceDirectory(copySharedContracts, CopySharedContracts::outputDir)
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.navigation.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.security.crypto)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.retrofit)
    implementation(libs.retrofit.kotlinx.serialization)
    implementation(libs.okhttp)
    implementation(libs.okhttp.logging)
    implementation(libs.androidx.room.runtime)
    implementation(libs.androidx.room.ktx)
    ksp(libs.androidx.room.compiler)
    implementation(libs.androidx.work.runtime.ktx)
    // ABE-08 offline map: vector tiles + offline regions, no Google Play Services.
    implementation(libs.maplibre.android)
    debugImplementation(libs.androidx.compose.ui.tooling)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
}
