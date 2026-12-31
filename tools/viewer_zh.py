"""The Chinese edition of the viewer (viewer/index.zh.html).

The page is built from the same tools/viewer_template.html and the same DATA as the English
viewer/index.html; every display string is replaced from tools/viewer_zh.json:

  text   template-literal text nodes (between HTML tags), keyed by the stripped HTML text with
         its ${...} expressions in place; ⟦N⟧ in a translation is the N-th ${...} of the key
  str    string literals that are shown to the reader (labels, messages)
  attr   title / placeholder / aria-label / alt values inside the template literals
  data   generated strings shown by the page, looked up by the whitelisted DATA path
  code   exact code replacements (the tr() lookup for words the script also compares)

String literals the script compares (state names, kinds, sides) are deliberately not in the
table; the template wraps their display in tr(), which the Chinese page replaces with a lookup.
The English page is not changed by this module.
"""
import copy
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE_PATH = os.path.join(HERE, "viewer_zh.json")

# ---- a small JS lexer, enough to find the viewer's literals and template literals ----


def lex_js(src):
    """Tokens: ('code', text) ('comment', text) ('str', quote, raw) ('regex', text)
    ('tpl', [('q', text) | ('e', tokens)])."""
    out, code, i, n = [], [], 0, len(src)

    def flush():
        if code:
            t = ''.join(code).replace("\x00", "")
            if t:
                out.append(("code", t))
            code.clear()

    def regex_allowed():
        s = ''.join(code).rstrip()
        if not s:
            return True
        if s.endswith("\x00"):
            return False
        return s[-1] in "([{,;:?=!&|+-*%<>~^" or bool(re.search(r"(return|typeof|case|in|of|new|delete|void|throw)$", s))

    def skip_str(j):
        q = src[j]
        j += 1
        while j < n and src[j] != q:
            j += 2 if src[j] == "\\" else 1
        return j + 1

    def skip_tpl(j):
        j += 1
        while j < n:
            if src[j] == "\\":
                j += 2
                continue
            if src[j] == "`":
                return j + 1
            if src[j] == "$" and j + 1 < n and src[j + 1] == "{":
                j = skip_expr(j + 2) + 1
                continue
            j += 1
        return j

    def skip_expr(j):
        depth = 1
        while j < n and depth:
            c = src[j]
            if c in "\"'":
                j = skip_str(j)
                continue
            if c == "`":
                j = skip_tpl(j)
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return j

    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            flush()
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(("comment", src[i:j]))
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            flush()
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(("comment", src[i:j]))
            i = j
            continue
        if c in "\"'":
            flush()
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(("str", c, src[i + 1:j]))
            code.append("\x00")
            i = j + 1
            continue
        if c == "`":
            flush()
            parts = []
            i += 1
            buf = []
            while i < n:
                ch = src[i]
                if ch == "\\":
                    buf.append(src[i:i + 2])
                    i += 2
                    continue
                if ch == "`":
                    parts.append(("q", "".join(buf)))
                    i += 1
                    break
                if ch == "$" and i + 1 < n and src[i + 1] == "{":
                    parts.append(("q", "".join(buf)))
                    buf = []
                    j = skip_expr(i + 2)
                    parts.append(("e", lex_js(src[i + 2:j])))
                    i = j + 1
                    continue
                buf.append(ch)
                i += 1
            out.append(("tpl", parts))
            code.append("\x00")
            continue
        if c == "/" and regex_allowed():
            flush()
            j = i + 1
            incls = False
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    incls = True
                elif src[j] == "]":
                    incls = False
                elif src[j] == "/" and not incls:
                    break
                elif src[j] == "\n":
                    break
                j += 1
            j += 1
            while j < n and src[j].isalpha():
                j += 1
            out.append(("regex", src[i:j]))
            code.append("\x00")
            i = j
            continue
        code.append(c)
        i += 1
    flush()
    return out


def rebuild(toks):
    s = []
    for t in toks:
        if t[0] in ("code", "comment", "regex"):
            s.append(t[1])
        elif t[0] == "str":
            s.append(t[1] + t[2] + t[1])
        else:
            s.append("`" + "".join(("${" + rebuild(p[1]) + "}") if p[0] == "e" else p[1] for p in t[1]) + "`")
    return "".join(s)


# ---- translating the template ----

_SENT = ""
_SENT_END = ""
_SENT_RE = re.compile("(\\d+)")
_IDX_RE = re.compile("⟦(\\d+)⟧")
_NAMED_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")
_ATTR = re.compile(r'\b(title|placeholder|aria-label|alt)="([^"]*)"')

# The static page around the script: (English, Chinese). Each must occur exactly once.
_HTML_ZH = [
    ('<html lang="en">', '<html lang="zh-CN">'),
    ('<title>UNO hardware viewer</title>', '<title>UNO 硬件查看器</title>'),
    ('<a class="lang" id="lang" href="index.zh.html" title="切换到中文">中文</a>',
     '<a class="lang" id="lang" href="index.html" title="Switch to English">English</a>'),
    ('<button id="theme" title="Switch between light and dark">Theme</button>',
     '<button id="theme" title="切换浅色/深色主题">主题</button>'),
    ('<button id="refresh" title="Reload the latest generated data">Refresh</button>',
     '<button id="refresh" title="重新加载最新生成数据">刷新</button>'),
    ('<span class="fresh" id="fresh" role="status" title="Generated from current repository checks"></span>',
     '<span class="fresh" id="fresh" role="status" title="由当前仓库检查生成"></span>'),
    ('alt="UnoMove mark"', 'alt="UnoMove 标志"'),
]

# DATA fields that are shown to the reader; every other field stays as generated.
DATA_PATHS = [
    "boards.*.name", "boards.*.parts[].zn", "boards.*.parts[].what", "boards.*.parts[].label",
    "boards.*.parts[].ref", "boards.*.ports[].what",
    "connectors.*.desc",
    "bom.boards.*[].function", "bom.boards.*[].typical", "bom.boards.*[].note", "bom.boards.*[].supply_note",
    "bom.planned[].function", "bom.planned[].need", "bom.planned[].vendor",
    "jlc.boards[].name", "jlc.boards[].note", "jlc.boards[].lceda_reasons[]", "jlc.boards[].attention[].part",
    "jlc.boards[].attention[].note", "jlc.boards[].stack[][]", "jlc.boards[].vias[][]",
    "jlc.stacks[].name", "jlc.stacks[].role", "jlc.stacks[].note",
    "files[].title", "files[].note", "files[].sections[].name", "files[].sections[].files[].what",
    "files[].sections[].files[].note",
    "issues.si.kinds[].what", "issues.open_pins[].name", "issues.open_pins[].reasons[][]",
    "issues.open_pin_policy[].action",
    "issues.external[].what", "issues.external[].detail",
    "system.arch", "system.not_arch", "system.module", "system.cpu", "system.npu", "system.accel", "system.gpu",
    "system.os", "system.links", "system.camera_path", "system.fpga", "system.power", "system.supply",
    "system.temperature", "system.price", "system.note", "system.io[][]",
    "drivers[].what", "drivers[].state",
    "sources.sensors[][]",
    "power[].made_by", "power[].goes",
    "stack[].name", "stack[].short",
    "sim[].check", "sim[].result",
    "sch.*.name", "sch.*.pages[].name",
    "cost.boards.*.name", "cost.systems[].name", "cost.systems[].note", "cost.items[].source",
    "balls[].note",
    "case.guard", "case.fins", "case_ai.guard", "case_ai.fins",
    "routed.*.violations",
]


def load_table(path=TABLE_PATH):
    """The Chinese translation table. A missing or malformed file stops with a sentence naming it."""
    try:
        with open(path, encoding="utf-8") as f:
            table = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"viewer_zh: the translation table {os.path.basename(path)} cannot be read: {e}") from None
    if not isinstance(table, dict):
        raise ValueError(f"viewer_zh: the translation table {os.path.basename(path)} is not a JSON object")
    return table


def _path_re(pattern):
    return re.compile(re.escape(pattern).replace(r"\*", r"[^.[\]]+"))


_PATH_RES = [_path_re(p) for p in DATA_PATHS]


def translate_data(data, table=None):
    """A copy of DATA with the displayed strings translated (everything else unchanged)."""
    table = table or load_table()
    strings = table["data"]
    out = copy.deepcopy(data)

    def shown(path):
        return any(r.fullmatch(path) for r in _PATH_RES)

    def translate_value(value):
        if value in strings:
            return strings[value]
        for source, target in strings.items():
            names = _NAMED_RE.findall(source)
            if not names:
                continue
            pattern = re.escape(source)
            for name in names:
                pattern = pattern.replace(re.escape("{" + name + "}"), "(.*?)", 1)
            match = re.fullmatch(pattern, value)
            if match:
                out = target
                for name, replacement in zip(names, match.groups()):
                    out = out.replace("{" + name + "}", replacement)
                return out
        return value

    def walk(node, path):
        if isinstance(node, dict):
            for k in list(node):
                v = node[k]
                p = path + "." + k if path else k
                if isinstance(v, str) and shown(p):
                    node[k] = translate_value(v)
                else:
                    node[k] = walk(v, p)
        elif isinstance(node, (list, tuple)):
            # DATA carries some tuples (the system's io table); JSON writes them as arrays, so a
            # list is what the page would see anyway.
            seq = list(node)
            for i, v in enumerate(seq):
                p = path + "[]"
                if isinstance(v, str) and shown(p):
                    seq[i] = translate_value(v)
                else:
                    seq[i] = walk(v, p)
            return seq
        return node

    return walk(out, "")


def _esc_str(s, q):
    return s.replace("\\", "\\\\").replace(q, "\\" + q)


def _tr_tokens(toks, table):
    out = []
    for t in toks:
        if t[0] == "str":
            zh = table["str"].get(t[2])
            out.append(t[1] + _esc_str(zh, t[1]) + t[1] if zh is not None else t[1] + t[2] + t[1])
        elif t[0] == "tpl":
            out.append("`" + _tr_tpl(t[1], table) + "`")
        else:
            out.append(t[1])
    return "".join(out)


def _tr_tpl(parts, table):
    """The inside of one template literal, with its text nodes, attributes and expressions translated."""
    orig = {}
    new = {}
    src = []
    for i, p in enumerate(parts):
        if p[0] == "q":
            src.append(p[1])
        else:
            orig[i] = rebuild(p[1])
            new[i] = _tr_tokens(p[1], table)
            src.append(_SENT + str(i) + _SENT_END)
    masked = "".join(src)
    out = []
    pos = 0
    i = 0
    n = len(masked)

    def text_run(seg, at_end=False):
        core = seg.strip()
        if not core:
            return seg
        lead = seg[:len(seg) - len(seg.lstrip())]
        trail = seg[len(seg.rstrip()):]
        ph = [int(m.group(1)) for m in _SENT_RE.finditer(core)]
        norm = _SENT_RE.sub(lambda m: "${" + orig[int(m.group(1))] + "}", core)
        zh = table["text"].get(norm)
        if zh is not None:
            core_out = _IDX_RE.sub(lambda m: "${" + new[ph[int(m.group(1))]] + "}", zh)
        else:
            core_out = _SENT_RE.sub(lambda m: "${" + new[int(m.group(1))] + "}", core)
        return lead + core_out + trail

    while i < n:
        c = masked[i]
        if c == "<" and i + 1 < n and (masked[i + 1].isalpha() or masked[i + 1] in "/!"):
            j = i + 1
            quote = None
            while j < n:
                ch = masked[j]
                if quote:
                    if ch == quote:
                        quote = None
                elif ch in "\"'":
                    quote = ch
                elif ch == ">":
                    break
                j += 1
            if j < n:                                   # a complete tag
                out.append(text_run(masked[pos:i]))
                tag = masked[i:j + 1]

                def attr_sub(m):
                    name, val = m.group(1), m.group(2)
                    sents = [m.group(0) for m in _SENT_RE.finditer(val)]
                    if not sents:
                        return m.group(0)
                    norm = _SENT_RE.sub(lambda x: "${" + orig[int(x.group(1))] + "}", val)
                    zh = table["attr"].get(norm)
                    if zh is None:
                        return m.group(0)
                    zh = _IDX_RE.sub(lambda x: sents[int(x.group(1))], zh)
                    zh = _SENT_RE.sub(lambda x: _SENT + str(int(x.group(1))) + _SENT_END, zh)
                    return name + '="' + zh + '"'

                # the expressions inside the tag come back as code (translated literals included),
                # whether or not the attribute around them was translated
                out.append(_SENT_RE.sub(lambda m: "${" + new[int(m.group(1))] + "}", _ATTR.sub(attr_sub, tag)))
                pos = i = j + 1
                continue
        i += 1
    out.append(text_run(masked[pos:], True))
    return "".join(out)


def translate_template(html, table=None):
    """The Chinese page's HTML: the English template with the script and static text translated."""
    table = table or load_table()
    a = html.index("<script>") + len("<script>")
    b = html.rindex("</script>")
    head, script, tail = html[:a], html[a:b], html[b:]
    body = _tr_tokens(lex_js(script), table)
    for old, new in table.get("code", {}).items():
        if old not in body:
            raise ValueError("viewer_zh code table: not found in the template: " + old[:80])
        body = body.replace(old, new)
    out = head + body + tail
    for en, zh in _HTML_ZH:
        if out.count(en) != 1:
            raise ValueError("viewer_zh static table: expected once: " + en[:80])
        out = out.replace(en, zh)
    return out


def build(template, data, logo_b64, table=None, zh_data=None):
    """The Chinese page: translated template, translated DATA, the logo in place.  `zh_data` is the
    DATA to translate when part of it is written in Chinese already (the review documents are
    rendered from the Chinese originals); without it the English page's DATA is translated."""
    table = table or load_table()
    page = translate_template(template, table)
    zh_data = translate_data(zh_data if zh_data is not None else data, table)
    # every "<" in the embedded JSON is <, so "</script>" or "<!--" inside a string cannot end the script
    return (page.replace("/*DATA*/", json.dumps(zh_data).replace("<", "\\u003c"))
                .replace("__LOGO__", "data:image/png;base64," + logo_b64))
