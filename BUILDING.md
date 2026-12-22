# Building Kumo Desktop 2.4.0 on Windows 10/11 x64

This repository contains source code for the Kumo caption companion and its packaging tools. It does not bundle the MPC-HC player, embedded Python, llama.cpp binaries, model weights, signing secrets or a standalone installer. Kumo-specific code is licensed under [GPLv3](COPYING.txt).

The upstream [MPC-HC 2.8.6 source](https://github.com/clsid2/mpc-hc/tree/2.8.6) and third-party components have separate licenses. If distributing a binary, include the license notices and supply the corresponding source for the exact versions you distribute, including Kumo and MPC-HC. Review the licenses of each dependency before shipping. The optional SakuraLLM weights are restricted to non-commercial use.

See the [bilingual README](README.md) for end-user instructions. The [2.4.0 test log](Kumo-2.4.0-Tests.txt) records the pre-publication build, including Linux and Mono checks. It does not establish real Windows playback or NVIDIA performance.

## Building on Windows

Use native x64 Python 3.12, NSIS 3.11 Unicode, and a Developer Command Prompt with .NET Framework 4.8 reference assemblies. Check component hashes in component-sha256.txt. The weights are not dependencies of the build.

1. Extract [MPC-HC 2.8.6 x64](https://github.com/clsid2/mpc-hc/releases/download/2.8.6/MPC-HC.2.8.6.x64.zip) into pkg/engine. Do not run this copy before packaging because portable mode may store settings and history there.
2. Extract the embedded [Python 3.12.10](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip) into pkg/py, restoring the tracked version of python312._pth after extraction. Use the external x64 Python to run the first command below.
3. Extract llama-server.exe, its DLLs and licenses from [llama.cpp b13335](https://github.com/ggml-org/llama.cpp/releases/download/b13335/llama-b13335-bin-win-cpu-x64.zip) to pkg/llama.
4. Download [Microsoft VC++ x64](https://aka.ms/vs/17/release/vc_redist.x64.exe) to build/vc_redist.x64.exe. This stable URL can change. Verify the publisher's signature and the hash before packaging.
5. Check that pkg/engine/mpc-hc64.exe, pkg/py/pythonw.exe, pkg/llama/llama-server.exe and build/vc_redist.x64.exe exist. Use a clean checkout. NSIS packages all files under pkg, including untracked files. Keep private media, playback history, credentials, and model weights outside that directory.
6. Run the following from the source root in the Developer Command Prompt. The output is Kumo-2.4.0-Setup-x64.exe.

~~~bat
python -m pip install --target pkg/py/Lib/site-packages --no-compile --only-binary :all: --no-deps -r requirements.txt
python build/compile_win.py
copy /Y COPYING.txt pkg\COPYING.txt
xcopy /E /I /Y licenses pkg\licenses
python manifest.py
makensis /INPUTCHARSET UTF8 Kumo.nsi
~~~

The Linux cross-build helpers reflect the original development machine. Run bootstrap.py from inside build/ only after reviewing the download sources. The script requires additional tools and does not provision every release fixture. Check the hashes, inspect any reported errors, and use a clean environment. The Linux build scripts use Mono 6.12.0.199 and NSIS 3.11. The build directory contains helper scripts for the Debian toolchain. The x64-only job structure in Worker.cs stops the Python + inference process group when the media changes or the host exits.

## Tests

For the Python regression suite, install requirements.txt in a separate Python 3.12 environment. From the repository root run the following command. These tests use simulated playback and do not need model weights.

~~~sh
python -B -m unittest discover -s tests -p "test_*.py"
~~~

The Linux build/check222.sh wrapper uses the active Python interpreter by default. Set PYTHON to use another interpreter. Compile Timeline.cs with tests/TimelineTests.cs and System.Web.Extensions to run the clock tests. To run test_context.py, place the SHA-256-verified GGUF in models/Hy-MT3-7B-Q4_K_M.gguf, and extract the matching llama.cpp release for your OS into pkg/llama (Windows) or build/linux (Linux). The production downloader does the checks and installs weights to the user's local application data.

On Windows verify install, double-click launch, drag and drop, single and double clicks on video, audio switching, seeking, buffer wait and manual override, subtitle timing, cached replay, download resume, quit, cleanup and uninstall. Kumo follows the video even while another application has focus. Verify alternating cues and gaps on the visible part of the video with another application active. Also check a paused cue, minimize/restore and borderless fullscreen. True exclusive D3D fullscreen requires switching to borderless for the AI caption overlay.

## Data

KumoData in local application data stores models and dialogue text. No network translation is used. The download helper connects to the published model repositories when requested. The temporary loopback endpoint uses a per-process key, with the web UI disabled. Logs are kept in the current job folder for the duration of a session. Running with KUMO_DIAGNOSTIC=1 additionally logs player state transitions without file titles to playback.log.

## Release updates

The production feed is a signed, bounded payload for the Windows x64 Kumo companion and AI scripts. Only explicit or opted-in checks contact the release site. User confirmation is required before scheduling a patch. The MPC-HC engine, third-party dependencies and user folders are excluded.

For independent distribution from a fork, configure your own HTTPS endpoint in updates/Release.cs and documentation. Choose a separate product identity and install directory to avoid updating an existing Kumo installation. The checked-in updates/UpdateKey.cs contains only the public verification key. Keep this file for normal builds.

Only for a separately branded fork, set KUMO_SIGNING_KEY to an absolute private key path outside the checkout. In the fork, move the original public pin out of the way, then run `python updates/sign.py init` to create your own key pair or derive the public pin from an existing private key. Securely back up the private key, restrict access to it and commit only the public pin. The script refuses keys inside the checkout. Python signing needs cryptography. Never distribute the private key. To release a subsequent compatible build, keep the same pin and endpoint, increment all version labels including Host.cs assembly version and update notes.txt. Compile first, then run python updates/sign.py VERSION build/latest.json with the four-part assembly version. Package the bootstrapper from Ui.cs and updates/*.cs with build/latest.json embedded as resource release. See build/patch.sh for an example. Test against the original files of supported previous releases. Publish the tested feed together with a matching upgrade executable and release notes. The bootstrap executable has no Authenticode signature.

For the 2.4.0 Linux cross-build, place the reference DLLs listed in build/ref.sh from the Microsoft.NETFramework.ReferenceAssemblies.net48 NuGet package (1.0.3, build/.NETFramework/v4.8/) in build/ref48/. The IPC endpoint uses a Windows message-only STATIC window. The host starts MPC-HC before creating the subtitle interface. The local startup.log records the failure stage, HRESULT, native error when available, and stack trace.

On Windows the optional NVIDIA runtime is installed separately, using SHA-256 values from the CUDA 12.8.1 and cuDNN 9.10.2 redistribution manifests. Auto and gpu-both prefer CUDA recognition and try the CUDA translator when both runtimes are installed. Translation can use a partial layer offload to share an 8 GiB GPU. The gpu-mt setting keeps Whisper on the CPU. The gpu-asr setting runs Whisper on CUDA and translation on the CPU, even if the CUDA translation package is present. Missing GPU components fall back to the CPU. The CPU-only mode remains available. The same audio cache works with either device.

## Japanese speech and text in 2.4.0

The app embeds all 29 entries in `build/resources.txt` at compile time. The Windows wrapper and `build/player.sh` share this list. A clean launch verifies and materializes the resources in a content-addressed folder under `%LOCALAPPDATA%\KumoData\runtime`. The embedded Python interpreter, MPC-HC and llama.cpp remain in the program directory. New scripts and notices are included in the signed Kumo.exe so older update clients can keep their original nine-file allowlist. A new release cannot depend on additional Python wheels unless it also supplies a compatible runtime update.

The stored speech/translation choice is preserved. Only explicit `cross|duo` and `haas|duo` variants opt in to additional acoustic models. The helper checks the full hashes in `pkg/lab_models.py` before using these files. Complete matching weights in a sibling KumoSubtitleLab installation may be used in place. Partial imports and repairs are performed inside KumoData. Settings and subtitle folders are separate.

For the Japanese text path, the source is either a recognized Japanese SRT next to the media or a supported Japanese text stream. Image subtitles, OCR and speaker identification are outside the scope of this feature. Text and audio have distinct cache keys. Matching text can be reused when changing acoustic profile. A matching earlier completed export is preferred over regenerating it. Timed transcript edits use content checks and unambiguous time matches. Only final results are written to SRT. Temporary source lines can be retried on reload.

Run `bash build/compile.sh build` before `bash build/check222.sh`. Run `bash make.sh` for the complete installer, then `python build/verify240.py` to extract the payload in a temporary directory and compare its SHA-256 hashes to the staging files. Python 3.12 and 7-Zip are required. The `SEVENZIP` environment variable can select a local 7-Zip binary. In a clean, committed Git checkout, `python source.py` packages tracked sources and checks the inventory. Running tests does not require a signing key.

## Japanese dialogue in 2.3.8

Keep the language and the recognition model fixed when comparing translations. The original transcript remains on the ASR timeline. SakuraLLM in Natural mode can join a paused topic with a closely following predicate on the translated track. A separate source cache keeps earlier SRT exports intact.

The Japanese gap pass reuses the existing Whisper weights and preserves sample offsets. It checks the original word times before restoring a clipped clause. Anime Whisper has no dependable word timestamps. Its recovery uses local Silero evidence near confirmed speech. The recognition copy never replaces playback audio. If two speakers appear to repeat a loanword, a joint pass can verify its spelling. It must preserve the first speaker and both timestamps. Suspicious sign-offs require an isolated check against the original speech.

Sakura requests use a per-batch budget and a streaming repetition check. A line count alone cannot detect merged dialogue. After decoding, Kumo checks for multiple questions, actions or numbers that have moved in the same direction. An unusable batch is split near its middle, keeping question and reply together where possible. A retry uses the original Japanese for that group. It never permutes generated text. An isolated, incomplete comparative can receive lexical hints for both the degree and the demonstrative. The glossary and Faithful style take precedence over that pass. This safeguard does not require a new translation model.

On retries, SakuraLLM retains the chosen style and glossary. Two otherwise identical labels exchanging their numbers trigger a separate check. For certain directly negated verbs, Kumo checks whether the Chinese still asserts the opposite action after the final attempt. Unresolved conflicts can fall back to that cue's original Japanese. These checks do not cover every form of negation.

Japanese overlap context uses the timing of the last recognized turn and the next word, including recovered replies. A gap longer than four seconds stops context in either direction, even if the next slot has not finished recognition.

When a seek interrupts a translation, SakuraLLM in Natural mode rechecks the first two displayed lines during backfill. Kumo translates them again if their context has changed. With Targeted review, Playback first and an empty glossary, Kumo may recheck a question at a boundary once the next line is available. If Japanese leaves the person implicit and two readings differ only over “I” or “you”, Kumo can leave that pronoun implicit in Chinese. It may still confuse speakers during overlapping dialogue.

Japanese Enhanced uses locally verified Turbo files with a separate CPU pass by [SenseVoiceSmall](https://huggingface.co/FunAudioLLM/SenseVoiceSmall), Alibaba Group, FunASR / FunAudioLLM. The [sherpa-onnx export](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17) by csukuangfj is downloaded only if selected. Weights are subject to the [FunASR Model Open Source License Agreement v1.1](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE). No model weights are included. The ONNX adapter uses the runtime and NumPy already installed with Kumo. It checks token timing and voice evidence before adding a missing turn. If trimming a caption to fit a gap excludes a word's acoustic peak, that candidate is discarded. Turbo follows the selected device. GPU assistance does not start a second copy of SenseVoiceSmall.

## Interface language in 2.3.7

Setup offers English and Simplified Chinese. In Kumo, double-click the tray icon and choose **English (UI)** or **简体中文 (UI)** under **Language** at the top right. The same choices appear under **Language / 界面语言** in the tray menu. Kumo saves the selection in `%LOCALAPPDATA%\KumoData\ui-language.txt`. Without a saved choice, Kumo uses Simplified Chinese for a Chinese Windows display language and English otherwise.

The panel and tray menu update immediately. MPC-HC picks up the selection on its next launch through Kumo. System dialog buttons can follow Windows. The interface setting leaves speech recognition, translation, models and cached subtitles unchanged.

Run `bash build/check222.sh` with the Linux toolchain to include UiTests, StatusTextTests and PlayerLocaleTests. On Windows, switch languages during playback and check the panel, tray menu, download progress, storage and updater dialogs. Restart Kumo to check persistence and MPC-HC menus. Confirm that the selected source and target languages are unchanged.

## Quiet and masked speech in 2.3.6

The gain envelope checks 125 ms sub-blocks for quiet replies masked by sharp peaks. Anime Whisper checks for speech in clearer stereo channels or the named centre channel of surround tracks. Only uncovered regions are eligible. The unmodified mix determines the streaming boundaries. Processing uses the existing local models and leaves the playback audio unchanged.

In continuous strong broadband hiss, Anime Whisper checks isolated weak bursts against a noise-reduced copy. If a sustained or confident voice is present, the original signal is retained. The filter can still miss words or yield incorrect subtitles, especially for simultaneous speech. The new recognition revision triggers a fresh pass on the first play of a previously processed movie and leaves older SRT exports on disk.

## Speech recovery in 2.3.5

Anime Whisper scans gaps with Silero on a noise-reduced copy of the track. Brief changes in volume are handled before detection. A second decode needs its own speech evidence. It uses the same Japanese model and cannot replace a confirmed cue. Quiet dialogue, overlapping speakers and songs can still be misheard. No model download is added.

The new recognition generation invalidates older ASR and translated caches. Older SRT exports remain on disk, including user edits. Short cues can remain visible for up to 550 ms from their start while there is no following cue. SRT timestamps remain unchanged by this display rule.

## Japanese dialogue and speaker changes in 2.3.4

For Japanese to Chinese, a gap longer than four seconds separates the context used in the initial translation. On review, a recent reporting question can survive a short acknowledgement. The worker considers at most five earlier turns within 20 seconds. For independent readings, the reviewer checks the direction of a request, loan or favour, permission, obligation and negation. A proposed change in one detail can be rejected if it would also change the people, object or polarity. This can leave a poor draft in place.

Where timed words and audio are available, Japanese phrase grouping checks for a pause accompanied by changes in pitch and spectral profile. This heuristic can split two consecutive voices. It cannot identify a particular speaker or isolate simultaneous speech. Low-confidence speech detection and generated sign-offs receive extra checks. Suspicious older recognition records may be reprocessed. The automatic and Japanese source options use a new Chinese translation cache. Existing exports are retained.

## Chinese subtitle editing

The translation panel offers four review modes for Simplified and Traditional Chinese. The worker accepts three optional trailing arguments. Style is `natural` or `faithful`, review is `off`, `on`, `semantic` or `prefer`, and playback policy is `flow` or `quality`. The default is `natural on flow`. Existing on/off settings in `translation23.txt` are preserved.

- 关闭审校 (`off`) displays the first translation.
- 重点审校 (`on`) checks nearby Japanese dialogue for requests, speaker and recipient roles, references, quotations, rhetorical questions and negation. It targets suspicious lines for correction or retranslation.
- 语义审校（实验） (`semantic`) is an optional second reading of Japanese dialogue in context using the same local translation model. It checks who did what, what was reported and which statement was negated. Uncertain edits are discarded. This mode requires additional inference time and no additional model download.
- 复译优先（实验） (`prefer`) uses the same independent reading but accepts more changes to roles and modality. This can also replace a good translation with a worse one. Both experimental options are limited to Japanese dialogue translated into Chinese.

Other source languages retain the existing Chinese review and source verification when review is enabled. Missing context, overlapping speech and recognition errors can still lead to incorrect speaker assignments. A failed review preserves the draft. Seeking can cancel work independently of CUDA failures.

The host uses reviewed_ranges for quality playback and ranges for immediate playback. A displayed cue stays unchanged until it leaves the screen. The final SRT includes accepted edits. The translation cache key includes style and review mode. Changing playback policy preserves completed work. Switching modes may require a new Chinese translation. Speech caches and prior SRT files remain available.

### Upgrade tests

From the repository root, run `bash build/sign240.sh` to build the companion, run the regression suites, sign the update and test the bootstrapper. This requires the local toolchain, Python test environment, matching external signing key, original 2.1 files under `build/before22/` and archived signed feeds `build/latest2213.json`, `build/latest230.json`, `build/latest231.json`, `build/latest232.json`, `build/latest233.json`, `build/latest234.json`, `build/latest235.json`, `build/latest236.json`, `build/latest237.json` and `build/latest238.json`. These fixtures and secrets are excluded from the source archive. The test creates disposable installations for 2.1, 2.2.13, 2.3.0, 2.3.1, 2.3.2, 2.3.3, 2.3.4, 2.3.5, 2.3.6, 2.3.7 and 2.3.8. It compares all nine updated files with pkg, checks rejection of tampered or older updates and retries after a blocked destination. To retest the signed release, run the compiled `build/UpdateTests240.exe` under the same Mono environment.

The optional `bash build/wine240.sh` requires WROOT to point to an isolated Wine test environment with Wine Mono, Xvfb and the runtime installed in a disposable test240 prefix. The script replaces the test installation and resets test preferences. Place an empty `kumo-test-240.txt` marker in the disposable profile's Local AppData folder. Use the archived 2.1 and 2.2.13 program files, signed 2.3.0 through 2.3.8 manual upgraders, the new signed update and a synthetic 45-second clock.avi. See the fixture list in the wrapper. The GUI tests inspect update confirmations, failure and retry with two player windows, focus and fullscreen, settings, language switches and storage. They do not establish hardware performance or translation accuracy.

## Background playback in 2.2.13

The caption window stays attached to the video. A focus change refreshes the displayed text and verifies native visibility, stacking order and transparency. A paused background caption also gets a low-frequency repaint in case its surface was lost after the switch. The overlay does not activate the player. Foreground windows may cover part of the picture. The AI pipeline and cache format are unchanged from 2.2.12.

## Streaming captions in 2.2.12

Suspected sign-offs require both voiced frames and a matching sign-off category on an isolated decode. Long loops with no speech evidence are suppressed. The legacy speech cache is retained for ordinary slots. Suspect sign-offs and long repetitions are checked again. Existing exported SRT files stay on disk.

Both translators retry unsupported viewing thanks and channel prompts, including trailing fragments. Only supported language pairs have the extra source checks. A failed repair can show the original line and preserve its timestamp. Corrections are heuristic and do not guarantee speaker identification or translation accuracy.

The faster-whisper Silero v6 pass adapts the balanced profile from [WhisperJAV](https://github.com/meizhong986/WhisperJAV/tree/18d29a5c5a0bd01391ac41a3aaa1e48c47f9798c) and its sensitive profile for uncovered gaps. The two thresholds are 0.50 and 0.38 with 240 ms and 160 ms padding. Standalone outro candidates need a plausible duration, enough active Silero frames and a separate decoding of the isolated cue. Only confirmed candidates keep their original timestamps. Japanese to Chinese translation separately reviews unsupported outro text. Padding for the second pass is clipped to the gap after checking the unpadded speech region. The Japanese postprocessor in pkg/live.py adapts the upstream ending and particle rules, pattern cleaner and sound-only filter to word timing. It protects short replies and greetings, uses a duration guard for stock outros and avoids joining across slot boundaries. MIT attribution is embedded in live.py and copied to licenses/WhisperJAV-MIT.txt.

The translator loads Tencent Hy-MT3-7B Q4_K_M from the pinned GGUF repository in pkg/download.py. See licenses/Hy-MT3-model.md and licenses/Hy-MT3-LICENSE.txt. No weights are included. Model files from 2.2.8 through 2.2.11 are reused. Earlier releases require a one-time translation download. Verified Whisper files are reused. A previous qwen.gguf cannot satisfy the new readiness check. Smoke tests and regressions run with python -B -m unittest discover tests.

With llama.cpp b13335, common/log.cpp maps llama's INFO tensor messages to trace level 4. Kumo requests this level explicitly when launching the CUDA server, drains both streams in memory, and checks the layer count and the health endpoint. If memory allocation fails or zero layers fit, it tries 12 layers with smaller batches once. The subtitle panel receives a short status label. No raw server logs are written.


## Scheduling and seeking

With high performance mode and sufficient memory, PyAV seek/decode is serialized and up to two CTranslate2 workers use one WhisperModel. Each worker has a private PCM window. If both workers fail, Kumo drains the active generators before trying a single GPU worker and then CPU inference. Each worker writes speech results one slot at a time, independent of the translation queue. Whole-file prefetch stays active during pauses. 2.2.11 enables it once on migration and respects subsequent opt-outs. CPU model pools can use the process's full set of logical processors. Windows affinity budgets adjust at stage transitions and once per second, leaving playback headroom. Thread counts and CPU occupancy are different measures.

Seek messages advance an epoch. The translator discards interrupted work, reuses speech cache entries and prioritizes the active or next line with surrounding context. For a deep seek with a suitable pause, the ASR worker offers the landing side of the split for translation before completing the prefix. Only complete slots are persisted. The scheduler backfills earlier lines after forward prefetch. In-flight native operations may take time to finish.

Nearby unrecognized gaps up to two seconds each can share one retry when separated by at most four seconds within a twelve-second span. Word timestamps and confidence checks stay local to each gap. The speech speed meter uses the union of busy intervals, excluding interrupted work from completed audio. With 16 logical processors, CPU-only concurrent work has 7+7 available during playback and 12+4 while paused. The same process can use all 16 while paused and translating is idle.


## CPU recognition with optional GPU assistance

The existing gpu-mt split remains selectable. When all translation layers run on CUDA, its host dispatch threads share the end of the CPU affinity set with Whisper. The optional gpu-assist mode adds one isolated NVIDIA worker for pending audio. It needs the ASR runtime and the translation engine. The parent sends short float32 PCM windows to a local child using anonymous pipes. No PCM files or network endpoint are created. The helper checks available VRAM before loading and before work. It accepts new inference requests only during idle gaps in fully GPU-resident translation. An in-flight operation may finish as translation resumes. A helper failure returns its slot to the CPU queue.

For Japanese or automatic speech selection and Chinese targets, the translation cache keys in 2.3.8 use hy3-2212 or sakura-238. The speech keys use anime238 for Anime Whisper or jp238 for Japanese and Auto in other modes. Earlier SRT exports are preserved. The translator keeps instructions for speaker changes and negative speech acts, and checks suspicious questions, negative replies and echoes against the original context.


## Model selection

The speech choices are turbo, asr, anime and duo. Anime and duo require Japanese or Auto. The translator argument is hy or sakura, followed by the optional style, review and playback settings. Old choices keep their original engines. The download helper accepts a speech key alone for Hy-MT, a +sakura suffix for Sakura or +original for recognition alone. Changing the translator starts a separate translation cache. Identical speech keys, including the effective source language, share the transcription. SHA-256 values and repository revisions are pinned in pkg/download.py. No weights are bundled.

[Anime Whisper](https://huggingface.co/litagin/anime-whisper) uses the [quantumcookie CTranslate2 INT8 conversion](https://huggingface.co/quantumcookie/anime-whisper-ct2-int8) for Japanese. Both cards list MIT. This two-layer decoder cannot use the converted alignment-head configuration. The recognizer uses independent Silero intervals, no initial prompt, no word alignment and no timestamp tokens.

[SakuraLLM 7B v1.0 IQ4_XS](https://huggingface.co/SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF) is a separate optional model subject to [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). It translates Japanese into Chinese, with optional traditional Chinese conversion. The request format follows [SakuraLLM's v1.0 inference guide](https://github.com/SakuraLLM/SakuraLLM/blob/67314b808ccdf064e997565f8231459a6a8d5153/README.md#L153). The local engine uses paired dialogue lines, filters the optional context out of the result and rejects malformed batches.

With the corresponding verified model in models/ and a matching llama.cpp server, run python -B tests/japanese_qa.py models --model sakura or select --model hy. The script prints originals, context, example translations and actual results for human review. It does not download models or score translations by exact word matching.
