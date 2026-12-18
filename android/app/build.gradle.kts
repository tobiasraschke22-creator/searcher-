plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// KI-Modelle (tools/export_models.py) kommen als Assets in die APK; Ordner über BILDSUCHER_MODELLE
val modelle = System.getenv("BILDSUCHER_MODELLE") ?: "${rootDir}/../build-modelle"
val modelAssets = layout.buildDirectory.dir("generated/modelAssets")
val copyModels by tasks.registering(Copy::class) {
    from(modelle) { include("bild.onnx", "text.onnx", "vocab.txt", "blank.bin") }
    into(modelAssets.map { it.dir("modelle") })
    doFirst {
        val need = listOf("bild.onnx", "text.onnx", "vocab.txt", "blank.bin")
        val missing = need.filter { !file("$modelle/$it").exists() }
        if (missing.isNotEmpty()) throw GradleException("KI-Modelle fehlen in $modelle: $missing (tools/export_models.py)")
    }
}

android {
    namespace = "de.bildsucher"
    compileSdk = 35
    defaultConfig {
        applicationId = "de.bildsucher"
        minSdk = 30          // Android 11: Zugriff auf alle Dateien der USB-Festplatte
        targetSdk = 35
        versionCode = (System.getenv("VERSION_CODE") ?: "1").toInt()
        versionName = System.getenv("VERSION_NAME") ?: "dev"
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") }
    }
    signingConfigs {
        create("release") {
            // fester Schlüssel per Umgebung (GitHub-Workflow), damit Updates sich über die alte Version installieren lassen
            System.getenv("SIGN_KEYSTORE")?.takeIf { file(it).exists() }?.let {
                storeFile = file(it)
                storePassword = System.getenv("SIGN_PASSWORD")
                keyAlias = System.getenv("SIGN_ALIAS") ?: "bildsucher"
                keyPassword = System.getenv("SIGN_PASSWORD")
            }
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            val rel = signingConfigs.getByName("release")
            signingConfig = if (rel.storeFile != null) rel else signingConfigs.getByName("debug")
        }
    }
    sourceSets["main"].assets.srcDir(modelAssets)
    androidResources { noCompress += listOf("onnx") }   // unkomprimiert: Modelle werden direkt aus der APK eingeblendet
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true; buildConfig = true }
    packaging { resources.excludes += "/META-INF/{AL2.0,LGPL2.1}" }
    testOptions { unitTests { isIncludeAndroidResources = true; all { it.maxHeapSize = "2g" } } }
}

tasks.named("preBuild") { dependsOn(copyModels) }

dependencies {
    implementation(project(":core"))
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.20.0")
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-core")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("io.coil-kt:coil-compose:2.7.0")
    implementation("androidx.exifinterface:exifinterface:1.3.7")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.14.1")
    testImplementation("androidx.test:core:1.6.1")
    testImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
