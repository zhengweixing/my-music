# 客户端

把服务端（Docker 里的播放器网页）装进原生壳：独立图标、没有地址栏、支持全屏，点开就是 App。
服务端不用改，客户端只认一个地址。

| 平台 | 技术 | 产物 |
|:---|:---|:---|
| macOS / Windows / Linux | pywebview + PyInstaller | `.app`/`.dmg`、`.exe`、可执行文件 |
| Android | 全屏 WebView（纯 Java，无第三方依赖） | `.apk` |

```bash
python3 -m venv .venv-client && source .venv-client/bin/activate
pip install -r client/requirements.txt

python client/build.py                                    # 当前平台
python client/build.py --url http://192.168.5.3:8902      # 换默认地址
python client/build.py --target mac --arch universal2     # Intel + Apple 芯片
python client/build.py --target android                   # 出 APK
```

产物在 `client/dist/`。图标由 `../scripts/gen_icon.py` 现场生成（icns / ico / 安卓 mipmap）。

不打包直接跑桌面端：

```bash
python client/app.py --url http://127.0.0.1:8902
python client/app.py --check          # 只探测服务，不开窗口
```

- 地址优先级：`--url` > 环境变量 `MUSIC_URL` > 配置文件 > 编译时写入的默认值
- 桌面端配置：`~/Library/Application Support/my-music/client.json`（Win `%APPDATA%\my-music`、
  Linux `~/.config/my-music`）；把 `client.json` 放在可执行文件旁边就是便携模式
- 连不上时显示错误页，点「改地址」填地址、探通即进播放器；mac 菜单栏「视图」也有入口
- 桌面窗口用 `private_mode=False` + 独立 `storage_path`，localStorage（左滑删除记录）跨启动保留

## Android

```
client/android/
  app/src/main/java/com/uzyiot/mymusic/MainActivity.java   # 全部逻辑：WebView + 错误页 + 改地址
  app/src/main/res/layout/activity_main.xml                # WebView + 错误面板
  app/src/main/res/xml/shortcuts.xml                       # 长按图标的「服务器地址」快捷方式
  app/build.gradle.kts                                     # -PmyMusicUrl 注入默认地址
```

- 地址存在 App 私有配置；长按桌面图标 →「服务器地址」也能改
- `usesCleartextTraffic` 打开，支持 `http://` 局域网地址
- `setMediaPlaybackRequiresUserGesture(false)`：进页面就自动播第一首
- 需要 JDK 17 + Android SDK（platform 34 / build-tools 34）+ Gradle 8.9；
  脚本按 `JAVA_HOME` / `ANDROID_HOME` / `~/.my-music-android/` / `PATH` 顺序找
- 打包脚本先按 5 个密度生成图标，再 `gradle assembleDebug`；`--android-release` 出 release 包
  （复用 debug 签名，可直接装）

多平台出包看仓库根目录 `.github/workflows/build-client.yml`（PyInstaller 不能交叉编译）。
