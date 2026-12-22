# Kumo 2.4.0 · 日语复听与听写核对

- 保留原来的模型选择。新增「多模型复听」和「自适应复听 + Haas」，用于复查轻声、短回答、重叠对白和可能的漏句。
- 选择日语后，可在「听写核对」里对照日文和译文，双击回听。复听标记用于定位问题，不会直接生成对白。
- 任一「日语增强」均可优先使用同名日文 SRT 或内封日文文字轨。可只下载或导入翻译器。切换复听档位可复用相同日文稿的结果。
- 日译中结合问答核对省略主语、否定和动作。遇到听写分歧时缩小上下文范围。「流畅优先」可先显示临时字幕，SRT 只写正式结果。
- 减少重复检查翻译模型。下载中途遇到不完整的文件时，重试次数有限。手改 SRT 中起止时间相同的行，无法确定原句时会留空。
- 默认安装的 2.2 至 2.3.8 可用「检查更新」。旧版完成提示可能显示 2.4。设置、模型和导出的 SRT 保留。两种复听模式都需手动选择。

## Japanese listening and transcript review

- Cross-check and Adaptive + Haas are optional Japanese Enhanced profiles for quiet speech, short replies and possible overlaps. Existing model selections stay in place.
- With Japanese as the source, use Check audio to compare lines and double-click to replay them. Gap flags are only review hints.
- Translate matching Japanese SRT or embedded text with its own timing. Import or download only the translator. Switching speech profiles reuses the same text source.
- Chinese review considers adjacent questions, replies and negatives and narrows context when recognizers disagree. Only final lines are exported.
- Verified translator fingerprints can be reused. Incomplete downloads have bounded retries. Ambiguous simultaneous lines in edited subtitles stay unmatched.
- Default installations of 2.2 through 2.3.8 can use Check for updates. The old updater may show 2.4. Settings, models and exported SRT files are retained.

# Kumo 2.3.8 · 日语对白与中文字幕

- 新增“日语增强”，适合真人影片的日语对白。复用 Turbo，另下载约 240 MB 的 SenseVoiceSmall，在 CPU 上复核漏句。原来的模型选择不变。
- Anime Whisper 会补听轻声回应，核对两人接话时重复的外来词。日语识别也会用原声复查疑似片尾致谢。
- SakuraLLM 的自然意译会连读被停顿拆开的前后句，核对否定语气和动作，减少把邻句意思搬过来的情况。
- 多句疑似错位或编号互换时，SakuraLLM 会缩小范围重译，并保留风格和术语。失控重复会提前中止。
- 日语预读会按实际停顿划分上下文。SakuraLLM 回填字幕时会重新核对前后文，复查部分问句的人称。
- 已有模型、设置和导出的 SRT 会保留，受影响的字幕将重新生成。

## 如何检查效果

选择日语音轨，将“对白语言”设为“日语”，“目标语言”设为“原文”，对照音轨找到有问题的句子。选回“简体中文”或“繁體中文”后，在 SakuraLLM 下试用“自然意译”和“重点审校”。更换语音模型会重新识别。音乐、口音和重叠对白仍会影响结果。

## Japanese dialogue and Chinese subtitles

- For live-action Japanese dialogue, try Japanese Enhanced. It reuses Turbo and adds a 240 MB SenseVoiceSmall download for CPU cross-checks. Your current models stay selected.
- Anime Whisper checks soft replies and repeated loanwords across turns. Japanese recognition rechecks suspicious closing credits against the original audio.
- SakuraLLM in Natural mode reads unfinished clauses together and checks for missing negatives and actions copied from adjacent lines.
- When several lines shift or two labels exchange numbers, SakuraLLM retries smaller groups with your style and glossary. Runaway repetitions stop early.
- Japanese read-ahead respects pauses. SakuraLLM rechecks context after a seek and can revisit ambiguous pronouns when the next line is ready.
- Models, settings and exported SRTs are preserved. Affected subtitles regenerate when reopened.

Set Source to Japanese and choose Original under Target to compare the transcript with the audio. To check the translation, return to Simplified or Traditional Chinese and choose Natural with Targeted review. Switching speech models starts a new transcript. Overlapping dialogue, accents and music can still cause missed or incorrect captions.

[测试记录 / Test report](Kumo-2.3.8-Tests.txt) · [使用说明 / Guide](pkg/使用说明.txt) · [Build instructions](BUILDING.md)
