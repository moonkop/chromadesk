# ChromaDesk

ChromaDesk 是一个基于 Tauri 2 的 Windows 相机校色工具。它用 ArgyllCMS 测量 **Spyder Checkr Photo** 的 48 个色块，并用 DCamProf 从 DNG 或兼容 RAW 生成相机配置。

- 选点时显示当前色块的编号、参考颜色和位置图。
- 每页四角用于独立的透视取样。选完后显示该页 24 个标准色，可切换查看实拍色块。
- RAW 支持 DCP 和 ICC。RGB TIFF、JPEG 和 PNG 支持 ICC。
- 导出 DCP 后可按住按钮，比较同一张 RAW 在应用该配置前后的颜色。

## 在 Windows x64 构建

准备 Rust MSVC 工具链、Microsoft C++ Build Tools、Windows SDK、WebView2 Runtime 和 Python 3.12 x64。校色计算使用 ArgyllCMS 3.5.0 和 DCamProf 1.0.6。[Tauri Windows 环境要求](https://v2.tauri.app/start/prerequisites/#windows) · [ArgyllCMS](https://www.argyllcms.com/) · [DCamProf](https://torger.se/anders/dcamprof.html)

在仓库根目录运行以下 PowerShell 命令。

```powershell
py -3.12 -m venv .\engine\runtime
.\engine\runtime\Scripts\python.exe -m pip install -r .\engine\requirements.txt
cargo build --release --locked --manifest-path .\src-tauri\Cargo.toml
Copy-Item .\src-tauri\target\release\chromadesk.exe .\ChromaDesk.exe
```

从仓库根目录打开 `ChromaDesk.exe`。在「工具设置」中分别选择 ArgyllCMS 的 `bin\scanin.exe` 和 `dcamprof.exe`。普通 RGB 图片导出 ICC 还需要 ArgyllCMS 同一 `bin` 目录中的 `colprof.exe`。

操作顺序、支持格式和色卡数据来源见[使用说明](使用说明.md)。随仓库附带的色块数据及许可说明见[参考数据声明](engine/REFERENCE-NOTICE.txt)。
