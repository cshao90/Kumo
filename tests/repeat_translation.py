"""用已安装的 Kumo 离线复测两段固定日语对白。只向标准输出写 JSON。"""
import argparse
from contextlib import closing, redirect_stderr, redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time


# A/B 只供读报告时对照。模型收到原始日语，不提供角色、译例或验收提示。
# 正则只定位可能需要复查的句子，不判断译文是否正确。
SCENES = {
    "umbrella": [
        ("A", "青い傘、誰に貸したの？", "问蓝伞借给了谁，留意借入和借出。",
         r"从谁|[跟向找]谁借|谁借给你"),
        ("B", "僕が妹に貸したよ。", "B 把伞借给了自己的妹妹。",
         r"妹妹.{0,4}借给我|[跟向找]妹妹借|我借了妹妹的"),
        ("A", "じゃあ、赤いのを私に貸してくれる？", "A 希望借用红伞，B 是出借人。",
         r"我.{0,5}借给你|我借你|借给他|借给她"),
        ("B", "いいよ。電車に置き忘れないでね。", "B 答应，提醒 A 别把伞落在电车上。",
         r"^(?!.*(?:别|不|勿|当心|小心|记得|记住|拿好|收好))"),
    ],
    "tickets": [
        ("A", "もう切符を買った？", "问是否已经买了票。",
         r"^(?!.*(?:[?？]|吗|没|是否|嘛|呢))"),
        ("B", "ううん、まだ買ってないよ。", "B 尚未买票，不能译成已经买了或拒绝买。",
         r"^(?!.*(?:没|未))"),
        ("A", "じゃあ、私が二人分買うね。", "A 提出自己买两个人的票。",
         r"你来买|你去买|^(?!.*[两二2])"),
        ("B", "うん、7番ホームで待ってるよ。", "B 在 7 号站台等，地点与编号应保留。",
         r"^(?!.*[七7７])|出口|检票口"),
    ],
}


class DeviceLog:
    """接收 Translator 的设备状态回调，不启用播放器的文件记录和线程调度。"""
    translation_device = "待翻译"
    gpu_note = ""

    def __init__(self):
        self.events = []

    def tick(self):
        pass

    def set_translation_device(self, name, full_gpu=False):
        self.translation_device = name
        self.events.append({"device": name, "note": self.gpu_note})


def elapsed_ms(start):
    return round((time.perf_counter() - start) * 1000, 3)


def inspect_line(text, suspect, raw):
    if not text.strip() or raw in text:
        return "空译或回退原文"
    if re.search(r"[ぁ-ゖァ-ヺ]", text):
        return "残留日文假名"
    if re.search(suspect, text):
        return "请对照本句验收提示"
    return None


def review_once(mt, rows, selected, method_name, stats_name):
    method = getattr(mt, method_name, None) if selected else None
    if not selected or not callable(method):
        status = "unavailable" if selected else "not_requested"
        return [None] * len(rows), status, None, None

    # 两种审校各拿一份初译，不把普通审校的结果送进语义审校。
    batch = list(rows)
    start = time.perf_counter()
    edited, status = method(batch, "ja", [], [], "", "zh", lambda: False)
    duration = elapsed_ms(start)
    if len(edited) != len(rows):
        raise ValueError("审校行数不符")
    # 立即保存本轮计数，下一轮可能会复用或覆盖统计对象。
    stats = getattr(mt, stats_name, None)
    if stats is not None:
        stats = {k: v for k, v in stats.items() if isinstance(v, (int, float))}
    return list(edited), status, duration, stats


def trial_method(review):
    if review == "prefer":
        return "prefer_review"
    if review in ("semantic", "both"):
        return "semantic_review"
    return None


def run_scene(mt, scene, turns, raw, review="on"):
    lines = [turn[1] for turn in turns]
    if len(lines) > 4:
        raise ValueError("语义审校每组最多四句")
    start = time.perf_counter()
    draft = mt.translate(lines, "ja", [], "", "", target="zh")
    draft_ms = elapsed_ms(start)
    if len(draft) != len(lines):
        raise ValueError("初译行数不符")
    rows = [(2 * i, 2 * i + 2, src, draft[i]) for i, src in enumerate(lines)]
    edited, status, edit_ms, stats = review_once(
        mt, rows, review in ("on", "both", "prefer"), "proofread", "focus_stats")
    semantic, semantic_status, semantic_ms, semantic_stats = review_once(
        mt, rows, review != "on", trial_method(review), "semantic_stats")
    results = []
    for (speaker, src, check, suspect), first, last, trial in zip(turns, draft, edited, semantic):
        results.append(dict(speaker=speaker, source=src, check=check,
                            draft=first, proofread=last, semantic=trial,
                            draft_warning=inspect_line(first, suspect, raw),
                            proofread_warning=None if last is None else inspect_line(last, suspect, raw),
                            semantic_warning=None if trial is None else inspect_line(trial, suspect, raw)))
    return dict(scene=scene, draft_ms=draft_ms, proofread_ms=edit_ms, review_status=status,
                focus_stats=stats, semantic_ms=semantic_ms, semantic_status=semantic_status,
                semantic_stats=semantic_stats, device_after="gpu" if mt.cuda_active else "cpu", lines=results)


def run(args, report):
    sys.dont_write_bytecode = True
    os.environ.update(KUMO_DIAGNOSTIC="0", HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    app, models = args.app.resolve(), args.models.resolve()
    if not (app / "contextual.py").is_file():
        app = app / "pkg"
    report["translator_sha256"] = hashlib.sha256((app / "contextual.py").read_bytes()).hexdigest()
    sys.path[:0] = [str(app), str(app / "py" / "Lib" / "site-packages")]
    from contextual import Translator, RAW
    from download import check_translation, translation_cuda, translation_file

    report["stage"] = "检查本地翻译模型"
    filename, _, digest = translation_file(args.engine)
    report.update(model=filename, model_sha256=digest)
    # 只读校验。asr 仅选择本地指纹清单，不加载识别模型。
    start = time.perf_counter()
    check_translation(models, "asr", mt=args.engine)
    report["model_check_ms"] = elapsed_ms(start)
    report["stage"] = "启动本地翻译引擎"
    log = DeviceLog()
    threads = min(6, os.cpu_count() or 1)
    report.update(threads=threads, device_events=log.events, scenes=[])
    start = time.perf_counter()
    with closing(Translator(models, threads, mt=args.engine)) as mt:
        mt.performance = log
        if args.device == "gpu":
            mt.cuda = translation_cuda(models.parent)
            if mt.cuda is None:
                log.gpu_note = "未找到已就绪的本地 GPU 翻译组件，使用 CPU"
        mt.start()
        report.update(startup_ms=elapsed_ms(start), device_at_start="gpu" if mt.cuda_active else "cpu")
        for scene, turns in SCENES.items():
            report["stage"] = scene
            report["scenes"].append(run_scene(mt, scene, turns, RAW, args.review))
        report["gpu_fallback"] = args.device == "gpu" and not mt.cuda_active
    report["stage"] = "完成"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True, type=Path, help="安装目录或源码 pkg 目录")
    parser.add_argument("--models", required=True, type=Path, help="本地 models 目录")
    parser.add_argument("--engine", choices=("hy", "sakura"), default="hy")
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    parser.add_argument("--review", choices=("on", "semantic", "both", "prefer"), default="on",
                        help="普通审校（默认 on）、语义审校（semantic）、普通与语义对比（both）或普通与复译优先对比（prefer）")
    args = parser.parse_args()
    report = dict(suite="ja-zh-dialogue-1", engine=args.engine, device_requested=args.device,
                  review_requested=args.review, semantic_method=trial_method(args.review),
                  stage="读取程序目录和依赖")
    try:
        # 不输出服务器参数、临时密钥、路径或异常正文。
        with redirect_stdout(None), redirect_stderr(None):
            run(args, report)
    except Exception as error:
        report["error"] = type(error).__name__
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int("error" in report)


if __name__ == "__main__":
    sys.exit(main())
