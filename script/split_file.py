# -*- coding: utf-8 -*-
"""split_file.py — 解析单份问询回复 txt，输出问题级案例（监管问题 + 对应回复正文）。

这是 parse_corpus.py 的便捷入口，适合只想"提取问题、切分回复"的研究用途，
不需要跑全库索引/增量机制。

用法:
    python -X utf8 split_file.py 路径/某份回复.txt
    python -X utf8 split_file.py 路径/某份回复.txt --out cases.jsonl
    python -X utf8 split_file.py 路径/某份回复.txt --root 语料根目录

输入 txt 约定（与本库一致）:
  - 开头可有若干 frontmatter 行: 【源文件】… / 【标题】… / 【项目】…
  - 正文用 [第 N/M 页] 标记页码（用于回溯原 PDF 页码范围）
  - 目录层级建议为 交易所/板块/年份/项目目录/文件名.txt（--root 指向"交易所"的上一级）

输出: 每案例一行 JSON，含 case_id / question_no / question_title /
      question_text（监管问题原文）/ reply_text（对应回复正文）/
      page_start / page_end / parse_mode / split_confidence 等字段。
"""
import argparse
import io
import json
import os
import sys

import parse_corpus as PC


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("txt", help="待解析的问询回复 txt 文件路径")
    ap.add_argument("--root", default=None, help="语料根目录（用于生成规范 source_rel）")
    ap.add_argument("--out", default=None, help="输出 JSONL 路径；缺省打印到 stdout")
    a = ap.parse_args()

    path = os.path.abspath(a.txt)
    if not os.path.isfile(path):
        sys.exit("文件不存在: %s" % path)
    if a.root:
        rel = os.path.relpath(path, os.path.abspath(a.root)).replace("\\", "/")
    else:
        # 无 root 时合成一个四级 rel，保证 doc_meta 能解析出项目/交易所占位
        parent = os.path.basename(os.path.dirname(path)) or "项目"
        rel = "UNKNOWN/未知/0/%s/%s" % (parent, os.path.basename(path))

    cases, mode, queue = PC.parse_file(path, rel)
    ctr = {}
    rows = []
    for c in cases:
        c["case_id"] = PC.case_id_of(c, ctr)
        rows.append(c)

    if a.out:
        with io.open(a.out, "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("解析模式 %s | 案例 %d 条 → %s" % (mode, len(rows), a.out))
    else:
        for r in rows:
            print(json.dumps(r, ensure_ascii=False))
    if queue:
        sys.stderr.write("人工复核队列 %d 条:\n" % len(queue))
        for q in queue:
            sys.stderr.write("  " + json.dumps(q, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
