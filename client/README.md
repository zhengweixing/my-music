# 桌面客户端

把服务端（Docker 里的播放器网页）装进一个原生窗口：pywebview + 系统 WebView，
独立图标、没有地址栏、支持全屏，双击就是 App。服务端不用改，客户端只认一个地址。

```bash
python3 -m venv .venv-client && source .venv-client/bin/activate
pip install -r client/requirements.txt

python client/build.py                                    # 当前平台
python client/build.py --url http://192.168.5.3:8902      # 换默认地址
python client/build.py --target mac --arch universal2     # Intel + Apple 芯片
```

产物在 `client/dist/`：mac `my-music.app`（可选 `.dmg`）、Windows `my-music.exe`、
Linux `my-music`。图标由 `../scripts/gen_icon.py` 现场生成。

不打包直接跑：

```bash
python client/app.py --url http://127.0.0.1:8902
python client/app.py --check          # 只探测服务，不开窗口
```

- 地址优先级：`--url` > 环境变量 `MUSIC_URL` > 配置文件 > 编译时写入的默认值
- 配置文件：`~/Library/Application Support/my-music/client.json`（Win `%APPDATA%\my-music`、
  Linux `~/.config/my-music`）；把 `client.json` 放在可执行文件旁边就是便携模式
- 连不上时显示错误页，点「改地址」填地址、探通即进播放器；mac 菜单栏「视图」也有入口
- 窗口用 `private_mode=False` + 独立 `storage_path`，localStorage（左滑删除记录）跨启动保留

多平台出包看仓库根目录 `.github/workflows/build-client.yml`（PyInstaller 不能交叉编译）。
