plugins {
    id("com.android.application")
}

// 默认服务端地址：编译时用 -PmyMusicUrl=http://... 覆盖，否则用这里的值
val defaultUrl = (findProperty("myMusicUrl") as String?) ?: "http://music.uzyiot.com:10893"

android {
    namespace = "com.uzyiot.mymusic"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.uzyiot.mymusic"
        minSdk = 23
        targetSdk = 34
        versionCode = 1
        versionName = "1.0"
        buildConfigField("String", "DEFAULT_URL", "\"${defaultUrl.trimEnd('/')}\"")
    }

    buildFeatures {
        buildConfig = true
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // 自用直装，release 也复用 debug 签名，免去配 keystore
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    lint {
        abortOnError = false
    }
}
