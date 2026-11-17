# -*- coding: utf-8 -*-
"""
parse_corpus.py — 把问询回复 txt 解析为问题级案例（监管问题 + 对应回复正文）。

学术共享版（MIT）。方法说明与已知缺陷见同目录 METHOD.md。
输入语料目录由环境变量 IPO_CORPUS_TXT 或 config/settings.json 指定；
输出默认落在脚本所在目录的 data/、state/、logs/（可用 IPO_PARSE_ROOT 覆盖）。

用法:
    python -X utf8 parse_corpus.py                # 全量/续跑
    python -X utf8 parse_corpus.py --trial 30     # 试跑（输出 trial 文件，不写 state）
    python -X utf8 parse_corpus.py --restart      # 忽略已有 index 全量重建
单份文件解析请用 split_file.py。
"""
import argparse
import io
import json
import os
import re
import time
from collections import Counter

# 可移植路径：默认以本脚本所在目录为根；可用环境变量覆盖。
#   IPO_PARSE_ROOT   输出/状态/日志根目录（默认 = 脚本所在目录）
#   IPO_CORPUS_TXT   待解析 txt 语料目录（默认 = 根目录下 corpus-txt）
ROOT = os.environ.get("IPO_PARSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
_cfg_path = os.path.join(ROOT, "config", "settings.json")
SETTINGS = (json.load(io.open(_cfg_path, encoding="utf-8"))
            if os.path.isfile(_cfg_path) else {})
CORPUS = os.environ.get("IPO_CORPUS_TXT") or SETTINGS.get("corpus_txt") or os.path.join(ROOT, "corpus-txt")
PDF_ROOT_MAP = SETTINGS.get("pdf_prefix_map", {})
STATE_DIR = os.path.join(ROOT, "state")
DATA_DIR = os.path.join(ROOT, "data")
LOG_DIR = os.path.join(ROOT, "logs")

PAGE_MARK = re.compile(r"^\[第 (\d+)/(\d+) 页\]\s*$")
TOC_LINE = re.compile(r"[…]{2,}|\.{6,}")
FM_LINE = re.compile(r"^【(源文件|标题|项目)】(.*)$")
NOISE = re.compile(r"^\s*(\d+(-\d+)+|\d+)\s*$")  # 页眉页码行：8-1-3 / 1-2 / 纯数字

HEAD_PATTERNS = {
    "A": re.compile(r"^\s*问题\s*(\d+)(?:\.(\d+))?\s*[\.、．：:]?\s*(\S.*)?$"),
    "B": re.compile(r"^\s*问题([一二三四五六七八九十]+)\s*[、．\.：:]?\s*(.*)$"),
    "C": re.compile(r"^\s*(\d+)\s*[\.、．]\s*(关于\S.*)$"),
    "CN": re.compile(r"^\s*([一二三四五六七八九十]+)、\s*(关于\S.*)$"),
}
CN_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
          "十一": 11, "十二": 12, "十三": 13, "十四": 14, "十五": 15, "十六": 16, "十七": 17,
          "十八": 18, "十九": 19, "二十": 20}

SEP_EXPLICIT = re.compile(r"^\s*(【回复】|回复[：:]|问题回复|【答】|答[：:])\s*$")
SEP_STRUCT = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+\s*[、．\.]|（[一二三四五六七八九十]+）|\(\s*[一二三四五六七八九十]+\s*\)"
    r"|\d+\s*[、．\.])?\s*(发行人(?:及(?:保荐机构|保荐人|中介机构|各中介机构)?)?(?:的)?(?:说明|回复|补充说明)"
    r"|保荐机构(?:及发行人)?(?:的)?(?:回复|核查意见)|申报会计师(?:回复|核查)?|会计师回复|发行人律师(?:回复)?|核查意见)\s*$")
Q_START = re.compile(r"^\s*(请(?:发行人|保荐机构|申报会计师|发行人律师)|根据申报材料|申报材料显示"
                     r"|根据.{0,30}(?:落实函|问询函|审核函))")
BODY_START = re.compile(r"^\s*(?:[一二三四五六七八九十]+\s*[、．\.]|（[一二三四五六七八九十]+）"
                        r"|\(\s*[一二三四五六七八九十]+\s*\)|\d+\s*[、．\.]|[①②③④⑤⑥⑦⑧⑨⑩])\s*\S")

CLASS_PATTERNS = [  # 顺序敏感
    ("update_version", re.compile(r"更新版|财务数据更新")),
    ("lawyer", re.compile(r"法律意见|律师")),
    ("accountant", re.compile(r"会计师|8-2|审计")),
    ("main", re.compile(r"8-1|发行人及保荐机构|发行人及中介机构|发行人和保荐机构|发行人与保荐机构"
                        r"|发行人与保荐人|保荐人回复意见|回复报告|回复意见")),
]
LLM_CLASSES = set(SETTINGS.get("v1_scope", {}).get("process_llm", ["main"]))


def make_logger(trial):
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, "parse_trial.log" if trial else "parse_%s.log" % time.strftime("%Y%m%d"))
    fh = io.open(path, "a", encoding="utf-8")

    def log(msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        print(line)
        fh.write(line + "\n")
        fh.flush()
    return log


def filename_title(path):
    fn = os.path.basename(path)
    return re.sub(r"^\d+_([0-9a-f]+|\d+)_", "", fn)[:-4]


def classify(path):
    t = filename_title(path)
    for name, pat in CLASS_PATTERNS:
        if pat.search(t):
            return name
    return "other"


def file_id_seg(path):
    fn = os.path.basename(path)
    m = re.match(r"^\d+_([0-9a-f]+|\d+)_", fn)
    seg = m.group(1) if m else "x"
    return seg[:8] if len(seg) > 12 else seg


def map_pdf(src):
    for old, new in PDF_ROOT_MAP.items():
        if src.startswith(old):
            p = new + src[len(old):]
            return p if os.path.isfile(p) else None
    return src if src and os.path.isfile(src) else None


def read_doc(path):
    with io.open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    lines = text.splitlines()
    fm, i = {}, 0
    while i < min(6, len(lines)):
        m = FM_LINE.match(lines[i].strip())
        if m:
            fm[m.group(1)] = m.group(2).strip()
            i += 1
        else:
            break
    body, page = [], 0
    for ln in lines[i:]:
        pm = PAGE_MARK.match(ln.strip())
        if pm:
            page = int(pm.group(1))
            continue
        body.append((ln, page))
    return fm, body


def find_headings(body, family):
    pat = HEAD_PATTERNS[family]
    heads = []
    for idx, (ln, _pg) in enumerate(body):
        s = ln.strip()
        if not s or TOC_LINE.search(s) or NOISE.match(s):
            continue
        m = pat.match(ln)
        if not m:
            continue
        if family == "A":
            title = (m.group(3) or "").strip()
            if len(s) > 80 and not title.startswith("关于"):
                continue
            key = (int(m.group(1)), int(m.group(2)) if m.group(2) else None)
            if key[1] is None and not title:
                continue  # 裸"问题N"多为正文引用行而非真标题，由 bare_majors 兜底记录
        elif family == "B":
            if len(s) > 80:
                continue
            key, title = (CN_MAP.get(m.group(1), 999), None), (m.group(2) or "").strip()
        else:
            title = m.group(2).strip()
            if len(s) > 80:
                continue
            key = (CN_MAP.get(m.group(1), 999) if family == "CN" else int(m.group(1)), None)
        heads.append((idx, key, title))
    return heads


def order_key(fam, key):
    """统一比较键：(大序号, 子序号)。父级/无子号取 0。"""
    maj = key[0]
    minor = key[1] if key[1] is not None else 0
    return (maj, minor)


def has_question_evidence(body, start, end):
    """标题之后的段落里是否出现问句特征（说明它确实是监管问题而非答复小标题）。"""
    for j in range(start + 1, min(end, start + 40)):
        ln = (body[j][0].strip() or body[j][0])
        if Q_START.match(ln):
            return True
    return False


def enforce_question_order(fam, heads, body):
    """同一份文件内题号不应重复或回退。

    编号不回退（与上一接受标题同号或更小）本身即结构异常；只有当它后面
    也**没有问句特征**时，才判定为答复内部小标题/正文引用行并抑制（文本并入前一案例）。
    编号异常但带问句证据的，保留为案例同时登记待人工复核，避免误并真题目。
    返回 (accepted, suppressed, backslide)。
    """
    accepted, suppressed, backslide = [], [], []
    last = None
    n = len(body)
    for pos, h in enumerate(heads):
        idx, key, title = h
        k = order_key(fam, key)
        nxt = heads[pos + 1][0] if pos + 1 < len(heads) else n
        if last is not None and k <= last:
            if not has_question_evidence(body, idx, nxt):
                suppressed.append(h)
                continue
            backslide.append(h)
        last = k
        accepted.append(h)
    return accepted, suppressed, backslide


def pick_family(body):
    best = None
    for fam in ("A", "B", "C", "CN"):
        heads = find_headings(body, fam)
        if len(heads) < 2:
            continue
        majors = [h[1][0] for h in heads]
        inc = sum(1 for a, b in zip(majors, majors[1:]) if b >= a)
        if len(majors) >= 2 and inc >= len(majors) * 0.7:
            if best is None or len(heads) > len(best[1]):
                best = (fam, heads)
        if fam == "A" and best:
            break
    return best


def clean_lines(block):
    return [s for ln, _ in block for s in [ln.strip()] if s and not NOISE.match(s)]


def find_sep(block):
    """块内找回复分隔行（标题行之后的前 500 行）。返回 (idx, 'explicit'|'struct') 或 (None, None)。"""
    for j in range(1, min(len(block), 500)):
        ln = block[j][0].strip() or block[j][0]
        if TOC_LINE.search(ln) or ln.lstrip().startswith("请"):
            continue  # "请发行人说明"是问题句不是回复分隔
        if SEP_EXPLICIT.match(ln):
            return j, "explicit"
        if SEP_STRUCT.match(ln):
            return j, "struct"
    return None, None


def extract_qr(block):
    """返回 (question_text, reply_text, confidence, heuristic)。block[0] 为标题行。"""
    sep, kind = find_sep(block)
    if sep is not None:
        q = "\n".join(clean_lines(block[1:sep]))
        r = "\n".join(clean_lines(block[sep + 1:]))
        return q, r, "high", False
    q_start = None
    for j in range(1, min(len(block), 400)):
        ln = block[j][0].strip() or block[j][0]
        if Q_START.match(ln):
            q_start = j
            break
    if q_start is None:
        return "", "\n".join(clean_lines(block[1:])), "low", True
    q_end = len(block)
    for j in range(q_start + 1, len(block)):
        if BODY_START.match(block[j][0]):
            q_end = j
            break
    else:
        q_end = min(q_start + 40, len(block))
    q = "\n".join(clean_lines(block[1:q_end]))
    r = "\n".join(clean_lines(block[q_end:]))
    return q, r, "medium", True


def doc_meta(fm, path, rel):
    parts = rel.split("/")
    proj_dir = parts[-2]
    fname = parts[-1]
    fn_date = fname[:8]
    disc = ("%s-%s-%s" % (fn_date[:4], fn_date[4:6], fn_date[6:8])
            if re.match(r"^\d{8}_", fname) else None)
    t = filename_title(path)
    if "上市委" in t or "审议意见" in t:
        doc_type, rnd = "上市委审议意见落实函回复", "上市委"
    elif "落实" in t:
        doc_type, rnd = "审核中心意见落实函回复", "落实"
    elif "第二轮" in t:
        doc_type, rnd = "审核问询函回复", "第二轮"
    elif "第三轮" in t:
        doc_type, rnd = "审核问询函回复", "第三轮"
    else:
        doc_type, rnd = "审核问询函回复", "首轮"
    cls = classify(path)
    resp = {"accountant": "会计师事务所", "lawyer": "律师事务所"}.get(cls, "发行人及保荐机构/中介机构")
    proj_m = re.match(r"^(.*)\s+\((SSE|SZSE)/(.+?)/(\d{8})\)$", fm.get("项目", ""))
    return {
        "project": proj_m.group(1) if proj_m else proj_dir.rsplit("_", 1)[0],
        "proj_dir": "/".join(parts[:-1]), "proj_dir_name": proj_dir,
        "exchange": parts[0], "board": parts[1], "year": int(parts[2]),
        "disclosure_date": disc, "doc_type": doc_type, "round": rnd, "respondent": resp,
        "parse_class": cls, "v1_scope": cls in LLM_CLASSES,
        "source_rel": rel, "source_txt": path, "source_pdf": map_pdf(fm.get("源文件", "")),
    }


def parse_file(path, rel):
    """返回 (cases, mode, queue_entries)。"""
    fm, body = read_doc(path)
    meta = doc_meta(fm, path, rel)
    queue = []
    res = pick_family(body)
    if res is None:
        idxs = [i for i, (ln, _) in enumerate(body) if Q_START.match((ln.strip() or ln))]
        if not idxs:
            return [], "FAIL", [dict(file=rel, reason="no_heading_no_single_q")]
        q0 = idxs[0]
        blk = body[q0:]
        sep, kind = find_sep([( "", blk[0][1] )] + blk[1:])  # 让块首行视为标题行参与定位
        sep = sep - 1 if sep is not None else None
        if sep is not None and sep > 0:
            q = "\n".join(clean_lines(blk[:sep]))
            r = "\n".join(clean_lines(blk[sep + 1:]))
            conf = "high" if kind else "medium"
            heur = False
        else:
            q = "\n".join(clean_lines(blk[:30]))
            r = "\n".join(clean_lines(blk[30:]))
            conf, heur = "medium", True
        case = dict(meta, parse_mode="D", is_single_question=True,
                    question_no=None, question_title=None, parent_intro=None,
                    question_text=q or "\n".join(clean_lines(body[q0:q0 + 30])),
                    reply_text=r, page_start=body[q0][1] or None, page_end=body[-1][1] or None,
                    split_confidence=conf, split_heuristic=heur)
        case["reply_chars"] = len(case["reply_text"])
        return [case], "D", queue

    fam, heads = res
    heads, suppressed, backslide = enforce_question_order(fam, heads, body)
    for idx, key, title in suppressed:
        queue.append({"file": rel, "reason": "answer_subheading_merged",
                      "question_no": str(order_key(fam, key)[0]),
                      "title": (title or "")[:40], "line": idx,
                      "page": body[idx][1] or None})
    for idx, key, title in backslide:
        queue.append({"file": rel, "reason": "question_no_abnormal",
                      "question_no": str(order_key(fam, key)[0]),
                      "title": (title or "")[:40], "line": idx,
                      "page": body[idx][1] or None})
    n = len(body)
    cases = []
    i = 0
    while i < len(heads):
        idx, key, title = heads[i]
        # 该标题的块尾 = 下一标题；A 族父级需判断是否聚合子问题
        nxt = heads[i + 1][1] if i + 1 < len(heads) else None
        if fam == "A" and key[1] is None and nxt and nxt[0] == key[0] and nxt[1] is not None:
            # 收集该 major 全部子标题
            j = i + 1
            while j < len(heads) and heads[j][1][0] == key[0] and heads[j][1][1] is not None:
                j += 1
            kid_slice = heads[i + 1:j]
            block_end = heads[j][0] if j < len(heads) else n
            good = 0
            kid_blocks = []
            for k in range(i + 1, j):
                s_idx, _skey, _st = heads[k]
                e_idx = heads[k + 1][0] if k + 1 < j else block_end
                blk = body[s_idx:e_idx]
                kid_blocks.append(blk)
                sep, _ = find_sep(blk)
                if sep is not None and sep < 100:
                    good += 1
                elif any(Q_START.match((ln.strip() or ln)) for ln, _ in blk[:60]):
                    good += 1
            ratio = good / max(1, len(kid_blocks))
            parent_intro = "\n".join(clean_lines(body[idx + 1:heads[i + 1][0]]))[:500] or None
            if ratio < 0.6:
                # 拆分不可靠 → 父级整体一个案例
                queue.append({"file": rel, "reason": "subq_split_low_confidence",
                              "question_no": str(key[0])})
                q, r, conf, heur = extract_qr(body[idx:block_end])
                conf = "low"
                cases.append(_case(meta, fam, str(key[0]), title, None, q, r,
                                   body[idx], body[block_end - 1], conf, heur, parent_intro=None))
                i = j
                continue
            for kk, blk in enumerate(kid_blocks):
                _s, skey, stitle = heads[i + 1 + kk]
                q, r, conf, heur = extract_qr(blk)
                cases.append(_case(meta, fam, "%d.%d" % (skey[0], skey[1]), stitle or None,
                                   None, q, r, blk[0], blk[-1], conf, heur, parent_intro))
            i = j
            continue
        end = heads[i + 1][0] if i + 1 < len(heads) else n
        blk = body[idx:end]
        q, r, conf, heur = extract_qr(blk)
        qno = str(key[0]) if fam in ("A", "C", "B", "CN") else None
        cases.append(_case(meta, fam, qno, title or None, None, q, r,
                           blk[0], blk[-1], conf, heur, None))
        i += 1
    return cases, fam, queue


def _case(meta, fam, qno, qtitle, _x, q, r, first_cell, last_cell, conf, heur, parent_intro):
    c = dict(meta)
    c.update({
        "parse_mode": fam, "is_single_question": False,
        "question_no": qno, "question_title": qtitle,
        "parent_intro": parent_intro,
        "question_text": q, "reply_text": r, "reply_chars": len(r),
        "page_start": first_cell[1] or None, "page_end": last_cell[1] or None,
        "split_confidence": conf, "split_heuristic": heur,
    })
    return c


def case_id_of(case, counter):
    seg = file_id_seg(case["source_txt"])
    base = "%s-%s-Q%s" % (case["proj_dir_name"], seg, case["question_no"] or "0")
    n = counter[base] = counter.get(base, 0) + 1
    return base if n == 1 else "%s#%d" % (base, n)


def load_index():
    p = os.path.join(STATE_DIR, "source_index.jsonl")
    idx = {}
    if os.path.isfile(p):
        for ln in io.open(p, encoding="utf-8"):
            if ln.strip():
                d = json.loads(ln)
                idx[d["source_rel"]] = d
    return idx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trial", type=int, default=0, help="试跑 N 个文件，输出 trial 文件")
    ap.add_argument("--reparse", default=None,
                    help="给定清单文件（每行一个 source_rel），强制重新解析这些文件（规则修复后局部重跑）")
    ap.add_argument("--restart", action="store_true")
    args = ap.parse_args()
    trial_n = args.trial
    trial = trial_n > 0
    log = make_logger(trial)
    for d in (STATE_DIR, DATA_DIR):
        os.makedirs(d, exist_ok=True)

    files = []
    for root, _dirs, fns in os.walk(CORPUS):
        for fn in fns:
            if fn.endswith(".txt"):
                files.append(os.path.join(root, fn))
    files.sort()
    rels = [os.path.relpath(p, CORPUS).replace("\\", "/") for p in files]

    index = {} if (args.restart or trial) else load_index()
    out_cases = os.path.join(DATA_DIR, "trial_cases_raw.jsonl" if trial else "cases_raw.jsonl")
    out_queue = os.path.join(DATA_DIR, "trial_review_queue.jsonl" if trial else "parse_review_queue.jsonl")
    out_index = os.path.join(STATE_DIR, "source_index.jsonl")
    out_skipped = os.path.join(STATE_DIR, "skipped_updates.jsonl")

    # 若存在指纹变化的已解析文件，需从 cases_raw 中剔除旧案例
    todo = []
    changed = set()
    for p, rel in zip(files, rels):
        st = os.stat(p)
        fp = "%d:%d" % (st.st_size, st.st_mtime_ns)
        if not trial and rel in index and index[rel]["fingerprint"] == fp:
            continue
        todo.append((p, rel, fp))
        if rel in index:
            changed.add(rel)
    if args.reparse and not trial:
        rel2path = dict(zip(rels, files))
        forced = [x.strip().replace("\\", "/") for x in io.open(args.reparse, encoding="utf-8") if x.strip()]
        present = {rel for _p, rel, _fp in todo}
        added = 0
        for rel in forced:
            if rel not in rel2path:
                log("reparse skip (not found): %s" % rel)
                continue
            changed.add(rel)
            if rel not in present:
                st = os.stat(rel2path[rel])
                todo.append((rel2path[rel], rel, "%d:%d" % (st.st_size, st.st_mtime_ns)))
                present.add(rel)
            added += 1
        log("forced reparse files=%d" % added)
        todo.sort(key=lambda x: x[1])
    if trial:
        stride = max(1, len(todo) // trial_n)
        todo = todo[::stride][:trial_n]  # 跨板块/年份均匀抽取试跑
    log("total=%d to_parse=%d changed=%d" % (len(files), len(todo), len(changed)))

    if changed and not trial:
        tmp = out_cases + ".tmp"
        kept = 0
        with io.open(out_cases, encoding="utf-8") as fi, io.open(tmp, "w", encoding="utf-8") as fo:
            for ln in fi:
                if ln.strip():
                    d = json.loads(ln)
                    if d["source_rel"] not in changed:
                        fo.write(ln)
                        kept += 1
        os.replace(tmp, out_cases)
        if os.path.isfile(out_queue):
            with io.open(out_queue, encoding="utf-8") as f:
                q_lines = [ln for ln in f if ln.strip() and json.loads(ln)["file"] not in changed]
        else:
            q_lines = []
        with io.open(out_queue, "w", encoding="utf-8") as f:
            f.writelines(q_lines)
        index = {k: v for k, v in index.items() if k not in changed}
        log("purged changed files, kept %d cases" % kept)

    mode_cnt, cls_cnt = Counter(), Counter()
    stats = {"files_parsed": 0, "files_failed": 0, "cases": 0, "v1_cases": 0,
             "heuristic_cases": 0, "low_conf_cases": 0}
    ctr = {}
    # 始终按现存案例预置计数器：局部重解析（changed 非空）时若不预置，
    # 新生成的 case_id 可能与未被重解析文件的既有 id 冲突
    if not trial and os.path.isfile(out_cases):
        for ln in io.open(out_cases, encoding="utf-8"):
            if ln.strip():
                b = re.sub(r"#\d+$", "", json.loads(ln)["case_id"])
                ctr[b] = ctr.get(b, 0) + 1
    # restart/trial 时清空对应输出，防止追加翻倍
    omode = "w" if (args.restart or trial) else "a"
    fc = io.open(out_cases, omode, encoding="utf-8")
    fq = io.open(out_queue, omode, encoding="utf-8")
    fi_idx = io.open(out_index, "w" if args.restart else "a", encoding="utf-8")
    fsk = io.open(out_skipped, "w" if args.restart else "a", encoding="utf-8")
    t0 = time.time()
    for n, (p, rel, fp) in enumerate(todo, 1):
        try:
            cases, mode, queue = parse_file(p, rel)
        except Exception as e:  # noqa: BLE001
            cases, mode, queue = [], "ERROR", [{"file": rel, "reason": "exception:%s" % e}]
        mode_cnt[mode] += 1
        if cases:
            cls_cnt[cases[0]["parse_class"]] += 1
        for c in cases:
            cid = case_id_of(c, ctr)
            c["case_id"] = cid
            fc.write(json.dumps(c, ensure_ascii=False) + "\n")
            stats["cases"] += 1
            if c["v1_scope"]:
                stats["v1_cases"] += 1
            if c["split_heuristic"]:
                stats["heuristic_cases"] += 1
            if c["split_confidence"] == "low":
                stats["low_conf_cases"] += 1
        if not cases:
            stats["files_failed"] += 1
        for q in queue:
            fq.write(json.dumps(q, ensure_ascii=False) + "\n")
        stats["files_parsed"] += 1
        if not trial:
            fi_idx.write(json.dumps({"source_rel": rel, "fingerprint": fp}, ensure_ascii=False) + "\n")
            if cases and cases[0]["parse_class"] == "update_version":
                fsk.write(json.dumps({"source_rel": rel}, ensure_ascii=False) + "\n")
        if n % 100 == 0:
            fc.flush(); fq.flush(); fi_idx.flush(); fsk.flush()
            log("progress %d/%d cases=%d elapsed=%.0fs" % (n, len(todo), stats["cases"], time.time() - t0))
    for f in (fc, fq, fi_idx, fsk):
        f.close()

    stats.update(mode_counts=dict(mode_cnt), class_counts=dict(cls_cnt),
                 avg_cases_per_file=round(stats["cases"] / max(1, stats["files_parsed"] - stats["files_failed"]), 1),
                 heuristic_ratio=round(stats["heuristic_cases"] / max(1, stats["cases"]), 3),
                 low_conf_ratio=round(stats["low_conf_cases"] / max(1, stats["cases"]), 3),
                 total_files=len(files), elapsed_s=round(time.time() - t0))
    log("DONE " + json.dumps(stats, ensure_ascii=False))
    if not trial:
        with io.open(os.path.join(LOG_DIR, "parse_stats.json"), "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
