# Kumo Desktop

**Windows 10 / 11 x64 · v2.4.0**　[English](#english) · [更新说明 / Release notes](CHANGELOG.md) · [GitHub Release](https://github.com/cshao90/Kumo/releases/tag/v2.4.0)

Kumo 使用 MPC-HC 播放本地视频，边播边识别对白并生成原文或翻译字幕。暂停时可以继续处理，快进后优先识别落点附近的对白。模型首次下载或导入后可以离线使用。

## 下载安装

| 使用情况 | 下载 |
| --- | --- |
| 首次安装，或正在使用 1.x | [Windows x64 完整安装包](https://github.com/cshao90/Kumo/releases/download/v2.4.0/Kumo-2.4.0-Setup-x64.exe) |
| 已在默认目录安装 2.1 至 2.3.8 | [手动升级包](https://github.com/cshao90/Kumo/releases/download/v2.4.0/Kumo-2.4.0-Upgrade.exe) |

在默认路径安装的 2.2 及更高版本，可右键点击任务栏时钟旁的 Kumo 图标，选择 **检查更新**。确认后播放器会关闭并安装更新。手动升级前请先退出 Kumo。升级保留已有模型、设置和导出的 SRT。首次重新播放时可能需要重新识别。

## 2.4.0 的日语字幕

双击任务栏时钟旁的 Kumo 图标打开字幕面板。选 **日语**，按影片情况选择一种方式。

| 片源 | 在「语音识别」中选择 | 处理方式 |
| --- | --- | --- |
| 有准确的日文稿 | 任一日语增强，勾选「优先使用现成日文字幕」 | 根据原稿时间翻译，可只装翻译模型 |
| 只有音轨，想核对轻声或短回答 | 日语增强 · 自适应复听 + Haas | 根据各模型听写结果决定哪些地方需要继续复听 |
| 希望减少额外下载 | 日语增强 · 多模型复听 | 在 Turbo 和 SenseVoice 的基础上，增加 ReazonSpeech 和人声分段 |
| 沿用 2.3.8 的日语增强 | 日语增强 · Turbo + SenseVoice | 继续用原来的模型和缓存 |

例如，视频是 `Movie.mp4` 时，把同版本的 `Movie.ja.srt` 放在旁边。也支持 `.jpn.srt`、`.ja-JP.srt` 及部分内封日文文字轨。使用原稿时，Kumo 直接按其时间轴处理，缺少的句子不会再听音轨补上。原稿缺漏或时间不准时，请关闭此选项。图片字幕、画面中的文字不适用。

点击 **听写核对** 可以对照日文和译文。双击一行从附近回听。复听模式遇到可能漏掉的人声时会留下标记。标记可能由音乐、呼吸或重叠对白触发。程序不会仅凭标记写出一句对白。

从旧版升级时不会自动切换模型。旧版更新窗口可能把 **2.4.0** 简写成 **2.4**。重新打开后，可在字幕面板标题栏核对完整版本号。使用过独立 Kumo Lab 的用户请先退出 Lab，再更新正式版。额外模型可在校验后复用，实验版设置、术语和字幕保持独立。

<details>
<summary>查看 2.4.0 的字幕面板和听写核对窗口</summary>

以下截图来自 Wine 测试环境，使用示例日文稿和「原文」模式。Windows 上的字体和窗口外观会略有不同。

![选择日语增强、自适应复听和字幕翻译模型](docs/Kumo-2.4.0-Chinese.png)

![听写核对窗口显示日文稿和原文字幕](docs/Kumo-2.4.0-Review.png)

</details>

## 切换界面语言

双击任务栏时钟旁的 Kumo 图标，在字幕面板右上角的 **Language** 选择 **简体中文 (UI)** 或 **English (UI)**。也可以右键托盘图标，打开 **Language / 界面语言**。面板和托盘立即切换，MPC-HC 菜单在下次通过 Kumo 启动时切换。界面语言独立保存，不改变对白语言、字幕目标或模型。

## English

**New in 2.4.0.** Choose **Japanese Enhanced · Adaptive + Haas** to recheck soft speech and short replies, or **Cross-check** for a smaller download. The previous **Turbo + SenseVoice** profile stays available. Upgrading preserves your current choice.

For a matching Japanese transcript, enable **Prefer Japanese text tracks** with any Japanese Enhanced profile. Place `Movie.ja.srt` next to `Movie.mp4` or use a supported embedded Japanese text track. The transcript supplies the timing and replaces speech recognition for the whole video. For translation, click **Translator only** or import just your GGUF. **Original** needs no models with a matching text track. Disable this option if the transcript is out of sync.

Select **Japanese** under **Source** and open **Check audio** to compare the transcript and translation. Double-click a line to replay the audio. Gap flags point to possible speech. No speaker is identified by name. Quiet voices, overlapping speech and music can still lead to errors.

Kumo plays local videos with MPC-HC and generates subtitles on your computer. Download or import your models once for offline use. Video, audio and subtitles stay on your device.

1. Download the [Windows x64 installer](https://github.com/cshao90/Kumo/releases/download/v2.4.0/Kumo-2.4.0-Setup-x64.exe). For a default installation of 2.1 through 2.3.8, close all Kumo windows and use the [upgrade](https://github.com/cshao90/Kumo/releases/download/v2.4.0/Kumo-2.4.0-Upgrade.exe).
2. Launch Kumo and drag a video into the player. Double-click the Kumo icon by the Windows clock.
3. Choose **English (UI)** under **Language** at the top right. You can also right-click the tray icon and choose **Language / 界面语言**. Reopen Kumo to change the MPC-HC menus.
4. Choose the spoken language under **Source** and the subtitle language under **Target**, then click **Apply**. Choose **Original** for transcription alone.
5. Select your models and click **Download or resume**. Turbo and Small support multilingual speech. Anime Whisper is for Japanese. The base Japanese Enhanced profile adds about 240 MB to Turbo. Cross-check and Adaptive add about 166 MB and 855 MB respectively to that base. Hy-MT3-7B translates multiple languages. SakuraLLM 7B translates Japanese into Simplified or Traditional Chinese for noncommercial use.

Close the standalone Kumo Lab before updating. The upgrade retains your regular settings, models and exported SRT files. Older versions may display this update as **2.4**. See the panel title for the full version. For a default install of 2.2 or later, you can also right-click Kumo in the system tray and choose **Check for updates**. Confirming closes your player windows and installs the update. The update payload is signed by Kumo. The EXE files have no Windows Authenticode signature. [Check SHA-256 hashes](https://github.com/cshao90/Kumo/releases/download/v2.4.0/Kumo-2.4.0-checksums.txt) · [User guide, English section](pkg/使用说明.txt) · [Build instructions](BUILDING.md) · [Test report](Kumo-2.4.0-Tests.txt)

<details>
<summary>英文界面截图 / English subtitle panel (Wine)</summary>

![Kumo subtitle panel with Language in the upper right](docs/Kumo-2.4.0-English.png)

</details>

## 日语字幕看不懂时

将 **对白语言** 设为 **日语**，再把 **目标语言** 切到 **原文**，在同一时间点核对日语。若听错或漏掉了对白，先确认音轨和对白语言。真人对白中，若 Anime Whisper 漏句，可以保留同一翻译模型，改用 **日语增强** 对比。若日文正确但翻译有误，选回中文，试用 **自然意译** 和 **重点审校**。

本版调整了轻声补听与日语断句。SakuraLLM 可以连读被停顿拆开的主语和谓语。译文失控重复时，程序会提前停止这一批并重试。原文字幕保留自己的时间轴。背景音乐、多人叠声或含糊发音仍可能造成漏听和误译。

升级包内的数据已通过 Kumo 签名验证，两个 EXE 均未加 Windows Authenticode 签名。可核对 [SHA-256 校验值](https://github.com/cshao90/Kumo/releases/download/v2.4.0/Kumo-2.4.0-checksums.txt)。详见[发布前测试记录](Kumo-2.4.0-Tests.txt)。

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
| 语音识别 | 日语增强 · Turbo + SenseVoice | 复用 Turbo，另下载约 240 MB 的 SenseVoiceSmall，在 CPU 上复核 |
| 语音识别 | 日语增强 · 多模型复听 | 在基础日语增强上另加约 166 MB，复查人声和交接 |
| 语音识别 | 日语增强 · 自适应复听 + Haas | 在基础日语增强上另加约 855 MB，听写模型合计约 2.72 GB |
| 字幕翻译 | Hy-MT3-7B | 多语种互译 |
| 字幕翻译 | SakuraLLM 7B | 日语译为简体或繁体中文，仅限非商业使用 |

目标语言有 51 个预设，也可手动输入其他语言名称。不同语言的翻译质量会有差异。

建议至少配备 16 GB 内存。可仅用 CPU，也可用 NVIDIA GPU 加速识别、翻译或两者。新增复听模型使用 CPU，翻译和 GPU 组件另计。生成速度取决于硬件、模型和对白密度，首次处理和快进后可能要等一会儿。

## 日语对白的上下文审校

日语常省略主语。比如「兄に本を借りた」是“我向哥哥借了书”，「兄に本を貸した」是“我把书借给了哥哥”。Kumo 会参考前后对白，核对谁做了什么，以及否定的是哪件事。

默认的「重点审校」只检查可疑句。「复译优先（实验）」会用同一个模型重新翻译，再与初译核对。选择「流畅优先」可以先看初译。

审校仍会漏掉错译，也可能误改。多人同时说话时，Kumo 无法可靠分离声音或判断每句话是谁说的。

## 隐私与许可

识别和翻译无需上传视频、音频或字幕。模型下载和在线更新需要联网。模型、字幕和缓存在 `%LOCALAPPDATA%\KumoData`，卸载后仍会保留。

[日文读音数据许可](pkg/UNICODE-LICENSE.txt) · [Haas 许可](pkg/HAAS-LICENSE.txt) · [ReazonSpeech](https://huggingface.co/reazon-research/reazonspeech-k2-v2) · [语音分段](https://huggingface.co/onnx-community/pyannote-segmentation-3.0)

Kumo 自有代码采用 [GPLv3](COPYING.txt)。MPC-HC、第三方组件和模型各自遵循其许可。仓库不包含模型权重。

[使用说明](pkg/使用说明.txt) · [构建与测试](BUILDING.md) · [日译中复测](tests/翻译回归.md) · [第三方许可](licenses/)
