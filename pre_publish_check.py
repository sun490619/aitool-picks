#!/usr/bin/env python3
"""
aitool-picks 发布前强制门禁（pre-publish gate）。

把反复犯规的"软约束"编译成机器强制：
  ① 配图铁律（图库优先 / easyocr / 禁 tesseract / og=hero）
  ② 文章结构铁律（面包屑 / hero / 单一 article-meta / related-articles 唯一）
  ③ 日期 + JSON-LD 铁律（datePublished 必填且 = <time datetime> /
     dateModified >= datePublished / 数值字段为数字禁引号）
  ④ 列表页排序铁律（置顶第1 + 其余日期倒序）
  ⑤ 字数铁律（2026-08-13 立；2026-11-21 按竞品对标改类型分档，EN 计 word / ZH 计中文字符：
     单品评测 2200 / 汇总清单 3500 / 对比 2000 / 教程 1500 / 新闻 800；
     ★只对新文章硬卡 FAIL；存量旧文一律不检查（用户"旧的不管"）；
     历史冻结集 _wordcount_frozen.json（39 篇）继续全豁免；超长不卡不警告）
  ⑥ 转化力/实测内核证据链（2026-11-23 立，规则↔门禁全对齐）：
     新文须内嵌 evidence-manifest 逐条声明 §14.1 八条证据 + 标题钩子 + 摘要 150-160
     且含标题主题词 + FAQ≥4 + how-we-test + 一手数据挂 verify_script；
     引用文件真实存在、来源禁竞品/洗图。只对新增文章硬卡，存量豁免。


任何一次 push，若改动涉及【新增图】或【新增/修改 posts 文章】，
违规即拒绝推送。只检查本次改动的文件，不误伤存量已上线文章。

自检：python3 pre_publish_check.py --file posts/xxx.html
"""
import json
import os
import re
import subprocess
import sys

REPO = subprocess.check_output(["git", "rev-parse", "--show-toplevel"]).decode().strip()
LIB = "/Users/dawei/ai-agent-context/项目总中枢/备用图片库"
PROV_PATH = os.path.join(REPO, "image_provenance.json")

CATEGORY_MAP = {
    "writing": "03_writing",
    "coding": "04_code",
    "video": "02_video-production",
    "seo": "05_seo",
    "productivity": "08_productivity",
    "image": "06_design",
    "audio": "07_audio",
}

NUMERIC_FIELDS = r"(?:ratingValue|bestRating|worstRating|ratingCount|reviewCount|price|wordCount)"

# ---------------------------------------------------------------------------
# ⑥ 转化力/实测内核门禁（2026-11-23 用户确立"规则↔门禁全对齐"）
#    思路：主观质量机器判不了真假 → 改为校验【证据清单 evidence-manifest】的
#    完整性 + 引用文件真实存在 + 来源合法（禁竞品图）。造假需同时伪造清单+文件。
#    每篇新文内嵌 <script type="application/json" id="evidence-manifest">，
#    逐条声明 §14.1 的 8 条证据。详见项目总中枢《规则门禁对照表.md》。
# ---------------------------------------------------------------------------
EVIDENCE_KEYS = [
    "signup_screenshot",     # ①真实注册后产品截图
    "pricing_screenshot",    # ②实测定价截图
    "free_limits",           # ③免费版限制实测
    "first_hand_data",       # ④一手小数据（须可复现）
    "competitor_compare",    # ⑤同任务竞品对比
    "failure_cases",         # ⑥失败/不适用场景
    "by_persona",            # ⑦按人群给结论
    "followup_30d",          # ⑧上线30天回访（新文允许 scheduled，回检文须 present）
]
# 禁用的图片来源：竞品评测站/洗图（用户 2026-11-23 拍板封死）
BAD_EVIDENCE_SOURCE = re.compile(r"competitor|rival|other[-_ ]review|scraped|洗图|竞品", re.I)


def load_prov():
    if not os.path.exists(PROV_PATH):
        return {"images": {}}
    with open(PROV_PATH) as f:
        return json.load(f)


# 历史冻结集（2026-08-13 用户定死：以下 39 篇不再扩写/改动，字数检查豁免）
FROZEN_PATH = os.path.join(REPO, "_wordcount_frozen.json")


def load_frozen():
    if not os.path.exists(FROZEN_PATH):
        return set()
    with open(FROZEN_PATH) as f:
        return set(json.load(f).get("frozen", []))


_FROZEN = load_frozen()


def changed_files():
    """返回本次要 push 的改动文件列表（相对 main）。"""
    try:
        base = subprocess.check_output(
            ["git", "merge-base", "HEAD", "origin/main"], stderr=subprocess.DEVNULL
        ).decode().strip()
        if not base:
            raise ValueError
    except Exception:
        base = subprocess.check_output(
            ["git", "rev-parse", "HEAD~20"], stderr=subprocess.DEVNULL
        ).decode().strip() or "HEAD"
    out = subprocess.check_output(
        ["git", "diff", "--name-only", base, "HEAD"]
    ).decode().split()
    return [f for f in out if f.strip()]


def added_files():
    """返回本次【新增】文件（用于结构门禁仅卡新文章）。"""
    try:
        base = subprocess.check_output(
            ["git", "merge-base", "HEAD", "origin/main"], stderr=subprocess.DEVNULL
        ).decode().strip()
        if not base:
            raise ValueError
    except Exception:
        base = subprocess.check_output(
            ["git", "rev-parse", "HEAD~20"], stderr=subprocess.DEVNULL
        ).decode().strip() or "HEAD"
    out = subprocess.check_output(
        ["git", "diff", "--diff-filter=A", "--name-only", base, "HEAD"]
    ).decode().split()
    return [f for f in out if f.strip()]


def new_images(files):
    imgs = []
    for f in files:
        if re.match(r"^images/og-.*\.(jpg|png)$", f) or re.match(r"^images/.*hero.*\.(jpg|png)$", f):
            imgs.append(f)
    return imgs


def posts_referencing(files):
    return [f for f in files if re.match(r"^posts/.*\.html$", f)]


def og_image_of(post_path):
    try:
        with open(os.path.join(REPO, post_path)) as f:
            html = f.read()
    except Exception:
        return None, None
    m = re.search(r'property="og:image"\s+content="([^"]+)"', html)
    og = m.group(1) if m else None
    hm = re.search(r'<img[^>]+class="[^"]*hero[^"]*"[^>]+src="([^"]+)"', html)
    if not hm:
        hm = re.search(r'<img[^>]+src="([^"]+)"[^>]+class="[^"]*hero[^"]*"', html)
    hero = hm.group(1) if hm else None
    return og, hero


def normalize(src):
    if not src:
        return None
    s = src.split("?")[0]
    s = re.sub(r"^/?images/", "", s)  # 同时处理 /images/ 与 images/ 两种引用
    return s.lstrip("/")


def lib_has_category(cat):
    mapped = CATEGORY_MAP.get(cat)
    if not mapped:
        return False
    for f in os.listdir(LIB):
        if f.startswith(mapped):
            return True
    return False


# ---------------------------------------------------------------------------
# ② 文章结构门禁（对应"格式乱"根因）
# ---------------------------------------------------------------------------
def check_post_structure(rel):
    errs = []
    path = os.path.join(REPO, rel)
    try:
        h = open(path, encoding="utf-8").read()
    except Exception:
        return errs
    name = os.path.basename(rel)
    if "tool-selector" in name:
        return errs  # 工具页豁免结构组件要求

    if "article-breadcrumb" not in h:
        errs.append(f"[FAIL] {rel}: 缺面包屑 article-breadcrumb（§13.12B 强制组件）")
    if 'class="post-hero"' not in h:
        errs.append(f"[FAIL] {rel}: 缺 hero 图 post-hero（每篇必选，固定顶部）")
    meta = len(re.findall(r'class="article-meta"', h))
    if meta > 1:
        errs.append(f"[FAIL] {rel}: article-meta 重复({meta}个)，必须唯一")
    if 'class="related-articles"' not in h:
        errs.append(f"[FAIL] {rel}: 缺 related-articles 相关文章区块（§13.12B）")
    # ---- §八 edesk 视觉范本：组件级样式铁律（仅卡新增文章）----
    if '<script src="/scripts.js"' not in h:
        errs.append(f"[FAIL] {rel}: 缺 <script src=\"/scripts.js\">（汉堡菜单必须可用，§八）")
    if re.search(r'class="cta-box"[^>]*style=', h):
        errs.append(f"[FAIL] {rel}: cta-box 含 inline style（必须改用共享 .cta-box 灰底样式，§八）")
    if 'class="rating-bars"' in h and 'class="rating-pct"' not in h:
        errs.append(f"[FAIL] {rel}: 含 rating-bars 但缺 rating-pct 显式百分比（§八）")
    return errs


def check_post_dates(rel):
    """③ 日期 + JSON-LD 门禁：对所有改动文章生效（含仅改日期的存量），
    确保 datePublished 必填、= <time datetime>、dateModified≥datePublished、数值字段为数字。"""
    errs = []
    path = os.path.join(REPO, rel)
    try:
        h = open(path, encoding="utf-8").read()
    except Exception:
        return errs
    dp = re.search(r'"datePublished"\s*:\s*"([^"]*)"', h)
    td = re.search(r'<time[^>]*datetime="([^"]+)"', h)
    dm = re.search(r'"dateModified"\s*:\s*"([^"]*)"', h)
    if not dp or not dp.group(1):
        errs.append(f"[FAIL] {rel}: JSON-LD 缺 datePublished 或为空白")
    else:
        if td and td.group(1) and dp.group(1) != td.group(1):
            errs.append(f"[FAIL] {rel}: datePublished({dp.group(1)}) != <time datetime>({td.group(1)})")
        if dm and dm.group(1) and dp.group(1) and dm.group(1) < dp.group(1):
            errs.append(f"[FAIL] {rel}: dateModified({dm.group(1)}) 早于 datePublished({dp.group(1)})")
    for m in re.finditer(r'"\s*' + NUMERIC_FIELDS + r'\s*"\s*:\s*"(\d+\.?\d*)"', h):
        errs.append(f"[FAIL] {rel}: JSON-LD 数值字段 {m.group(1)} 被引号包裹(应为数字)")
    return errs


# ---------------------------------------------------------------------------
# ⑤ 字数铁律门禁（2026-08-13 立；2026-11-21 用户拍板改按类型分档）
#    对标竞品实测：TechRadar 单品评测 2277词 / 汇总清单 4892词。
#    分档下限（EN 计 word / ZH 计中文字符）：
#      单品评测 review 2200 / 汇总清单 roundup 3500 / 对比 faceoff 2000 /
#      教程 howto 1500 / 新闻 news 800。
#    ★只对新文章硬卡（<下限 FAIL）；存量旧文一律不检查字数（用户明确"旧的不管"）。
#      历史冻结集 _wordcount_frozen.json（39 篇）继续全豁免。
#    超长不再 WARN（用户要求向竞品看齐写长，长文是目标不是问题）。
# ---------------------------------------------------------------------------
MIN_WORDS_BY_TYPE = {
    "review": 2200,
    "roundup": 3500,
    "faceoff": 2000,
    "howto": 1500,
    "news": 800,
}


def detect_article_type(rel):
    """按文件名判定文章类型（用户 2026-11-21 分档标准）。"""
    stem = os.path.basename(rel).lower().replace("-zh.html", ".html")
    stem = stem[:-5] if stem.endswith(".html") else stem
    if re.search(r"(^|-)vs(-|$)", stem) or "-versus-" in stem:
        return "faceoff"
    if stem.startswith("best-") or stem.startswith("top-") or "-tools-for-" in stem or stem.endswith("-tools"):
        return "roundup"
    if stem.startswith("how-to-") or "-how-to-" in stem or "-guide" in stem or stem.startswith("guide-") or "-tutorial" in stem:
        return "howto"
    if stem.startswith("news-") or stem.endswith("-news") or "-news-" in stem:
        return "news"
    return "review"


def check_word_count(rel, is_new):
    errs, warns = [], []
    path = os.path.join(REPO, rel)
    try:
        h = open(path, encoding="utf-8").read()
    except Exception:
        return errs, warns
    if "tool-selector" in os.path.basename(rel):
        return errs, warns  # 工具页豁免字数要求
    if rel in _FROZEN:
        return errs, warns  # 历史冻结集（用户定死不再改动）字数检查豁免
    if not is_new:
        return errs, warns  # ★2026-11-21 起存量旧文一律不检查字数（用户：旧的暂时不管）
    atype = detect_article_type(rel)
    min_words = MIN_WORDS_BY_TYPE[atype]
    is_zh = bool(re.search(r'<html[^>]*lang="zh"', h, re.I))
    body = re.sub(r'<script[\s\S]*?</script>', ' ', h, flags=re.I)
    body = re.sub(r'<style[\s\S]*?</style>', ' ', body, flags=re.I)
    body = re.sub(r'<[^>]+>', ' ', body)
    if is_zh:
        cnt = len(re.findall(r'[一-鿿]', body))
        unit = "中文字"
    else:
        cnt = len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’.\-]*", body))
        unit = "词"
    if cnt < min_words:
        msg = f"{rel}: 正文 {cnt}{unit} < {atype}({min_words}{unit}) 硬性下限（2026-11-21 竞品对标分档）"
        errs.append(f"[FAIL] {msg} → 新文章不准 push，须扩写到 ≥{min_words}{unit}")
    return errs, warns


# ---------------------------------------------------------------------------
# ④ 列表页排序门禁（对应"文章排序乱"根因）
#    规则：置顶文章(data-pinned="1")必须排第1位；其余卡片按日期倒序
#    （最新在上）。任何一次改动涉及首页/分类页都强制校验，杜绝"新文埋底"。
# ---------------------------------------------------------------------------
def check_listing_order(rel):
    errs = []
    path = os.path.join(REPO, rel)
    try:
        h = open(path, encoding="utf-8").read()
    except Exception:
        return errs
    if "post-card" not in h:
        return errs  # 非列表页跳过
    cards = re.findall(r'<article class="card post-card".*?</article>', h, re.S)
    if len(cards) < 2:
        return errs
    info = []
    for c in cards:
        pinned = 'data-pinned="1"' in c
        # 以 data-date 为准（每次重排都更新）；无则回退 <time datetime>
        tm = re.search(r'data-date="([^"]+)"', c) or re.search(r'<time[^>]*datetime="([^"]+)"', c)
        d = tm.group(1) if tm else "0000-00-00"
        info.append((pinned, d))
    if any(p for p, _ in info) and not info[0][0]:
        errs.append(f"[FAIL] {rel}: 置顶文章(data-pinned)必须排在第1位")
    seq = [d for p, d in info if not p]
    for i in range(1, len(seq)):
        if seq[i] > seq[i - 1]:
            errs.append(
                f"[FAIL] {rel}: 列表未按日期倒序（第{i+1}张比前一张更新，违反'最新在上'规则）"
            )
            break
    return errs


def check_evidence_manifest(rel):
    """⑥ 实测内核证据链门禁（只对新增文章生效）。
    校验：① evidence-manifest 存在且是合法 JSON；② 8 条证据齐全；
    ③ 每条 status=present 的截图/文件引用真实存在；④ 来源非竞品/洗图；
    ⑤ 标题有钩子、摘要长度合规且标题品牌词出现在摘要里（防 tripo3d 类复制错文）；
    ⑥ FAQ≥4 组、how-we-test 段存在；⑦ 一手数据须带 verification 标注。
    无法机器判真假的（截图是否真注册后截的）靠人工审稿，但证据链缺失/造假成本低处由门禁卡死。"""
    errs = []
    path = os.path.join(REPO, rel)
    try:
        h = open(path, encoding="utf-8").read()
    except Exception:
        return errs
    name = os.path.basename(rel)
    if "tool-selector" in name:
        return errs

    # ⑤ 标题钩子 + 摘要长度 + 标题品牌词在摘要里（客观可判）
    tm = re.search(r"<title>([^<]+)</title>", h)
    dm = re.search(r'<meta\s+name="description"\s+content="([^"]+)"', h)
    if not tm:
        errs.append(f"[FAIL] {rel}: 缺 <title>")
    else:
        title = tm.group(1)
        if not re.search(r"\d|vs\.?|best|top|review|guide|free|20\d\d|19\d\d|\?", title, re.I):
            errs.append(f"[FAIL] {rel}: 标题无钩子（须含数字/年份/vs/best/review/free 等点击要素）—— §14.3")
    if not dm:
        errs.append(f"[FAIL] {rel}: 缺 meta description")
    else:
        desc = dm.group(1)
        if not (150 <= len(desc) <= 160):
            errs.append(f"[FAIL] {rel}: meta description {len(desc)} 字符，须 150–160 —— §14.3")
        if tm:
            # 标题去掉修饰后的首个实词（工具/主题名）应出现在摘要里，防复制粘贴错文
            brand = re.split(r"\s*[:\-–—|]", tm.group(1))[0]
            brand = re.sub(r"\s+(AI|Review|Guide|2026|2027|vs.*)$", "", brand, flags=re.I).strip()
            if len(brand) >= 3 and brand.lower() not in desc.lower():
                errs.append(
                    f"[FAIL] {rel}: 标题主题词 '{brand}' 未出现在 meta description（疑似复制错文，"
                    f"对照 tripo3d 事故）—— §14.3"
                )

    # FAQ ≥4 组（真实写法：class="faq-item" 或 h3 在 faq 段内）
    faq_n = len(re.findall(r'class="[^"]*faq-item[^"]*"', h))
    if faq_n < 4:
        faq_n2 = len(re.findall(r'<h3[^>]*>', h[h.find('id="faq"') if 'id="faq"' in h else 0:]))
        if faq_n2 < 4:
            errs.append(f"[FAIL] {rel}: FAQ 只 {max(faq_n, faq_n2)} 组，须 ≥4 —— §14.2")

    # how-we-test 段（客观存在性）
    if not re.search(r'class="[^"]*how-we-test|id="how-we-test"|How we test', h, re.I):
        errs.append(f"[FAIL] {rel}: 缺 how-we-test 段（§一 A 强制组件，§14 实测内核基础）")

    # 证据清单（8 条）—— 主观质量转成"证据链完整性"
    em = re.search(r'<script[^>]*id="evidence-manifest"[^>]*>([\s\S]*?)</script>', h, re.I)
    if not em:
        errs.append(f"[FAIL] {rel}: 缺 <script id=\"evidence-manifest\"> 证据清单（§14.1 八条逐项声明，新文强制）")
        return errs
    try:
        ev = json.loads(em.group(1))
    except Exception as e:
        errs.append(f"[FAIL] {rel}: evidence-manifest 不是合法 JSON（{e}）")
        return errs
    for key in EVIDENCE_KEYS:
        item = ev.get(key)
        if not item or not isinstance(item, dict):
            errs.append(f"[FAIL] {rel}: 证据清单缺第 {EVIDENCE_KEYS.index(key)+1} 条 '{key}' —— §14.1")
            continue
        status = str(item.get("status", "")).lower()
        if status not in ("present", "scheduled", "na"):
            errs.append(f"[FAIL] {rel}: 证据 '{key}' status 须 present/scheduled/na，当前={status}")
            continue
        # 新文：除第⑧条（30天回访可排期）外，其余必须 present
        if status in ("scheduled", "na") and key != "followup_30d":
            errs.append(f"[FAIL] {rel}: 证据 '{key}' 新文不能标 {status}，须实际完成(present)")
            continue
        src = str(item.get("source", ""))
        if src and BAD_EVIDENCE_SOURCE.search(src):
            errs.append(f"[FAIL] {rel}: 证据 '{key}' 来源='{src}' 命中禁用的竞品/洗图来源 —— §14.1 图片拍板")
        # 引用的截图/校验文件必须真实存在
        for fkey in ("file", "verify_script"):
            fp = item.get(fkey)
            if fp:
                real = os.path.join(REPO, str(fp).lstrip("/"))
                if not os.path.exists(real):
                    errs.append(f"[FAIL] {rel}: 证据 '{key}' 的 {fkey}='{fp}' 文件不存在（真实坏链/造假）")
        # 一手数据须挂可复现校验脚本
        if key == "first_hand_data" and status == "present" and not item.get("verify_script"):
            errs.append(f"[FAIL] {rel}: 一手数据必须挂 verify_script（可复现校验，禁编造）—— §14.1 ④")
    return errs


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--file":
        files = [sys.argv[2]]
    else:
        files = changed_files()

    prov = load_prov().get("images", {})
    imgs_new = new_images(files)
    posts = posts_referencing(files)

    # ---- ② 文章结构门禁：仅对【新增】文章生效（存量仅改日期的文章不卡，
    #        避免日期修复被"尚未铺开标准结构"的存量文章阻挡；存量结构统一在
    #        后续批量铺开任务中逐篇整改）----
    added = set(added_files())
    struct_errors = []
    for p in posts:
        if p in added:
            struct_errors += check_post_structure(p)
    errors = list(struct_errors)
    warnings = []

    # ---- ③ 日期/JSON-LD 门禁：对所有改动文章生效（含仅改日期的存量）----
    for p in posts:
        errors += check_post_dates(p)

    # ---- ⑤ 字数铁律门禁：新文章按类型分档硬卡 FAIL，存量旧文不检查 ----
    for p in posts:
        e, w = check_word_count(p, p in added)
        errors += e
        warnings += w

    # ---- ⑥ 转化力/实测内核证据链门禁：只对【新增】文章硬卡，存量豁免 ----
    for p in posts:
        if p in added:
            errors += check_evidence_manifest(p)

    # ---- ④ 列表页排序门禁 ----
    for f in files:
        if f == "index.html" or f == "index-zh.html" or re.match(r"^category/.*\.html$", f):
            errors += check_listing_order(f)

    # ---- ① 配图门禁（保留既有逻辑）----
    # 全页面 og:image 文件存在性校验（含静态页 terms/privacy 等，不只 posts）
    # 任何改动 html 引用的 og:image 若文件缺失 → 真实坏链，必须拦。
    for f in files:
        if not f.endswith(".html"):
            continue
        try:
            hh = open(os.path.join(REPO, f), encoding="utf-8").read()
        except Exception:
            continue
        om = re.search(r'property="og:image"\s+content="([^"]+)"', hh)
        if not om:
            continue
        ourl = om.group(1).strip()
        if ourl.startswith("http"):
            continue
        opath = os.path.join(REPO, ourl.lstrip("/"))
        if not os.path.exists(opath):
            errors.append(f"[FAIL] {f}: og:image 引用 {ourl} 文件不存在（真实坏链，必须补图或改引用）")

    need_check = set()
    for im in imgs_new:
        need_check.add(normalize(im))
    post_cats = {}
    for p in posts:
        og, hero = og_image_of(os.path.join(REPO, p))
        og_n = normalize(og)
        hero_n = normalize(hero)
        if og_n and os.path.exists(os.path.join(REPO, "images", og_n)):
            need_check.add(og_n)
        if hero_n and os.path.exists(os.path.join(REPO, "images", hero_n)):
            need_check.add(hero_n)
        try:
            with open(os.path.join(REPO, p)) as f:
                cm = re.search(r'data-category="([^"]+)"', f.read())
                if cm:
                    post_cats[og_n or hero_n] = cm.group(1)
        except Exception:
            pass

    # ---- 配图校验护栏（2026-08-22 修正误报根因）----
    # 背景：image_provenance.json 中 109+ 张历史 og 图（2026-07-16 全站图片本地化
    # 大修复生成）source=unknown 且未设 og_hero_same 字段。原逻辑对"缺 og_hero_same
    # 字段"的记录一律判 FAIL（not rec.get('og_hero_same') 对 None 为 True），导致任何
    # 改动引用这些图文章的 push 都被误拦。
    # 修正：og_hero_same / ocr / library_checked 等"配图铁律"只针对真正走 openverse
    # 新配图流程（source=='openverse'）的图强制；历史 unknown 图仅做"文件是否存在"
    # 轻量校验，文件在则不拦，避免误伤合法的历史 og/hero 分离设计。
    for img in sorted(need_check):
        rec = prov.get(img)
        if rec is None:
            if img in [normalize(i) for i in imgs_new]:
                errors.append(f"[FAIL] 新增图 {img} 在 image_provenance.json 无登记记录 → 必须先登记再 push")
            else:
                warnings.append(f"[WARN] 图 {img} 无溯源记录（历史图，不阻断；建议补登）")
            continue
        # 轻量文件存在性校验：无论新老图，引用了却缺文件才拦（真实坏链）
        if not os.path.exists(os.path.join(REPO, "images", img)):
            errors.append(f"[FAIL] 图 {img}: 被文章引用但文件不存在（真实坏链，必须补图或改引用）")
            continue
        # 仅对 openverse 新配图强制配图铁律（og=hero / ocr=clean / 先查图库）
        if rec.get("source") != "openverse":
            continue
        if rec.get("status") == "legacy_violation":
            warnings.append(f"[WARN] {img} 是已知历史违规(legacy_violation)，不阻断，但待补正")
            continue
        if rec.get("ocr_tool") == "tesseract":
            errors.append(f"[FAIL] {img}: ocr_tool=tesseract 被规则禁止，必须用 easyocr")
        if rec.get("ocr_result") != "clean":
            errors.append(f"[FAIL] {img}: ocr_result 必须=clean，当前={rec.get('ocr_result')}")
        if not rec.get("library_checked"):
            errors.append(f"[FAIL] {img}: 用 openverse 但未 library_checked=true（必须先查备用图片库）")
        if not rec.get("library_reason"):
            errors.append(f"[FAIL] {img}: 用 openverse 但 library_reason 为空（必须说明图库为何无合适图）")
        if not rec.get("og_hero_same"):
            errors.append(f"[FAIL] {img}: og:image 与 hero 图必须同文件")

    # 2026-11-23 图片来源唯一真规：官方素材库。旧"备用图库优先"门禁已停用
    # （它只允许 source=openverse 触发，新文走官方素材库 source=official_media_kit，
    #  不会命中；保留本注释说明为何不再强制图库，避免以后误以为是漏写）。
    # 新文图片来源由 evidence-manifest 的 source 字段 + provenance 的官方 URL 留痕保证，
    # 禁竞品/洗图已在 check_evidence_manifest 的 BAD_EVIDENCE_SOURCE 正则里卡死。

    print("=" * 60)
    print("aitool-picks 发布前门禁（配图 + 结构 + 日期/JSON-LD + 字数）")
    print(f"改动文件 {len(files)} 个 | 需校验图 {len(need_check)} 张 | 文章 {len(posts)} 篇")
    print("=" * 60)
    for w in warnings:
        print(w)
    for e in errors:
        print(e)
    if errors:
        print("\n❌ 门禁未通过：存在规则违规，推送被拒绝。请先按上面提示修正。")
        print("   这是机器强制，不是'再注意点'——不修正就无法 push 上线。")
        sys.exit(1)
    print("\n✅ 门禁通过：本次改动涉及的配图 / 结构 / 日期均符合铁律，可以推送。")
    sys.exit(0)


if __name__ == "__main__":
    main()
