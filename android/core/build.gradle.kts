// Reiner Kotlin-Kern (ohne Android): Tokenizer, Bildaufbereitung, KI-Modelle, Suche, Pfade.
// Wird auf dem PC mit dem echten Modell gegen die Windows-Version getestet.
plugins { id("org.jetbrains.kotlin.jvm") }

java { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

val ort = "1.20.0"
dependencies {
    compileOnly("com.microsoft.onnxruntime:onnxruntime:$ort")   // auf Android: onnxruntime-android (gleiche API)
    testImplementation("com.microsoft.onnxruntime:onnxruntime:$ort")
    testImplementation(kotlin("test"))
    testImplementation("org.json:json:20240303")
}

tasks.test {
    useJUnitPlatform()
    // Ordner mit bild.onnx/text.onnx/vocab.txt (tools/export_models.py); ohne: Modell-Tests werden übersprungen
    systemProperty("modelle", System.getenv("BILDSUCHER_MODELLE") ?: "")
    maxHeapSize = "3g"
    testLogging { events("passed", "skipped", "failed"); showStandardStreams = true; exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL }
}
