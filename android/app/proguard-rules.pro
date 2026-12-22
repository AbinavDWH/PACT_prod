# kotlinx.serialization: keep generated serializers for @Serializable DTOs.
-keepattributes *Annotation*, InnerClasses
-keepclassmembers @kotlinx.serialization.Serializable class org.humanitarian.fieldapp.** {
    *** Companion;
    kotlinx.serialization.KSerializer serializer(...);
}
-keep,includedescriptorclasses class org.humanitarian.fieldapp.**$$serializer { *; }

# Tink (via androidx.security:security-crypto) references compile-time-only errorprone annotations.
-dontwarn com.google.errorprone.annotations.**
