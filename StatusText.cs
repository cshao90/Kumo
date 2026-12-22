using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

// Worker messages and Timeline counters are a stable, language-independent
// input to the UI. Keep the original strings in the worker and in saved state.
// Only translate known messages or fields, never arbitrary substrings.
public static class StatusText {
    static readonly Dictionary<string,string> Names = new Dictionary<string,string>(StringComparer.Ordinal) {
        {"自动识别","Auto"}, {"中文","Chinese"}, {"简体中文","Simplified Chinese"},
        {"繁體中文","Traditional Chinese"}, {"原文（不翻译）","Original (no translation)"},
        {"英语","English"}, {"日语","Japanese"}, {"韩语","Korean"},
        {"法语","French"}, {"德语","German"}, {"西班牙语","Spanish"},
        {"意大利语","Italian"}, {"葡萄牙语","Portuguese"}, {"俄语","Russian"},
        {"越南语","Vietnamese"}, {"泰语","Thai"}, {"阿拉伯语","Arabic"},
        {"印地语","Hindi"}, {"印度尼西亚语","Indonesian"}, {"马来语","Malay"},
        {"菲律宾语","Filipino"}, {"土耳其语","Turkish"}, {"波斯语","Persian"},
        {"荷兰语","Dutch"}, {"瑞典语","Swedish"}, {"丹麦语","Danish"},
        {"挪威语","Norwegian"}, {"芬兰语","Finnish"}, {"波兰语","Polish"},
        {"乌克兰语","Ukrainian"}, {"希腊语","Greek"}, {"捷克语","Czech"},
        {"匈牙利语","Hungarian"}, {"罗马尼亚语","Romanian"}, {"希伯来语","Hebrew"},
        {"孟加拉语","Bengali"}, {"泰米尔语","Tamil"}, {"泰卢固语","Telugu"},
        {"乌尔都语","Urdu"}, {"尼泊尔语","Nepali"}, {"高棉语","Khmer"},
        {"老挝语","Lao"}, {"缅甸语","Burmese"}, {"蒙古语","Mongolian"},
        {"斯瓦希里语","Swahili"}, {"加泰罗尼亚语","Catalan"}, {"保加利亚语","Bulgarian"},
        {"克罗地亚语","Croatian"}, {"塞尔维亚语","Serbian"}, {"斯洛伐克语","Slovak"},
        {"爱沙尼亚语","Estonian"}, {"拉脱维亚语","Latvian"}, {"立陶宛语","Lithuanian"},
        {"粤语","Cantonese"}
    };

    public static string Language(string chineseName) {
        string translated;
        return chineseName!=null&&Names.TryGetValue(chineseName,out translated)?translated:chineseName;
    }

    static readonly Dictionary<string,string> Text = new Dictionary<string,string>(StringComparer.Ordinal) {
        // General status and progress
        {"读取音轨","Reading audio track"},
        {"请选择视频内的音轨","Select an audio track in the video."},
        {"无法读取视频时长","Could not read the video duration."},
        {"加载 Turbo 和 SenseVoiceSmall","Loading Turbo and SenseVoiceSmall"},
        {"日语增强仅支持日语识别","Japanese Enhanced supports Japanese speech only."},
        {"点下方“下载或继续下载”准备复听模型","Choose Download or resume to get the listening models."},
        {"未找到可用日文字幕，请下载语音模型","No usable Japanese captions. Download speech models."},
        {"可读取日文字幕，听写需另下载模型","Japanese text is ready. Speech models are optional."},
        {"有日文稿可点“仅下载翻译”，听写请点“下载或继续下载”","Use Translator only for captions or Download or resume for audio."},
        {"请检查日语增强模型","Please check the Japanese Enhanced speech model."},
        {"加载 Anime Whisper 和 Silero VAD v6","Loading Anime Whisper and Silero VAD v6"},
        {"加载 Whisper 和 Silero VAD v6","Loading Whisper and Silero VAD v6"},
        {"复用已识别的对白","Reusing transcript"},
        {"识别缓存不完整，正在重新识别本段","Incomplete cache. Transcribing this section again."},
        {"识别缓存写入后无法读取","Could not read the saved speech cache."},
        {"复用识别缓存","Cached transcript"},
        {"已载入本地字幕","Local subtitles loaded"},
        {"已读取原稿，保留无法读取的原有字幕文件","Source loaded. Unreadable export left untouched."},
        {"字幕已生成，保留旧文件，本次未覆盖","Subtitles ready. Existing export left untouched."},
        {"读取本地字幕","Local subtitles"},
        {"已保存字幕","Subtitles saved"},
        {"未识别到对白，请检查音轨","No dialogue detected. Check the audio track."},
        {"当前片段已就绪，正在等待播放","Section ready. Waiting for playback."},
        {"落点字幕已就绪，正在预译后续对白","Subtitles ready here. Translating ahead."},
        {"前两句已就绪，正在预译后续对白","First two lines ready. Translating ahead."},
        {"临时字幕","Preview subtitle"},
        {"正在复听","Checking the audio."},
        {"已优先处理跳转位置，继续向后预译","Seek position ready. Translating ahead."},
        {"已检查跳转位置，继续向后预译","Seek position checked. Translating ahead."},
        {"字幕条数不匹配","Subtitle count mismatch."},
        {"语音识别","Transcribing"}, {"已保存","Saved"}, {"已就绪","Ready"},
        {"翻译输出不完整，正在补译","Retrying incomplete translations"},
        {"复核疑难译文","Checking uncertain translations"},
        {"正在分批补译未完成的对白","Retrying missing translations in batches"},
        {"个别句子暂用原文，继续处理后续对白","Some lines use original text. Translating ahead."},
        {"不支持的字幕语言","Unsupported subtitle language."},
        {"缺少翻译原句","Missing source text."},
        {"请选择支持的识别模型","Select a supported speech model."},
        {"请选择支持的翻译模型","Select a supported translation model."},
        {"请检查译文风格和审校选项","Check translation style and review options."},
        {"Anime Whisper 仅支持日语识别","Anime Whisper supports Japanese speech only."},
        {"Sakura 仅支持日语译为简体中文或繁体中文","Sakura only translates Japanese to Simplified or Traditional Chinese."},
        {"SakuraLLM 仅支持日语译为简体或繁体中文","SakuraLLM only translates Japanese to Simplified or Traditional Chinese."},
        {"无法创建字幕任务","Could not create the subtitle job."},
        {"无法管理字幕进程","Could not manage the subtitle process."},

        // Review and buffering
        {"等待初译","Waiting for draft"}, {"无需审校","No review needed"},
        {"没有需要审校的译文","Nothing to review"}, {"审校完成","Review complete"},
        {"优先补足播放缓冲","Filling playback buffer"},
        {"优先预译，缓冲充足后审校","Review after buffering"},
        {"已审校","Reviewed"}, {"本批保留初译","Draft kept"},
        {"当前模型不支持审校，保留初译","Review unavailable. Draft kept."},
        {"语义审校超时","Context review timed out."},
        {"字幕就绪后显示已生成句数和可连续播放时长","Subtitle count and buffered time will appear here."},
        {"已完成","Complete"}, {"缓冲中","Buffering"}, {"并行预读","Parallel"},
        {"自动预读","Auto"}, {"节能预读","Eco"},
        {"识别进度待统计","Waiting for transcription progress"},
        {"识别进度","Transcription"}, {"双片段识别","2 in parallel"},
        {"字幕已完成","Subtitles complete"}, {"字幕已就绪","Subtitles ready"},
        {"正在准备性能统计","Preparing performance data"},
        {"剩余时间估算中","Estimating time left"},

        // Worker devices, GPU assistance and fallback reasons
        {"暂停全速","Paused, full speed"}, {"播放流畅","Playing"}, {"节能","Eco"},
        {"待识别","Speech pending"}, {"待翻译","Translation pending"}, {"仅原文","Original only"},
        {"CPU 识别","CPU speech"}, {"GPU 识别","GPU speech"},
        {"CPU 翻译","CPU translation"}, {"GPU 翻译","GPU translation"},
        {"CPU 识别（GPU 回退）","CPU speech (fallback)"},
        {"CPU 翻译（GPU 回退）","CPU translation (fallback)"},
        {"正在尝试部分 GPU 加载","Trying partial GPU offload"},
        {"仅原文模式使用 CPU 识别","Original mode uses CPU transcription."},
        {"请开启高性能预读","Enable high-performance mode."},
        {"内存不足，暂停 GPU 辅助","Low RAM. GPU assist paused."},
        {"等待安装 GPU 翻译组件","Waiting for GPU translation components"},
        {"等待安装 GPU 识别组件","Waiting for GPU speech components"},
        {"等待全层 GPU 翻译就绪","Waiting for full GPU offload"},
        {"字幕已缓存，无需辅助","Subtitles cached. No assist needed."},
        {"已复用原文，无需辅助","Transcript reused. No assist needed."},
        {"辅助进程未就绪","GPU helper is not ready."},
        {"辅助进程中断","GPU helper disconnected."},
        {"辅助引擎失败","GPU helper failed."},
        {"GPU 辅助不可用，CPU 继续识别","GPU assist unavailable. CPU active."},
        {"语音识别完成","Transcription complete"},
        {"翻译设备已变更，停止辅助","Device changed. GPU assist off."},
        {"CPU 翻译中，暂停辅助","CPU translating. Assist paused."},
        {"部分层在 CPU，暂停辅助","Partial GPU offload. Assist paused."},
        {"GPU 正在优先翻译","GPU prioritizes translation"},
        {"等待可协助的片段","Waiting for work"},
        {"GPU 辅助识别中","GPU assist active"},
        {"正在加载 GPU 辅助识别","Loading GPU assist"},
        {"显存不足，GPU 仅翻译","Low VRAM. GPU translation only."},
        {"GPU 辅助中断，CPU 继续识别","GPU assist stopped. CPU active."},
        {"GPU 识别已启用","GPU transcription enabled"},
        {"GPU 识别已启用，翻译使用 CPU","GPU transcription enabled. CPU translates."},
        {"当前使用 CPU 识别","Transcribing on CPU"},
        {"GPU 识别失败，已改用 CPU 识别，请检查驱动和显存","GPU speech failed. Using CPU. Check driver and VRAM."},
        {"GPU 双片段识别中断，改为单片段识别","GPU now transcribes one section at a time."},
        {"没有可用的 NVIDIA CUDA 设备","No NVIDIA CUDA device available."},
        {"显卡不支持所需的 CUDA 计算类型","GPU does not support the required CUDA precision."},
        {"引擎未报告 GPU 层数","GPU layer count missing"},
        {"未分配 GPU 层","No layers on GPU"}, {"GPU 层数无效","Invalid GPU layer count"},
        {"显存分配失败","VRAM allocation failed"},
        {"CUDA 设备或驱动不可用","CUDA device or driver unavailable"},
        {"翻译连接中断","Translation disconnected"},
        {"翻译进程意外退出","Translation process stopped unexpectedly"},
        {"GPU 引擎启动超时","GPU engine startup timed out"},
        {"无法启动 GPU 引擎","GPU engine could not start"},
        {"GPU 引擎加载失败","GPU engine failed to load"},
        {"CUDA 运行库缺失","Missing CUDA runtime"},
        {"部分层由 CPU 计算","Some translation layers are on CPU."},
        {"翻译模型已全部加载到 GPU","All translation layers are on GPU."},
        {"翻译引擎启动失败，请检查可用内存和 VC++ 运行库","Translation engine failed to start. Check RAM and VC++ runtime."},
        {"翻译引擎加载超时","Translation engine timed out while loading."},

        // Model downloads and installation
        {"翻译引擎","Translation engine"}, {"兼容 CUDA 运行库","CUDA runtime"},
        {"GPU 组件","GPU components"}, {"语音模型","Speech model"},
        {"检查本地文件","Checking local files"}, {"正在解包","Extracting"},
        {"校验文件","Verifying files"}, {"GPU 翻译已就绪","GPU translation ready"},
        {"GPU 组件已就绪","GPU components ready"}, {"模型已就绪","Models ready"},
        {"翻译组件中含重复文件","Duplicate files in the translation package."},
        {"GPU 翻译组件缺少必需文件","Missing GPU translation files."},
        {"GPU 翻译组件适用于 Windows x64","GPU translation requires 64-bit Windows."},
        {"GPU 组件适用于 Windows x64","GPU components require 64-bit Windows."},
        {"正在检查 CUDA 设备和运行库","Checking the CUDA device and runtime"},
        {"翻译引擎没有检测到可用的 CUDA 设备，请检查 NVIDIA 驱动","No CUDA device for translation. Check the NVIDIA driver."},
        {"不支持的模型组合","Unsupported model combination."},
        {"服务器返回的文件分段不匹配","Server returned the wrong file range."},
        {"文件大小超出预期","File larger than expected."},
        {"连接提前中断","Connection closed early."},
        {"下载的模型未通过 SHA-256 校验","Model failed SHA-256 verification."},
        {"GPU 组件包含意外文件名","Unexpected file in the GPU package."},
        {"未找到 GPU 组件的运行库","GPU runtime not found."},
        {"GPU 组件缺少必需的运行库","Required GPU runtime files missing."},
        {"不支持的识别模型","Unsupported speech model."},
        {"不支持的翻译模型","Unsupported translation model."},
        {"模型检查参数冲突","Conflicting model checks."},
        {"模型损坏，请选择“检查并修复模型”","Model damaged. Check or repair the models."},
        {"GPU 组件准备失败","GPU setup failed"}, {"模型准备失败","Model setup failed"},
        {"字幕失败","Subtitles failed"}
    };

    // Anchor every format to the entire field. Numeric values are copied
    // verbatim, including rates below 0.01x and zero-padded timestamps.
    sealed class Format {
        readonly Regex pattern;
        readonly string output;
        public Format(string input,string result) {
            pattern=new Regex(@"\A"+input+@"\z",RegexOptions.CultureInvariant);
            output=result;
        }
        public string Translate(string value) {
            var match=pattern.Match(value);
            return match.Success?match.Result(output):null;
        }
    }
    static readonly Format[] Fields = {
        new Format(@"识别进度 +([0-9]+) / ([0-9]+) 段","Transcribed $1/$2"),
        new Format(@"([0-9]+) 段并行识别","$1 in parallel"),
        new Format(@"第 ([0-9]+) / ([0-9]+) 段","Section $1/$2"),
        new Format(@"已完成 ([0-9]+) / ([0-9]+) 段","$1/$2 sections complete"),
        new Format(@"原文 1 句","1 original line"),
        new Format(@"原文 ([0-9]+) 句","$1 original lines"),
        new Format(@"译文 1 句","1 translated line"),
        new Format(@"译文 ([0-9]+) 句","$1 translated lines"),
        new Format(@"可连续播放 ([0-9]+:[0-9]{2})","Buffered $1"),
        new Format(@"审后可连续播放 ([0-9]+:[0-9]{2})","Reviewed buffer $1"),
        new Format(@"预计剩余 ([0-9]+:[0-9]{2})","ETA $1"),
        new Format(@"识别 ([0-9×.<—]+)","Speech $1"),
        new Format(@"翻译 ([0-9×.<—]+)","Translation $1"),
        new Format(@"GPU 已协助 1 段","GPU assisted 1 section"),
        new Format(@"GPU 已协助 ([0-9]+) 段","GPU assisted $1 sections"),
        new Format(@"GPU 翻译 ([0-9]+/[0-9]+) 层","GPU translation $1 layers"),
        new Format(@"GPU 引擎退出 (0x[0-9a-fA-F]{8})","GPU engine exited with $1"),
        new Format(@"审校 ([0-9]+) / ([0-9]+) 批","Review $1/$2"),
        new Format(@"回退 ([0-9]+) 批","Fallback $1"),
        new Format(@"([0-9.]+) 秒","$1 s"),
        new Format(@"独立复译 ([0-9]+) 句","Retranslated $1"),
        new Format(@"改动 ([0-9]+) 句","Edited $1"),
        new Format(@"正在审校第 ([0-9]+) 批","Reviewing batch $1"),
        new Format(@"正在语义审校第 ([0-9]+) 批","Checking context for batch $1"),
        new Format(@"正在复译优先第 ([0-9]+) 批","Retranslating batch $1"),
        new Format(@"审校结束，1 批保留初译","Review complete. Kept 1 draft batch."),
        new Format(@"审校结束，([0-9]+) 批保留初译","Review complete. Kept $1 draft batches."),
        new Format(@"1 句暂用原文，重新加载可重试","1 untranslated line. Reload to retry."),
        new Format(@"([0-9]+) 句暂用原文，重新加载可重试","$1 untranslated lines. Reload to retry."),
        new Format(@"连接中断，重试 ([0-9]+/[0-9]+)","Reconnecting $1"),
        new Format(@"下载失败 HTTP ([0-9]+)","Download failed (HTTP $1)"),
        new Format(@"存储空间不足，还需要约 ([0-9.]+) GB 可用空间","Free up about $1 GB of disk space."),
        new Format(@"正在解包 (.+)","Extracting $1")
    };
    // The last part of an error may be an arbitrary path or third-party
    // diagnostic, even if it includes our separators or status suffixes.
    static readonly Format[] Errors = {
        new Format(@"未找到有效的 (.+)","Missing or invalid file $1"),
        new Format(@"复制失败 (.+)","Could not copy $1"),
        new Format(@"第 ([0-9]+) 段音频解码失败 · (.+)","Audio decoding failed in section $1 · $2")
    };

    static string MatchFormat(Format[] formats,string value) {
        foreach(var format in formats){
            string result=format.Translate(value);
            if(result!=null)return result;
        }
        return null;
    }

    // Keep unknown words, external diagnostics and filenames unchanged.
    static string Field(string value) {
        string result;
        string original=value;
        const string limit="（调度受系统限制）",fallback="，已切换 CPU";
        bool constrained=value.EndsWith(limit,StringComparison.Ordinal);
        bool onCpu=value.EndsWith(fallback,StringComparison.Ordinal);
        if(onCpu||constrained)value=value.Substring(0,value.Length-(onCpu?fallback.Length:limit.Length));
        if(!Text.TryGetValue(value,out result))result=MatchFormat(Fields,value);
        if(result==null)return original;
        return onCpu?result+". Using CPU.":constrained?result+" (OS limit)":result;
    }

    const string Dot=" · ";
    static string Line(string value) {
        string diagnostic=MatchFormat(Errors,value);
        if(diagnostic!=null)return diagnostic;
        int split=value.IndexOf(Dot,StringComparison.Ordinal);
        if(split<0)return Field(value);
        var name=value.Substring(0,split).TrimEnd();
        var tail=value.Substring(split+Dot.Length);
        // Language labels and filenames are opaque values. A custom
        // language named like a worker action must not be translated.
        if(name=="已载入本地字幕"||name=="已保存字幕"||name=="复用已识别的对白")
            return Text[name]+Dot+Language(tail);
        if(name=="字幕失败"||name=="GPU 组件准备失败"||name=="模型准备失败")
            return Text[name]+Dot+(MatchFormat(Errors,tail)??Field(tail));
        if(name=="SakuraLLM 7B"||name=="Hy-MT3-7B"){
            int arrow=tail.IndexOf(" → ",StringComparison.Ordinal);
            if(arrow>=0)return name+Dot+tail.Substring(0,arrow+3)+Language(tail.Substring(arrow+3));
        }
        string head=Field(name);
        if(head==name&&name!="SakuraLLM 7B"&&name!="Hy-MT3-7B"&&name!="Sakura-7B"&&name!="Anime Whisper"&&name!="SenseVoiceSmall")
            return value;
        var parts=value.Split(new[]{Dot},StringSplitOptions.None);
        parts[0]=head;
        for(int i=1;i<parts.Length;i++)parts[i]=Field(parts[i].Trim());
        return String.Join(Dot,parts);
    }

    public static string English(string value) {
        if(String.IsNullOrEmpty(value))return value;
        if(value.IndexOf('\n')<0)return Line(value);
        string newline=value.Contains("\r\n")?"\r\n":"\n";
        var lines=value.Split(new[]{newline},StringSplitOptions.None);
        for(int i=0;i<lines.Length;i++)lines[i]=Line(lines[i]);
        return String.Join(newline,lines);
    }
}
