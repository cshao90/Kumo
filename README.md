# Kumo Desktop

**Windows 10 / 11 x64 · v2.3.7**　[English](#english) · [更新说明 / Release notes](CHANGELOG.md) · [GitHub Release](https://github.com/cshao90/Kumo/releases/tag/v2.3.7)

Kumo 使用 MPC-HC 播放本地视频，边播边识别对白并生成原文或翻译字幕。暂停时可以继续处理，快进后优先识别落点附近的对白。模型首次下载或导入后可以离线使用。

## 下载安装

| 使用情况 | 下载 |
| --- | --- |
| 首次安装，或正在使用 1.x | [Windows x64 完整安装包](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Setup-x64.exe) |
| 已在默认目录安装 2.1 至 2.3.6 | [手动升级包](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Upgrade.exe) |

升级前请关闭所有 Kumo 窗口。已有模型、偏好和导出的 SRT 会保留。旧视频首次重新播放时可能需要重新识别。本次 GitHub 下载和应用内更新使用独立渠道。

## 切换界面语言

双击任务栏时钟旁的 Kumo 图标，在字幕面板右上角的 **Language** 选择 **简体中文 (UI)** 或 **English (UI)**。也可以右键托盘图标，打开 **Language / 界面语言**。面板和托盘立即切换，MPC-HC 菜单在下次通过 Kumo 启动时切换。界面语言独立保存，不改变对白语言、字幕目标或模型。

## English

Kumo plays local videos with MPC-HC and generates subtitles on your computer. Download or import your models once for offline use. Video, audio and subtitles stay on your device.

1. Download the [Windows x64 installer](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Setup-x64.exe). For a default installation of 2.1 through 2.3.6, close all Kumo windows and use the [upgrade](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-Upgrade.exe).
2. Launch Kumo and drag a video into the player. Double-click the Kumo icon by the Windows clock.
3. Choose **English (UI)** under **Language** at the top right. You can also right-click the tray icon and choose **Language / 界面语言**. Reopen Kumo to change the MPC-HC menus.
4. Choose the spoken language under **Source** and the subtitle language under **Target**, then click **Apply**. Choose **Original** for transcription alone.
5. Select your models and click **Download or resume**. Whisper Large v3 Turbo and Hy-MT3-7B support multiple languages. Anime Whisper is for Japanese. SakuraLLM translates Japanese to Chinese and is licensed for noncommercial use only.

The upgrade retains your settings, models and exported SRT files. GitHub downloads and in-app updates are distributed separately. The update payload is signed by Kumo. The EXE files have no Windows Authenticode signature. [Check SHA-256 hashes](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-checksums.txt) · [User guide, English section](pkg/使用说明.txt) · [Build instructions](BUILDING.md) · [Test report](Kumo-2.3.7-Tests.txt)

<details>
<summary>英文界面截图 / English subtitle panel (Wine)</summary>

![Kumo subtitle panel with Language in the upper right](docs/Kumo-2.3.7-English.png)

</details>

## 从 2.3.4 升级

本版包含 2.3.5 和 2.3.6 的轻声补听改进。Anime Whisper 在漏听区间尝试降噪并检查更清楚的声道，不改变播放原声。背景音乐较响或多人同时说话时，仍可能漏听或听错。

升级包内的数据已通过 Kumo 签名验证，两个 EXE 均未加 Windows Authenticode 签名。可核对 [SHA-256 校验值](https://github.com/cshao90/Kumo/releases/download/v2.3.7/Kumo-2.3.7-checksums.txt)。详见[发布前测试记录](Kumo-2.3.7-Tests.txt)。

## 生成第一份字幕

1. 启动「Kumo 播放器」，把视频拖进播放窗口。
2. 双击任务栏时钟旁的 Kumo 图标，打开字幕面板。
3. 选择对白语言和目标语言，点击「应用」。只想看原文时，选择「原文（不翻译）」。
4. 在「离线模型」中下载或导入所需模型。勾选「持续识别并预译整片」，暂停播放时也会继续生成字幕。

右键点击托盘图标，选择「打开字幕文件夹」即可找到 SRT。若提示「暂用原文」，选择「重新加载字幕」可重试受影响的片段。

## 选择模型

| 用途 | 可选模型 | 适用场景 |
| --- | --- | --- |
| 语音识别 | Whisper Large v3 Turbo、Whisper Small | 多语种对白，Small 占用更少 |
| 语音识别 | Anime Whisper | 日语动画和配音 |
| 字幕翻译 | Hy-MT3-7B | 多语种互译 |
| 字幕翻译 | SakuraLLM 7B | 日语译为简体或繁体中文，仅限非商业使用 |

目标语言有 51 个预设，也可手动输入其他语言名称。不同语言的翻译质量会有差异。

建议至少配备 16 GB 内存。可仅用 CPU，也可用 NVIDIA GPU 加速识别、翻译或两者。生成速度取决于硬件、模型和对白密度。

## 日语对白的上下文审校

日语常省略主语。比如「兄に本を借りた」是“我向哥哥借了书”，「兄に本を貸した」是“我把书借给了哥哥”。Kumo 会参考前后对白，核对谁做了什么，以及否定的是哪件事。

默认的「重点审校」只检查可疑句。「复译优先（实验）」会用同一个模型重新翻译，再与初译核对。选择「流畅优先」可以先看初译。

审校仍会漏掉错译，也可能误改。多人同时说话时，Kumo 无法可靠分离声音或判断每句话是谁说的。

## 隐私与许可

识别和翻译无需上传视频、音频或字幕。模型下载和在线更新需要联网。模型、字幕和缓存在 `%LOCALAPPDATA%\KumoData`，卸载后仍会保留。

Kumo 自有代码采用 [GPLv3](COPYING.txt)。MPC-HC、第三方组件和模型各自遵循其许可。仓库不包含模型权重。

[使用说明](pkg/使用说明.txt) · [构建与测试](BUILDING.md) · [日译中复测](tests/翻译回归.md) · [第三方许可](licenses/)
