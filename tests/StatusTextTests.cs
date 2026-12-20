using System;
using System.IO;
using System.Text.RegularExpressions;

// Exercise protocol samples without starting the player or changing UI settings.
class StatusTextTests {
    static int checks;
    static void Check(string expected,string actual) {
        if(expected!=actual)throw new Exception("Expected "+expected+", got "+actual);
        checks++;
    }
    static void Message(string raw,string english) {
        Check(english,StatusText.English(raw));
        Check(english,StatusText.English(english));
    }
    public static int Main() {
        Message("加载 Turbo 和 SenseVoiceSmall","Loading Turbo and SenseVoiceSmall");
        Message("SenseVoiceSmall · 检查本地文件","SenseVoiceSmall · Checking local files");
        Message("日语增强仅支持日语识别","Japanese Enhanced supports Japanese speech only.");
        Check(null,StatusText.Language(null));
        Check("Auto",StatusText.Language("自动识别"));
        Check("Chinese",StatusText.Language("中文"));
        Check("Simplified Chinese",StatusText.Language("简体中文"));
        Check("Traditional Chinese",StatusText.Language("繁體中文"));
        Check("Original (no translation)",StatusText.Language("原文（不翻译）"));
        Check("Icelandic",StatusText.Language("Icelandic"));
        Check("Wolof",StatusText.Language("Wolof"));
        Check("冰岛语",StatusText.Language("冰岛语"));
        // Preset names are plain strings. Read from the source tree to
        // detect drift without adding a JSON dependency to this test.
        var labels=Regex.Matches(File.ReadAllText("pkg/targets.json"),":\\s*\"([^\"]+)\"");
        if(labels.Count<52)throw new Exception("Missing target names.");
        foreach(Match m in labels){
            var raw=m.Groups[1].Value;
            string english=StatusText.Language(raw);
            if(raw==english||Regex.IsMatch(english,"[一-鿿]"))throw new Exception("Missing preset "+raw);
            Message("已保存字幕 · "+raw,"Subtitles saved · "+english);
        }

        Message(null,null);
        Message("","");
        Message("暂停全速 · GPU 识别 · GPU 翻译 33/33 层\n识别 14.30× · 翻译 0.89× · 预计剩余 133:02",
                "Paused, full speed · GPU speech · GPU translation 33/33 layers\nSpeech 14.30× · Translation 0.89× · ETA 133:02");
        Message("播放流畅 · CPU 识别 · CPU 翻译（GPU 回退）（调度受系统限制）\r\n识别 <0.01× · 翻译 — · 剩余时间估算中",
                "Playing · CPU speech · CPU translation (fallback) (OS limit)\r\nSpeech <0.01× · Translation — · Estimating time left");
        Message("节能 · 读取本地字幕 · 已就绪\n识别 — · 字幕已完成",
                "Eco · Local subtitles · Ready\nSpeech — · Subtitles complete");
        Message("语音识别 · 第 3 / 200 段","Transcribing · Section 3/200");
        Message("已完成 123 / 678 段","123/678 sections complete");
        Message("识别进度  10 / 11 段  ·  90%  ·  双片段识别","Transcribed 10/11 · 90% · 2 in parallel");
        Message("识别进度  1 / 200 段  ·  0%  ·  3 段并行识别","Transcribed 1/200 · 0% · 3 in parallel");
        Message("识别进度待统计","Waiting for transcription progress");
        Message("GPU 已协助 18 段  ·  GPU 正在优先翻译","GPU assisted 18 sections · GPU prioritizes translation");
        Message("GPU 引擎退出 0xC0000123，已切换 CPU","GPU engine exited with 0xC0000123. Using CPU.");
        Message("显存分配失败，已切换 CPU","VRAM allocation failed. Using CPU.");
        Message("GPU 双片段识别中断，改为单片段识别","GPU now transcribes one section at a time.");
        Message("并行预读  ·  译文 87 句  ·  审后可连续播放 1:31","Parallel · 87 translated lines · Reviewed buffer 1:31");
        Message("缓冲中  ·  原文 1 句  ·  可连续播放 0:01","Buffering · 1 original line · Buffered 0:01");
        Message("字幕就绪后显示已生成句数和可连续播放时长","Subtitle count and buffered time will appear here.");
        Message("正在准备性能统计","Preparing performance data");
        Message("审校 14 / 18 批  ·  回退 2 批  ·  1.2 秒  ·  独立复译 15 句 · 改动 4 句 · 正在复译优先第 15 批",
                "Review 14/18 · Fallback 2 · 1.2 s · Retranslated 15 · Edited 4 · Retranslating batch 15");
        Message("审校结束，2 批保留初译","Review complete. Kept 2 draft batches.");
        Message("正在语义审校第 8 批","Checking context for batch 8");
        Message("已保存 · 1 句暂用原文，重新加载可重试","Saved · 1 untranslated line. Reload to retry.");
        Message("已保存 · 13 句暂用原文，重新加载可重试","Saved · 13 untranslated lines. Reload to retry.");
        Message("复用已识别的对白 · 希伯来语","Reusing transcript · Hebrew");
        Message("已载入本地字幕 · 原文（不翻译）","Local subtitles loaded · Original (no translation)");
        Message("SakuraLLM 7B · ja → 繁體中文","SakuraLLM 7B · ja → Traditional Chinese");
        Message("Hy-MT3-7B · en → 冰岛语","Hy-MT3-7B · en → 冰岛语");
        Message("已载入本地字幕 · 已完成","Local subtitles loaded · 已完成");
        Message("Anime Whisper · 连接中断，重试 4/7","Anime Whisper · Reconnecting 4/7");
        Message("Sakura-7B · 校验文件","Sakura-7B · Verifying files");
        Message("语音模型 · 75.2 / 384.5 MB","Speech model · 75.2 / 384.5 MB");
        Message("GPU 组件 · 正在解包 cuBLAS · 91%","GPU components · Extracting cuBLAS · 91%");
        Message("兼容 CUDA 运行库 · 校验文件 · 99%","CUDA runtime · Verifying files · 99%");
        Message("GPU 组件准备失败 · 下载失败 HTTP 503","GPU setup failed · Download failed (HTTP 503)");
        Message("模型准备失败 · 存储空间不足，还需要约 2.50 GB 可用空间","Model setup failed · Free up about 2.50 GB of disk space.");
        Message(@"模型准备失败 · 未找到有效的 C:\模型 · 已完成\GPU 翻译.gguf",@"Model setup failed · Missing or invalid file C:\模型 · 已完成\GPU 翻译.gguf");
        Message(@"字幕失败 · 第 2 段音频解码失败 · C:\视频\已完成.mp4",@"Subtitles failed · Audio decoding failed in section 2 · C:\视频\已完成.mp4");
        Message("字幕失败 · [Errno 2] 文件 · 语音识别","Subtitles failed · [Errno 2] 文件 · 语音识别");
        Message("未找到有效的 已完成 · 语音识别","Missing or invalid file 已完成 · 语音识别");
        Message("字幕失败 · 第 5 段音频解码失败 · xx，已切换 CPU","Subtitles failed · Audio decoding failed in section 5 · xx，已切换 CPU");
        Message("字幕已就绪.mkv","字幕已就绪.mkv");
        Message("自定义 · 已完成","自定义 · 已完成");
        Message("实际字幕里有语音识别和审校","实际字幕里有语音识别和审校");
        Message("GPU Δ 2/3 · decoder 5.19","GPU Δ 2/3 · decoder 5.19");
        Console.WriteLine("PASS "+checks+" status, language, device, progress and diagnostic checks");
        return 0;
    }
}
