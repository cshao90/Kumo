# 更新说明 / Release notes

## Kumo 2.3.7 · 简体中文与英文界面

**Windows 10 / 11 x64** · [首次安装](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Setup-x64.exe) · [已有用户升级](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Upgrade.exe) · [English below](#english)

### 如何切换界面语言

双击任务栏时钟旁的 Kumo 图标，在字幕面板右上角的 **Language** 选择 **English (UI)** 或 **简体中文 (UI)**。也可以右键托盘图标，打开 **Language / 界面语言**。

- 字幕面板、托盘、下载进度、缓存管理和更新提示支持中英文。Kumo 会记住选择，MPC-HC 菜单在下次通过 Kumo 启动时切换。
- 界面语言与对白识别、字幕目标语言独立。可以用英文界面看中文字幕，切换时无需重新选模型。
- 从 GitHub 上一版 2.3.4 升级还会获得 2.3.5 和 2.3.6 的轻声补听改进。Anime Whisper 会检查漏听区间，尝试降噪，并检查立体声左右声道或环绕音轨的中置声道。播放原声保持不变，强噪声或多人同时说话仍可能导致错漏。

### 安装与升级

默认路径安装的 2.1 至 2.3.6 用户，请关闭所有 Kumo 窗口后运行 **Kumo-2.3.7-Upgrade.exe**。首次安装或使用 1.x 请下载 **Kumo-2.3.7-Setup-x64.exe**。已有模型、偏好及导出的 SRT 会保留。旧视频可能在第一次重新播放时重新识别。

本次提供 GitHub 手动下载。应用内检查更新使用独立渠道。升级包内的数据已通过 Kumo 签名验证，两个 EXE 均未加 Windows Authenticode 签名。可用随附的 SHA-256 文件校验下载。

## English

**Windows 10 / 11 x64** · [Full installer](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Setup-x64.exe) · [Upgrade](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Upgrade.exe)

Double-click the Kumo tray icon. Choose **English (UI)** or **简体中文 (UI)** under **Language** at the top right of the subtitle panel. You can also right-click the tray icon and open **Language / 界面语言**.

- The panel and tray switch immediately. Downloads, storage and update prompts follow your choice. Reopen Kumo to change the MPC-HC menus.
- Your speech language, subtitle language and models stay as selected. To change the subtitles themselves, select **Target** and click **Apply**.
- Upgrading from 2.3.4 also includes the quiet-speech improvements from 2.3.5 and 2.3.6. Anime Whisper can retry gaps using noise reduction and clearer stereo or center channels without changing playback audio. Heavy noise and overlapping voices can still cause errors.

Close all Kumo windows before running the upgrade for a default installation of 2.1 through 2.3.6. Use the full installer for a new installation or version 1.x. Existing models, preferences and exported SRT files are preserved. Previously processed videos may need a new transcription.

This GitHub release is a manual download. The in-app updater uses a separate feed. The update payload passed Kumo signature verification. Neither EXE is Authenticode signed. Check your downloads against the attached SHA-256 file.

### 测试与源码 / Testing and source

在 Wine 中实测了升级、语言切换和解包后的首次启动。尚未在原生 Windows 上完成安装向导和卸载测试。

Upgrades, language switching and first launch from the extracted package were tested under Wine. The setup wizard and uninstaller have not been tested end to end on native Windows.

[测试报告 / Test report](https://github.com/cshao90/Kumo/blob/v2.3.7/Kumo-2.3.7-Tests.txt) · [使用说明 / Guide](https://github.com/cshao90/Kumo/blob/v2.3.7/pkg/使用说明.txt) · [Source and build instructions](https://github.com/cshao90/Kumo/blob/v2.3.7/BUILDING.md) · [MPC-HC 2.8.6 source](https://github.com/cshao90/Kumo/releases/download/v2.3.7/MPC-HC-2.8.6.tar.gz)
