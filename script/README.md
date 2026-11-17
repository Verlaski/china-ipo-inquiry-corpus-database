# script/ — 监管问题提取与回复切分（学术共享版）

本目录提供 China IPO Inquiry Corpus 用于**从问询回复文件中提取监管问题、切分对应回复正文**的解析代码，供非商业学术研究使用。代码采用 **MIT 许可**（见 `LICENSE`）；仓库 `data/` 下的数据集另行采用 CC BY-NC-SA 4.0。使用与传播请注明来源。

> 这里只包含"解析与切分"部分，不含摘要生成、主题映射等下游 LLM 管线。方法说明与**已知但尚未修复的缺陷**见 [`METHOD.md`](METHOD.md)，欢迎社区提交修复。

## 目录内容

| 文件 | 说明 |
|---|---|
| `parse_corpus.py` | 核心解析器（生产代码快照，路径已改为可移植）。含标题族识别、问题—回复切分、子问/回复内部标题判别、结构门禁队列 |
| `split_file.py` | 便捷入口：解析**单份** txt，输出问题级案例 JSONL，无需全库索引 |
| `config/settings.json` | 最小配置（语料目录、PDF 路径映射、范围分类） |
| `METHOD.md` | 自然语言方法说明 + 已识别未修复缺陷 + 社区修复指引 |
| `LICENSE` | MIT 许可 |

仅依赖 Python 3 标准库，无第三方包。

## 输入约定

输入为交易所披露 PDF 转出的纯文本 `.txt`，与本库一致：

- 开头可有若干 frontmatter 行：`【源文件】…`、`【标题】…`、`【项目】…`；
- 正文用 `[第 N/M 页]` 标记页码（用于回溯原 PDF 的页码范围）；
- 目录层级建议为 `交易所/板块/年份/项目目录/文件名.txt`。

## 快速开始

解析单份文件（最常用）：

```bash
python -X utf8 split_file.py 路径/某份回复.txt --out cases.jsonl
# 若保持四级目录结构，可用 --root 指向"交易所"的上一级，生成规范 source_rel：
python -X utf8 split_file.py 路径/某份回复.txt --root 语料根目录 --out cases.jsonl
```

全库批量解析（可选）：

```bash
# 把 txt 放到 corpus-txt/ 下，或用环境变量指定语料目录
set IPO_CORPUS_TXT=你的语料目录      # Windows；Linux/macOS 用 export
python -X utf8 parse_corpus.py
# 输出 data/cases_raw.jsonl；--trial N 试跑、--restart 全量重建
```

## 输出字段（每案例一行 JSON）

`case_id`、`question_no`、`question_title`、`question_text`（监管问题原文）、`reply_text`（对应回复正文）、`page_start`/`page_end`（PDF 页码范围）、`parse_mode`（标题族 A/B/C/CN/D）、`split_confidence`、`source_rel` 等。被判定为"答复内部小标题/题干子问"而并回真题的，会写入人工复核队列（`parse_review_queue.jsonl`，reason=`answer_subheading_merged`）。

## 重要提醒

这套方法是**结构规则 + 人工复核**，不是全自动黑盒，仍存在已知误切（详见 `METHOD.md` 缺陷清单）。学术使用请务必保留**抽样回原文校验**这一步，不要直接把切分结果当作无误标注。
