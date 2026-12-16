#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mdx2partition.py — generic MDX/MDict -> dictPartition static-shard converter.

Implements the FORMAT.md v1.0 contract:
  * normalization pipeline shared by index and query-guide
  * dedup by identical R1-stripped article body
  * keys / rev / readings index shards (utf-16 code-unit order)
  * entry shards clustered by key order
  * html rewrites R1 (strip leading stylesheet link), R2 (entry:// -> #/e/<id>),
    R3 (mdd resource ref -> assets/ path)
  * manifest.json + query-guide.json + NOTICE.md + assets extraction + rewrite-log

Two streaming passes over the MDX keep peak RAM well below the ~667MB article set:
  pass 1  -> keys, norms, body md5 + size only (no bodies retained)
  pass 2  -> fetch each unique body once, rewrite, spill to a temp fragment file
  pass 3  -> assemble entry shards from the fragment file in sorted entry order

Usage (from dictPartition cwd):
  python mdx2partition.py --src <dir> --dict-id jitendex-mdx-zh \
      --lang ja-zh --out dist/jitendex-mdx-zh
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import unicodedata
from collections import OrderedDict

from mdict_utils.reader import MDX, MDD

TOOL = "mdx2partition"
VERSION = "1.0.0"

MAX_FILE_BYTES = 20 * 1024 * 1024       # 20 MiB hard limit (FORMAT §0)
TARGET_KEY_SHARD_KEYS = 20000           # key/rev/readings shard target count
TARGET_ENTRY_SHARD_BYTES = 8 * 1024 * 1024   # entry shard target
HARD_ENTRY_SHARD_BYTES = 20 * 1024 * 1024    # entry shard hard cap


# ----------------------------------------------------------------------------
# normalization (SINGLE shared function — used for index AND query-guide)
#   NFKC -> katakana->hiragana fold -> casefold -> strip -> collapse whitespace
# ----------------------------------------------------------------------------
# katakana (U+30A1..U+30FA) fold to hiragana by -0x60.
# U+30FC (prolonged sound mark) has NO hiragana counterpart and is left as-is.
_KANA_FOLD = {c: chr(c - 0x60) for c in range(0x30A1, 0x30FB)}
# 0x30A0 GRAVE.. actually katakana range starts 0x30A1; also fold 0x30A0? not needed.
# include the full katakana block per spec: U+30A1..U+30FA
for _c in range(0x30A1, 0x30FB):
    _KANA_FOLD[_c] = chr(_c - 0x60)
_KANA_TRANS = str.maketrans(_KANA_FOLD)

_WS_RE = re.compile(r'\s+')


def normalize(s: str) -> str:
    s = unicodedata.normalize('NFKC', s)
    s = s.translate(_KANA_TRANS)
    s = s.casefold()
    s = s.strip()
    s = _WS_RE.sub(' ', s)
    return s


def sort_key(s: str) -> bytes:
    # utf-16 code-unit ordering: big-endian byte compare == code-unit order
    # (matches JS default `<` on strings, incl. surrogate pairs; little-endian
    #  byte compare is WRONG — it swaps on the low byte first)
    return s.encode('utf-16-be')


def reverse_norm(s: str) -> str:
    # codepoint-safe character reversal (python str is codepoint list)
    return ''.join(reversed(s))


def is_kana_only(s: str) -> bool:
    if not s:
        return False
    for ch in s:
        cp = ord(ch)
        if not (0x3041 <= cp <= 0x30FF):   # covers hiragana+katakana+prolonged(30FC)
            return False
    return True


# ----------------------------------------------------------------------------
# html rewrites
# ----------------------------------------------------------------------------
# R1: leading run of <link ... stylesheet ...> tags
_LEAD_LINK = re.compile(rb'(?:^[ \t\r\n]*<link\b[^>]*?stylesheet[^>]*?>)+', re.I)
# R2: entry:// links
_ENTRY_RE = re.compile(rb'href="entry://([^"]*)"')
# R3: attribute resource refs (src/href) and CSS url(...)
_ATTR_RE = re.compile(rb'((?:src|href)\s*=\s*")(.*?)(")', re.I)
_URL_RE = re.compile(rb'(url\(\s*"?)([^")]+)("?\s*\))', re.I)


def strip_leading_stylesheet(v: bytes):
    """Return (stripped_body, n_stripped_tags)."""
    mm = _LEAD_LINK.match(v)
    if not mm:
        return v, 0
    seg = mm.group(0)
    n = len(re.findall(rb'<link\b', seg, re.I))
    return v[mm.end():], n


def sanitize_mdd_name(name: str):
    """Map an mdd resource name to a web-relative path (backslash->slash,
    strip leading slash). Returns None for the root style.css."""
    p = name.replace('\\', '/').lstrip('/')
    if p.lower() == 'style.css':
        return None, p
    return p, p


class RewriteCounters:
    def __init__(self):
        self.r1_stripped = 0
        self.r2_resolved = 0
        self.r2_unresolved = 0
        self.r3_assets = 0
        self.r3_style = 0
        self.r4_sound = 0
        self.r4_atlink = 0
        self.r4_aname = 0


# ----------------------------------------------------------------------------
# main conversion
# ----------------------------------------------------------------------------
def find_source(src_dir):
    mdx = mdd = None
    style = None
    files = os.listdir(src_dir)
    for f in files:
        fl = f.lower()
        if fl.endswith('.mdx') and mdx is None:
            mdx = f
        elif fl.endswith('.mdd') and mdd is None:
            mdd = f
        elif fl.endswith('.css') and style is None:
            style = f
    if not mdx:
        raise SystemExit('no .mdx found in %s' % src_dir)
    attr = 'ATTRIBUTION.md' if 'ATTRIBUTION.md' in files else None
    hana = 'HanaMinA-LICENSE.txt' if 'HanaMinA-LICENSE.txt' in files else None
    # revision from title/desc header best-effort
    return (os.path.join(src_dir, mdx),
            os.path.join(src_dir, mdd) if mdd else None,
            os.path.join(src_dir, style) if style else None,
            attr and os.path.join(src_dir, attr),
            hana and os.path.join(src_dir, hana))


def json_dump(obj, path):
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(',', ':'))


def json_dump_pretty(obj, path):
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)


def main():
    ap = argparse.ArgumentParser(description='MDX -> dictPartition converter')
    ap.add_argument('--src', required=True, help='source dir containing .mdx/.mdd')
    ap.add_argument('--dict-id', required=True)
    ap.add_argument('--lang', default='ja-zh')
    ap.add_argument('--out', required=True)
    ap.add_argument('--generated', default=None,
                    help='fixed ISO date string (default: today)')
    ap.add_argument('--no-assets', action='store_true')
    args = ap.parse_args()

    generated = args.generated or __import__('datetime').datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')

    mdx_path, mdd_path, style_path, attr_path, hana_path = find_source(args.src)
    out = args.out
    for sub in ('index', 'entries', 'assets', 'meta'):
        os.makedirs(os.path.join(out, sub), exist_ok=True)

    # ------------------------------------------------------------------
    # PASS 1: gather keys, norms, md5, sizes.  md5 -> ordered raw keys.
    # No article bodies retained.
    # ------------------------------------------------------------------
    md5_keys = OrderedDict()          # md5 -> list of raw keys (utf-8 str)
    md5_size = {}                     # md5 -> r1-stripped byte size
    raw_html_bytes = 0                # total raw article bytes (source)
    total_records = 0
    link_tag_total = 0

    print('[pass1] reading keys/metadata ...', flush=True)
    md = MDX(mdx_path, encoding='utf-8')
    for kb, vb in md.items():
        total_records += 1
        raw_html_bytes += len(vb)
        body, n = strip_leading_stylesheet(vb)
        link_tag_total += n
        g = hashlib.md5(body).hexdigest()
        rawk = kb.decode('utf-8', 'replace')
        if g in md5_keys:
            md5_keys[g].append(rawk)
        else:
            md5_keys[g] = [rawk]
            md5_size[g] = len(body)
    num_entries = len(md5_keys)
    print('[pass1] records=%d unique_entries=%d raw_html=%d' %
          (total_records, num_entries, raw_html_bytes), flush=True)

    # ------------------------------------------------------------------
    # Build entries sorted by first-norm-key (utf-16 code-unit order).
    # primary raw key = first appearance of that md5.
    # ------------------------------------------------------------------
    print('[plan] sorting entries ...', flush=True)
    entries = []  # dict: md5, keys(list), primary_raw, first_norm
    for g, raws in md5_keys.items():
        first_norm = normalize(raws[0])
        entries.append({'md5': g, 'keys': raws, 'first_norm': first_norm})
    entries.sort(key=lambda e: (sort_key(e['first_norm']), e['md5']))

    for i, e in enumerate(entries):
        e['id'] = 'e%06d' % i
        e['index'] = i
        e['nk'] = e['first_norm']

    # norm -> entryid (first, by sorted order) for R2 resolution over ALL keys
    norm_to_id = {}
    for e in entries:
        for rk in e['keys']:
            nk = normalize(rk)
            if nk not in norm_to_id:
                norm_to_id[nk] = e['id']

    # ------------------------------------------------------------------
    # Entry shard packing (iterate entries in sorted order).
    # ------------------------------------------------------------------
    print('[plan] packing entry shards ...', flush=True)
    # Approx entry JSON size: len(html)+overhead; will be exact at write, but
    # pack using a conservative estimate then split if a shard exceeds hard cap.
    entry_shards = []            # list of list of entry dicts
    cur = []
    cur_bytes = 0
    for e in entries:
        est = md5_size[e['md5']] + len(json.dumps(e['keys'], ensure_ascii=False).encode('utf-8')) + 128
        if cur and (cur_bytes + est > TARGET_ENTRY_SHARD_BYTES):
            entry_shards.append(cur)
            cur = []
            cur_bytes = 0
        cur.append(e)
        cur_bytes += est
    if cur:
        entry_shards.append(cur)
    # assign shard/pos precisely
    e_by_index = [None] * num_entries
    for si, shard in enumerate(entry_shards):
        for pi, e in enumerate(shard):
            e['eshard'] = si
            e['epos'] = pi
            e['entryRef'] = '%d:%d' % (si, pi)
            e_by_index[e['index']] = e

    # ------------------------------------------------------------------
    # Build index item lists (norm pairs) — no bodies needed.
    # ------------------------------------------------------------------
    print('[plan] building key/rev/readings index items ...', flush=True)
    key_items = []       # (normkey, entryRef)
    rev_items = []       # (revnorm, entryRef)
    reading_items = []   # (kananorm, entryRef)
    for e in entries:
        ref = e['entryRef']
        norms = []
        has_nonkana = False
        for rk in e['keys']:
            nk = normalize(rk)
            norms.append(nk)
            key_items.append((nk, ref))
            rev_items.append((reverse_norm(nk), ref))
            if not is_kana_only(nk):
                has_nonkana = True
        if has_nonkana:
            for nk in norms:
                if is_kana_only(nk):
                    reading_items.append((nk, ref))

    key_items.sort(key=lambda t: (sort_key(t[0]), t[1]))
    rev_items.sort(key=lambda t: (sort_key(t[0]), t[1]))
    reading_items.sort(key=lambda t: (sort_key(t[0]), t[1]))

    distinct_norms = len(set(k for k, _ in key_items))

    def pack_and_write(items, kind, prefix, out_dir):
        """Pack (key,ref) items into shards <=TARGET keys AND <=20MiB.
        Write shard files; return routing list."""
        routing = []
        n = len(items)
        i = 0
        si = 0
        while i < n:
            batch = items[i:i + TARGET_KEY_SHARD_KEYS]
            # enforce byte cap by shrinking batch
            while batch:
                shard_obj = {'shard': '%s-%04d' % (prefix, si), 'kind': kind,
                             'items': [[k, r] for k, r in batch]}
                blob = json.dumps(shard_obj, ensure_ascii=False).encode('utf-8')
                if len(blob) <= MAX_FILE_BYTES or len(batch) == 1:
                    break
                # reduce: estimate drop count
                drop = max(1, len(batch) // 8)
                batch = batch[:-drop]
            fname = '%s-%04d.json' % (prefix, si)
            with open(os.path.join(out_dir, fname), 'wb') as fh:
                fh.write(blob)
            routing.append({'file': 'index/%s' % fname,
                            'first': batch[0][0], 'last': batch[-1][0],
                            'count': len(batch), 'bytes': len(blob)})
            i += len(batch)
            si += 1
        return routing

    idir = os.path.join(out, 'index')
    routing_keys = pack_and_write(key_items, 'keys', 'keys', idir)
    routing_rev = pack_and_write(rev_items, 'rev', 'rev', idir)
    routing_read = pack_and_write(reading_items, 'readings', 'readings', idir) if reading_items else []
    print('[index] keys shards=%d rev shards=%d readings shards=%d readings=%d' %
          (len(routing_keys), len(routing_rev), len(routing_read), len(reading_items)), flush=True)

    # ------------------------------------------------------------------
    # Build assets index (before pass2 so R3 map is ready).
    # ------------------------------------------------------------------
    assets_map = {}      # mdd original name (str) -> out relative path
    asset_files = {}     # out rel path -> bytes
    asset_index = {}     # manifest.assets.index: mdd name -> out rel path
    if mdd_path and not args.no_assets:
        print('[assets] enumerating mdd ...', flush=True)
        mdr = MDD(mdd_path)
        used = set()
        for kb in mdr.keys():
            name = kb.decode('utf-8', 'replace')
            p, webrel = sanitize_mdd_name(name)
            if p is None:
                # root style.css -> handled separately
                asset_index[name] = 'style.css'
                continue
            out_rel = 'assets/' + p
            # collision-safe
            if out_rel.lower() in used:
                base, ext = os.path.splitext(out_rel)
                h = hashlib.md5(name.encode('utf-8')).hexdigest()[:8]
                out_rel = '%s-%s%s' % (base, h, ext)
            used.add(out_rel.lower())
            asset_index[name] = out_rel
            assets_map[webrel] = out_rel
            # also allow ref without directory / with leading ./ etc handled at match
    elif mdd_path:
        mdr = MDD(mdd_path)
    else:
        mdr = None

    # style.css map for R3 (article 'style.css' -> root 'style.css')
    # (no-op replace but keeps href valid; we still count style refs)

    # ------------------------------------------------------------------
    # PASS 2: fetch each unique body once, rewrite, spill to temp file.
    # ------------------------------------------------------------------
    md5_to_index = {e['md5']: e['index'] for e in entries}
    md5_done = set()
    cnt = RewriteCounters()

    def rewrite_r2(v):
        def repl(mm):
            q = mm.group(1)
            try:
                qs = q.decode('utf-8', 'replace')
            except Exception:
                qs = q.decode('latin-1', 'replace')
            import urllib.parse as up
            decoded = up.unquote(qs)
            nk = normalize(decoded)
            eid = norm_to_id.get(nk)
            if eid is not None:
                cnt.r2_resolved += 1
                return b'href="#/e/' + eid.encode('utf-8') + b'"'
            cnt.r2_unresolved += 1
            # keep the raw query text in fallback anchor
            return b'href="#/q/' + qs.encode('utf-8') + b'"'
        return _ENTRY_RE.sub(repl, v)

    def rewrite_r3(v):
        def attr_repl(mm):
            pre = mm.group(1)
            val = mm.group(2)
            post = mm.group(3)
            newv = _map_res(val)
            if newv is None:
                return mm.group(0)
            return pre + newv + post
        def url_repl(mm):
            pre = mm.group(1)
            val = mm.group(2)
            post = mm.group(3)
            newv = _map_res(val)
            if newv is None:
                return mm.group(0)
            return pre + newv + post
        v = _ATTR_RE.sub(attr_repl, v)
        v = _URL_RE.sub(url_repl, v)
        return v

    def _map_res(val: bytes):
        try:
            s = val.decode('utf-8')
        except Exception:
            return None
        if s.startswith('entry://') or s.startswith('#') or s[:5] in ('http:',) or s[:6] == 'https:':
            return None
        key = s.replace('\\', '/').lstrip('./').lstrip('/')
        tgt = assets_map.get(key) or assets_map.get(s)
        if tgt is None:
            if key.lower() == 'style.css':
                cnt.r3_style += 1
                return b'style.css'
            return None
        cnt.r3_assets += 1
        return tgt.encode('utf-8')

    def count_r4(v):
        cnt.r4_sound += len(re.findall(rb'sound://', v))
        cnt.r4_atlink += len(re.findall(rb'@@@LINK', v))
        cnt.r4_aname += len(re.findall(rb'<a\s+name=', v, re.I))

    tmp_path = os.path.join(out, 'meta', '_fragments.bin')
    offsets = {}          # index -> (start, length)
    print('[pass2] rewriting bodies ...', flush=True)
    md2 = MDX(mdx_path, encoding='utf-8')
    with open(tmp_path, 'wb') as tf:
        for kb, vb in md2.items():
            body, n = strip_leading_stylesheet(vb)
            g = hashlib.md5(body).hexdigest()
            if g in md5_done:
                continue
            md5_done.add(g)
            idx = md5_to_index[g]
            cnt.r1_stripped += n
            count_r4(body)
            body = rewrite_r2(body)
            body = rewrite_r3(body)
            start = tf.tell()
            tf.write(body)
            offsets[idx] = (start, len(body))
    out_html_bytes = sum(l for _, l in offsets.values())
    print('[pass2] entries_done=%d out_html_bytes=%d r1=%d r2ok=%d r2fail=%d r3=%d sound=%d atlink=%d' %
          (len(md5_done), out_html_bytes, cnt.r1_stripped, cnt.r2_resolved,
           cnt.r2_unresolved, cnt.r3_assets, cnt.r4_sound, cnt.r4_atlink), flush=True)

    # ------------------------------------------------------------------
    # PASS 3: assemble entry shard files from fragment file.
    # ------------------------------------------------------------------
    print('[pass3] writing entry shards ...', flush=True)
    entry_routing = []
    eout = os.path.join(out, 'entries')
    with open(tmp_path, 'rb') as tf:
        for si, shard in enumerate(entry_shards):
            arr = []
            for e in shard:
                start, ln = offsets[e['index']]
                tf.seek(start)
                html = tf.read(ln)
                arr.append({'id': e['id'], 'keys': e['keys'],
                            'nk': e['nk'], 'html': html.decode('utf-8', 'replace')})
            obj = {'shard': 'e-%04d' % si, 'kind': 'entries', 'entries': arr}
            fname = 'e-%04d.json' % si
            fpath = os.path.join(eout, fname)
            json_dump(obj, fpath)
            entry_routing.append({'file': 'entries/%s' % fname,
                                  'count': len(arr),
                                  'bytes': os.path.getsize(fpath)})
            if len(arr) and os.path.getsize(fpath) > MAX_FILE_BYTES:
                print('WARN entry shard over 20MiB:', fname, os.path.getsize(fpath), flush=True)
    os.remove(tmp_path)

    # ------------------------------------------------------------------
    # Extract assets + root style.css + NOTICE
    # ------------------------------------------------------------------
    assets_written = 0
    if mdr is not None and not args.no_assets:
        print('[assets] extracting ...', flush=True)
        for kb, content in mdr.items():
            name = kb.decode('utf-8', 'replace')
            out_rel = asset_index.get(name)
            if out_rel in (None, 'style.css'):
                continue
            fpath = os.path.join(out, out_rel.replace('/', os.sep))
            os.makedirs(os.path.dirname(fpath), exist_ok=True)
            with open(fpath, 'wb') as fh:
                fh.write(content)
            assets_written += 1
    # root style.css from source file content
    if style_path:
        with open(style_path, 'rb') as fh:
            css = fh.read()
        with open(os.path.join(out, 'style.css'), 'wb') as fh:
            fh.write(css)
    # NOTICE.md
    notice = ['# Notice / 授权与署名 — %s' % args.dict_id, '']
    if attr_path and os.path.exists(attr_path):
        notice.append('## ATTRIBUTION.md')
        notice.append('')
        with open(attr_path, 'r', encoding='utf-8', errors='replace') as fh:
            notice.append(fh.read())
        notice.append('')
    if hana_path and os.path.exists(hana_path):
        notice.append('## HanaMinA-LICENSE.txt')
        notice.append('')
        with open(hana_path, 'r', encoding='utf-8', errors='replace') as fh:
            notice.append(fh.read())
    with open(os.path.join(out, 'NOTICE.md'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(notice))

    # deploy templates (_headers / index.html), copied from repo templates/ if present
    tmpl_dir = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'templates'))
    import shutil
    for tf in ('_headers', 'index.html', '404.html'):
        src = os.path.join(tmpl_dir, tf)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(out, tf))

    # ------------------------------------------------------------------
    # manifest.json  (FORMAT §2)
    # ------------------------------------------------------------------
    max_entry_bytes = max((r['bytes'] for r in entry_routing), default=0)
    max_key_bytes = max((max((x['bytes'] for x in rt), default=0) for rt in (routing_keys, routing_rev, routing_read)), default=0)
    title = ''
    revision = ''
    hdr = md.header
    try:
        title = hdr.get(b'Title', b'').decode('utf-8', 'replace')
        desc = hdr.get(b'Description', b'').decode('utf-8', 'replace')
        m = re.search(r'revision[:\s]+([0-9A-Za-z][0-9A-Za-z._-]{2,80})', desc)
        if m:
            revision = m.group(1)
        elif desc.strip():
            revision = 'sha1-' + hashlib.sha1(desc.encode('utf-8')).hexdigest()[:16]
        else:
            revision = 'sha1-' + hashlib.sha1(title.encode('utf-8')).hexdigest()[:16]
    except Exception:
        pass
    qlang, tlang = (args.lang.split('-', 1) + [''])[:2]
    manifest = {
        'format': 'dictPartition/1.0',
        'generated': generated,
        'converter': {'tool': TOOL, 'version': VERSION, 'rules': {
            'R1': 'strip-leading-stylesheet-link',
            'R2': 'entry-link-to-anchor',
            'R3': 'mdd-resource-to-assets',
            'R4': 'passthrough-unusual'}},
        'dict': {
            'id': args.dict_id,
            'title': title,
            'lang': args.lang,
            'queryLangs': [qlang] if qlang else [],
            'targetLangs': [tlang] if tlang else [],
            'revision': revision,
            'license': 'CC BY-SA 4.0',
            'notices': ['NOTICE.md'],
            'source': {'format': 'mdx', 'engineVersion': str(md._version),
                       'file': os.path.relpath(mdx_path, os.path.dirname(out)).replace(os.sep, '/'),
                       'mtime': ''}
        },
        'normalization': ['nfkc', 'kana-fold', 'casefold', 'strip', 'collapse-space'],
        'sortOrder': 'utf-16-code-unit',
        'stats': {
            'entries': num_entries,
            'keys': total_records,
            'keysNorm': distinct_norms,
            'readings': len(reading_items),
            'assets': assets_written,
            'htmlBytesRaw': raw_html_bytes,
            'htmlBytesOut': out_html_bytes,
        },
        'limits': {'maxFileBytes': MAX_FILE_BYTES,
                   'targetEntryShardBytes': TARGET_ENTRY_SHARD_BYTES,
                   'targetKeyShardKeys': TARGET_KEY_SHARD_KEYS,
                   'maxKeyShardBytes': MAX_FILE_BYTES},
        'routing': {
            'keys': routing_keys,
            'rev': routing_rev,
            'readings': routing_read,
            'entryShards': entry_routing,
        },
        'assets': {'index': asset_index,
                   'pathRules': ['backslash-to-slash', 'strip-leading-backslash',
                                 'percent-decode', 'collision-suffix-md5',
                                 'case-preserve-first']},
        'features': {'modes': ['exact', 'prefix', 'suffix'],
                     'readings': bool(routing_read),
                     'deinflect': False, 'fulltext': False, 'audio': False},
    }
    json_dump_pretty(manifest, os.path.join(out, 'manifest.json'))

    # ------------------------------------------------------------------
    # meta/rewrite-log.json
    # ------------------------------------------------------------------
    rewrite_log = {
        'rules': {'R1': cnt.r1_stripped,
                  'R2_resolved': cnt.r2_resolved,
                  'R2_unresolved': cnt.r2_unresolved,
                  'R3_assets': cnt.r3_assets,
                  'R3_style': cnt.r3_style,
                  'R4_sound': cnt.r4_sound,
                  'R4_atlink': cnt.r4_atlink,
                  'R4_anchor_name': cnt.r4_aname},
        'entryLinkTotal': cnt.r2_resolved + cnt.r2_unresolved,
        'stylesheetLinkTagsInSource': link_tag_total,
        'htmlBytesRaw': raw_html_bytes,
        'htmlBytesOut': out_html_bytes,
        'byteDiff': raw_html_bytes - out_html_bytes,
        'version': VERSION,
    }
    json_dump_pretty(rewrite_log, os.path.join(out, 'meta', 'rewrite-log.json'))

    # ------------------------------------------------------------------
    # query-guide.json  (schema/query-guide.schema.json)
    # ------------------------------------------------------------------
    guide = build_query_guide(args.dict_id, args.lang, manifest)
    json_dump_pretty(guide, os.path.join(out, 'query-guide.json'))

    print('[done] entries=%d keys=%d norms=%d readings=%d entry_shards=%d '
          'key_shards=%d max_entry_bytes=%d max_key_bytes=%d' %
          (num_entries, total_records, distinct_norms, len(reading_items),
           len(entry_routing), len(routing_keys), max_entry_bytes, max_key_bytes), flush=True)
    print('OUT:', os.path.abspath(out))


def build_query_guide(dict_id, lang, manifest):
    norm_desc = [
        {'op': 'nfkc',
         'algo': "unicodedata.normalize('NFKC', s) — JS: s.normalize('NFKC')",
         'jsHint': "String.prototype.normalize('NFKC')"},
        {'op': 'kana-fold',
         'algo': 'for each char code c in [0x30A1..0x30FA] map to chr(c-0x60); '
                 'U+30FC prolonged mark has no hiragana form and is left unchanged',
         'jsHint': "s.replace(/[\\u30A1-\\u30FA]/g, ch => String.fromCharCode(ch.charCodeAt(0)-0x60))"},
        {'op': 'casefold',
         'algo': "s.casefold() — JS: s.toLowerCase() (approximate for the CJK/latin set here)",
         'jsHint': "s.toLowerCase()"},
        {'op': 'strip',
         'algo': 's.strip() remove leading/trailing whitespace',
         'jsHint': "s.trim()"},
        {'op': 'collapse-space',
         'algo': "re.sub(r'\\s+', ' ', s) — JS: s.replace(/\\s+/g,' ')",
         'jsHint': "s.replace(/\\s+/g,' ')"},
    ]

    cmp_note = ('Compare keys by UTF-16 code-unit order (JS default < on strings; '
                'in other languages compare s.encode("utf-16-be")).')

    exact = {
        'shardKind': 'keys',
        'algorithm': 'binary-search norm(input) in the routed keys shard; collect all '
                     'consecutive items whose key == norm(input) (repeated norm keys allowed).',
        'pseudocode': (
            'nk = normalize(input)\n'
            'shard = route(manifest.routing.keys, nk)      # binary search on first\n'
            'items = load(shard.file).items                 # [[normKey, ref], ...] sorted\n'
            'lo = lowerBound(items, nk)                      # first key >= nk\n'
            'out = []\n'
            'i = lo\n'
            'while i < len(items) and items[i][0] == nk: out.push(items[i][1]); i++\n'
            'return out'),
        'crossShard': 'If matches reach shard end (lo..end all == nk) continue in next routing.keys shard.'
    }
    prefix = {
        'shardKind': 'keys',
        'algorithm': 'binary-search lower bound of norm(input), then scan forward while key startswith input.',
        'pseudocode': (
            'q = normalize(input)\n'
            'refs = []\n'
            'for shard in routing.keys starting at route(q):    # forward order\n'
            '    items = load(shard.file).items\n'
            '    lo = lowerBound(items, q)\n'
            '    i = lo\n'
            '    while i < len(items) and items[i][0].startsWith(q): refs.push(items[i][1]); i++\n'
            '    if i < len(items): break          # stopped inside shard -> done\n'
            '    # else overflow: continue to next shard (cross-shard prefix continuation)\n'
            'return refs'),
        'crossShard': ('When a prefix run reaches the physical end of a shard, load the next '
                       'shard in routing.keys order and keep scanning while key startsWith q; '
                       'stop at first non-match or last shard. Converter guarantees a prefix group '
                       'never spans more shards than the routing list provides.')
    }
    suffix = {
        'shardKind': 'rev',
        'transform': 'reverse each codepoint of norm(input) (python: s[::-1]); scan as prefix.',
        'algorithm': 'suffix == prefix scan over reversed keys using rev shards.',
        'pseudocode': (
            'q = reverseCodepoints(normalize(input))\n'
            'refs = []\n'
            'for shard in routing.rev starting at routeRev(q):\n'
            '    items = load(shard.file).items\n'
            '    lo = lowerBound(items, q)\n'
            '    i = lo\n'
            '    while i < len(items) and items[i][0].startsWith(q): refs.push(items[i][1]); i++\n'
            '    if i < len(items): break\n'
            'return refs'),
        'crossShard': 'same forward-overflow continuation as prefix, over routing.rev order.'
    }

    steps = [
        {'id': 'normalize', 'title': 'Normalize user input',
         'action': 'Apply manifest.normalization ops in order (nfkc, kana-fold, casefold, strip, collapse-space) via the shared normalize().',
         'pseudocode': 'nk = normalize(input)',
         'inputs': ['raw user query'], 'outputs': ['normalized query key']},
        {'id': 'route', 'title': 'Route to shard',
         'action': 'Binary search manifest.routing.<kind>.first (utf-16 code-unit order) to find the single shard whose first<=nk<=last.',
         'pseudocode': 'idx = upperBound(routing.map(r=>r.first), nk) - 1; return routing[max(idx,0)]',
         'inputs': ['normalized query', 'routing table'], 'outputs': ['shard file path'],
         'errors': ['empty routing -> no results']},
        {'id': 'match', 'title': 'Match within shard',
         'action': 'Per modes.exact/prefix/suffix: binary search + scan; prefix/suffix overflow continues into next shard.',
         'pseudocode': 'see modes.*.pseudocode',
         'inputs': ['shard items', 'normalized query', 'mode'],
         'outputs': ['list of entryRef']},
        {'id': 'candidates', 'title': 'Merge candidates',
         'action': 'Order ["exact","readings","prefix"]: gather exact hits; if sparse consult readings shard (kana); optionally prefix; dedupe by entryRef; cap 20.',
         'pseudocode': 'cands = dedupe(exact ++ readings ++ prefix, by=entryRef).slice(0,20)',
         'inputs': ['exact refs', 'readings refs', 'prefix refs'], 'outputs': ['ordered entryRef list']},
        {'id': 'detail', 'title': 'Load entry detail',
         'action': 'entryRef "shardIndex:pos" -> routing.entryShards[shardIndex].file -> entries[pos].',
         'pseudocode': '[s,i]=entryRef.split(":"); e = load(routing.entryShards[s].file).entries[i]',
         'inputs': ['entryRef'], 'outputs': ['entry object {id,keys,nk,html}'],
         'errors': ['missing shard/index -> fallback to query flow']},
        {'id': 'render', 'title': 'Render HTML',
         'action': 'Inject style.css globally once; render entry.html into a sandboxed container.',
         'pseudocode': 'ensureStyleOnce(style.css); sandbox.innerHTML = entry.html',
         'inputs': ['entry.html'], 'outputs': ['rendered DOM']},
        {'id': 'jump', 'title': 'Handle in-entry jumps',
         'action': 'href="#/e/<id>" -> load that entry id directly; href="#/q/<query>" -> restart at normalize step with that query.',
         'pseudocode': 'if h.startsWith("#/e/") loadById(h.slice(4)); else if h.startsWith("#/q/") search(decodeURI(h.slice(4)))',
         'inputs': ['anchor href'], 'outputs': ['new detail view']},
    ]

    guide = {
        'format': 'dictPartition/1.0',
        'dictId': dict_id,
        'lang': lang,
        'load': {'manifest': 'manifest.json', 'style': 'style.css'},
        'steps': steps,
        'normalization': norm_desc,
        'modes': {'exact': exact, 'prefix': prefix, 'suffix': suffix},
        'candidates': {'order': ['exact', 'readings', 'prefix'],
                       'dedupeBy': 'entryRef', 'limit': 20},
        'jump': {'entryAnchor': '#/e/{id}', 'queryFallback': '#/q/{query}',
                 'resourceRef': 'assets paths from manifest.assets.index; resolve relative to dict root',
                 'externalLink': 'http(s) links left untouched, open in new tab'},
        'render': {'sandbox': 'iframe-srcdoc-allow-scripts',
                   'styleInjection': 'global-once', 'htmlField': 'html'},
        'sharding': {'keyFilePattern': 'index/keys-XXXX.json',
                     'revFilePattern': 'index/rev-XXXX.json',
                     'readingsFilePattern': 'index/readings-XXXX.json',
                     'entryFilePattern': 'entries/e-XXXX.json',
                     'entryRefFormat': '{shardIndex}:{itemIndex}',
                     'maxFileBytes': MAX_FILE_BYTES,
                     'sortOrder': 'utf-16-code-unit'},
        'sortOrderNote': cmp_note,
    }
    return guide


if __name__ == '__main__':
    main()
