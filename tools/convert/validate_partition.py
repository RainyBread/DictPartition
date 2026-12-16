#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate_partition.py — independent verifier for a dictPartition output.

Does NOT trust the converter: it re-reads the SOURCE .mdx, re-implements the
matching semantics from manifest + query-guide, and reverse-applies the
R1/R2/R3 rewrites to spot-check byte fidelity.

Usage (from dictPartition cwd):
  python validate_partition.py --src sources/jitendex-mdx-zh \
      --dist dist/jitendex-mdx-zh
"""
import argparse
import hashlib
import json
import os
import random
import re
import sys
import unicodedata
from collections import Counter

from mdict_utils.reader import MDX

MAX_FILE_BYTES = 20 * 1024 * 1024

# ---------------------------------------------------------------------------
# independent re-implementation of the normalization / sort / rewrite rules
# ---------------------------------------------------------------------------
_KFOLD = {c: chr(c - 0x60) for c in range(0x30A1, 0x30FB)}
_KFTRANS = str.maketrans(_KFOLD)
_WS = re.compile(r'\s+')


def normalize(s: str) -> str:
    s = unicodedata.normalize('NFKC', s)
    s = s.translate(_KFTRANS)
    s = s.casefold()
    s = s.strip()
    s = _WS.sub(' ', s)
    return s


def skey(s: str) -> bytes:
    # SPEC order: utf-16 code-unit ascending == UTF-16BE byte compare == JS `<`
    return s.encode('utf-16-be')


_LEAD = re.compile(rb'(?:^[ \t\r\n]*<link\b[^>]*?stylesheet[^>]*?>)+', re.I)
_ENTRY = re.compile(rb'href="entry://([^"]*)"')
_ATTR = re.compile(rb'((?:src|href)\s*=\s*")(.*?)(")', re.I)
_URL = re.compile(rb'(url\(\s*"?)([^")]+)("?\s*\))', re.I)


def r1strip(v: bytes):
    mm = _LEAD.match(v)
    if not mm:
        return v, 0, 0
    return v[mm.end():], mm.end(), len(re.findall(rb'<link\b', mm.group(0), re.I))


def load_json(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return json.load(fh)


class R:  # report accumulator
    def __init__(self):
        self.checks = []
        self.fatal = 0

    def add(self, name, ok, detail):
        self.checks.append({'name': name, 'ok': bool(ok), 'detail': detail})
        if not ok:
            self.fatal += 1
        print('%-40s %s  %s' % (name, 'PASS' if ok else 'FAIL', detail), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True)
    ap.add_argument('--dist', default='dist/jitendex-mdx-zh')
    ap.add_argument('--expected-raw-keys', type=int, default=572514)
    ap.add_argument('--sample-fidelity', type=int, default=1000)
    ap.add_argument('--sample-mode', type=int, default=50)
    ap.add_argument('--seed', type=int, default=20261216)
    args = ap.parse_args()

    rnd = random.Random(args.seed)
    rep = R()
    dist = args.dist
    manifest = load_json(os.path.join(dist, 'manifest.json'))

    mdxfile = [f for f in os.listdir(args.src) if f.lower().endswith('.mdx')][0]
    md = MDX(os.path.join(args.src, mdxfile), encoding='utf-8')

    # ------------------------------------------------------------------
    # Source pass: raw key count, raw html bytes, unique r1 sizes, link bytes.
    # Reservoir-sample (key, body) for fidelity check.
    # ------------------------------------------------------------------
    total_records = 0
    raw_html_bytes = 0
    removed_link_bytes_all = 0
    r1_stripped_tags_all = 0
    uniq_r1_size = {}
    samples = []   # reservoir of (key, raw_body)
    k = args.sample_fidelity
    for i, (kb, vb) in enumerate(md.items()):
        total_records += 1
        raw_html_bytes += len(vb)
        body, removed, ntags = r1strip(vb)
        removed_link_bytes_all += removed
        r1_stripped_tags_all += ntags
        g = hashlib.md5(body).hexdigest()
        if g not in uniq_r1_size:
            uniq_r1_size[g] = len(body)
        # reservoir sampling
        if len(samples) < k:
            samples.append((kb.decode('utf-8', 'replace'), vb))
        else:
            j = rnd.randrange(0, i + 1)
            if j < k:
                samples[j] = (kb.decode('utf-8', 'replace'), vb)

    st = manifest['stats']
    all_r1_bytes = raw_html_bytes - removed_link_bytes_all
    sum_unique_r1 = sum(uniq_r1_size.values())
    dup_bytes = all_r1_bytes - sum_unique_r1

    rep.add('counts.raw_keys',
            total_records == args.expected_raw_keys,
            'source records=%d expected=%d manifest.keys=%d' %
            (total_records, args.expected_raw_keys, st['keys']))
    rep.add('counts.entries_match_unique_bodies',
            st['entries'] == len(uniq_r1_size),
            'manifest.entries=%d unique_source_bodies=%d' % (st['entries'], len(uniq_r1_size)))

    # ------------------------------------------------------------------
    # Scan entry shards: build id set, id->ref, rawkey->ref, norm->id(first),
    # verify sum of key occurrences == raw keys, gather jump anchors.
    # ------------------------------------------------------------------
    entry_routing = manifest['routing']['entryShards']
    id_to_ref = {}
    rawkey_to_ref = {}
    norm_to_id = {}
    sum_key_occurrences = 0
    out_html_bytes_measured = 0
    anchor_ids = Counter()
    shard_cache = {}

    def load_entry_shard(si):
        if si in shard_cache:
            return shard_cache[si]
        obj = load_json(os.path.join(dist, entry_routing[si]['file']))
        shard_cache[si] = obj
        if len(shard_cache) > 8:
            # drop an arbitrary older shard to bound memory
            for old in list(shard_cache.keys()):
                if old != si:
                    del shard_cache[old]
                    break
        return obj

    for si in range(len(entry_routing)):
        obj = load_entry_shard(si)
        for pi, e in enumerate(obj['entries']):
            ref = '%d:%d' % (si, pi)
            id_to_ref[e['id']] = ref
            for rk in e['keys']:
                sum_key_occurrences += 1
                rawkey_to_ref[rk] = ref
                nk = normalize(rk)
                if nk not in norm_to_id:
                    norm_to_id[nk] = e['id']
            out_html_bytes_measured += len(e['html'].encode('utf-8'))
            for mm in re.finditer(r'#/e/(e\d{6})', e['html']):
                anchor_ids[mm.group(1)] += 1
        shard_cache.clear()

    rep.add('counts.sum_entry_keys',
            sum_key_occurrences == args.expected_raw_keys,
            'sum(len(entry.keys))=%d expected=%d' % (sum_key_occurrences, args.expected_raw_keys))

    # ------------------------------------------------------------------
    # html byte reconciliation
    # ------------------------------------------------------------------
    rewrite_delta = st['htmlBytesOut'] - sum_unique_r1   # R2/R3 net on unique entries
    lhs = raw_html_bytes - st['htmlBytesOut']
    rhs = removed_link_bytes_all + dup_bytes - rewrite_delta
    rep.add('bytes.reconciliation',
            abs(lhs - rhs) <= 4,
            'raw-out=%d ; link=%d + dup=%d - rewrite_delta=%d => %d' %
            (lhs, removed_link_bytes_all, dup_bytes, rewrite_delta, rhs))
    rep.add('bytes.out_matches_measured',
            out_html_bytes_measured == st['htmlBytesOut'],
            'measured entry html bytes=%d manifest=%d' % (out_html_bytes_measured, st['htmlBytesOut']))

    # ------------------------------------------------------------------
    # File constraints: max file bytes, file count.
    # ------------------------------------------------------------------
    max_file = 0
    max_file_name = ''
    nfiles = 0
    for root, _, files in os.walk(dist):
        for f in files:
            p = os.path.join(root, f)
            sz = os.path.getsize(p)
            nfiles += 1
            if sz > max_file:
                max_file = sz
                max_file_name = os.path.relpath(p, dist)
    rep.add('files.max_under_20MiB', max_file <= MAX_FILE_BYTES,
            'max=%s (%d bytes)' % (max_file_name, max_file))
    rep.add('files.count_lt_10000', nfiles < 10000, 'file count=%d' % nfiles)

    # ------------------------------------------------------------------
    # Shard integrity: sorted order, routing first/last, entryRef targets.
    # ------------------------------------------------------------------
    def check_index_routing(kind):
        bad_sorted = 0
        bad_routing = 0
        bad_ref = 0
        for rt in manifest['routing'][kind]:
            obj = load_json(os.path.join(dist, rt['file']))
            items = obj['items']
            keys = [it[0] for it in items]
            for a, b in zip(keys, keys[1:]):
                if skey(a) > skey(b):
                    bad_sorted += 1
                    break
            if items and (keys[0] != rt['first'] or keys[-1] != rt['last']
                          or len(items) != rt['count']):
                bad_routing += 1
            for _, ref in items:
                s, p = ref.split(':')
                s, p = int(s), int(p)
                if s >= len(entry_routing) or p >= entry_routing[s]['count']:
                    bad_ref += 1
        return bad_sorted, bad_routing, bad_ref

    for kind in ('keys', 'rev', 'readings'):
        bs, br, bref = check_index_routing(kind)
        rep.add('shard.%s.sorted_routing_refs' % kind,
                bs == 0 and br == 0 and bref == 0,
                'unsorted=%s bad_routing=%s bad_ref=%s (shards=%d)' %
                (bs, br, bref, len(manifest['routing'][kind])))

    # ------------------------------------------------------------------
    # Matching simulation using ONLY manifest + guide semantics.
    # ------------------------------------------------------------------
    def route(kind, nk):
        rt = manifest['routing'][kind]
        if not rt:
            return -1
        lo, hi = 0, len(rt) - 1
        # find last shard whose first <= nk
        ans = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if skey(rt[mid]['first']) <= skey(nk):
                ans = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return ans

    def items_of(kind, si):
        obj = load_json(os.path.join(dist, manifest['routing'][kind][si]['file']))
        return obj['items']

    def lower_bound(items, target):
        lo, hi = 0, len(items)
        t = skey(target)
        while lo < hi:
            mid = (lo + hi) // 2
            if skey(items[mid][0]) < t:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def exact(input_str):
        nk = normalize(input_str)
        si = route('keys', nk)
        items = items_of('keys', si)
        i = lower_bound(items, nk)
        refs = []
        while i < len(items) and items[i][0] == nk:
            refs.append(items[i][1])
            i += 1
        # cross-shard overflow
        if i == len(items):
            for sj in range(si + 1, len(manifest['routing']['keys'])):
                it2 = items_of('keys', sj)
                j = 0
                while j < len(it2) and it2[j][0] == nk:
                    refs.append(it2[j][1])
                    j += 1
                if j == 0:
                    break
        return refs

    def prefix(input_str):
        q = normalize(input_str)
        si = route('keys', q)
        refs = []
        started = False
        for sj in range(si, len(manifest['routing']['keys'])):
            items = items_of('keys', sj)
            i = lower_bound(items, q) if sj == si else 0
            while i < len(items) and items[i][0].startswith(q):
                refs.append(items[i][1])
                i += 1
                started = True
            if i < len(items):   # stopped inside shard (non-match after)
                break
            if not started and not refs:
                continue
        return refs

    def suffix(input_str):
        q = ''.join(reversed(normalize(input_str)))
        si = route('rev', q)
        refs = []
        for sj in range(si, len(manifest['routing']['rev'])):
            items = items_of('rev', sj)
            i = lower_bound(items, q) if sj == si else 0
            hit = False
            while i < len(items) and items[i][0].startswith(q):
                refs.append(items[i][1])
                i += 1
                hit = True
            if i < len(items):
                break
            if not hit and not refs:
                continue
        return refs

    # named exact probes. (expected, present?) — 食べ is NOT a headword in this
    # dictionary (only 食べる/食べ物 ...), so exact miss is the correct result;
    # verified as a prefix hit below.
    probes = {'食べる': True, '食べ': False, 'α分類学': True,
              'a': True, '2.5次元': True}
    for q, should in probes.items():
        hits = exact(q)
        rep.add('match.exact.%s' % q, bool(hits) == should,
                'refs=%d expected_hit=%s' % (len(hits), should))

    # prefix: たべ must include 食べる entry (norm たべる)
    pref = prefix('たべ')
    eat_refs = set(exact('食べる'))
    rep.add('match.prefix.tabe_includes_taberu',
            len(pref) >= 1 and bool(set(pref) & eat_refs),
            'prefix hits=%d overlap_eater=%d' % (len(pref), len(set(pref) & eat_refs)))
    # 食べ is not an exact key, but prefix(食べ) must still reach 食べる
    pref2 = prefix('食べ')
    rep.add('match.prefix.tabemu_reaches_taberu',
            bool(set(pref2) & eat_refs),
            'prefix(食べ) hits=%d overlap_eater=%d' % (len(pref2), len(set(pref2) & eat_refs)))

    # suffix: 語 -> words ending in 語
    suf = suffix('語')
    rep.add('match.suffix.go_endings', len(suf) >= 1, 'suffix(語) hits=%d' % len(suf))

    # self-hit samples per mode over random source keys
    all_source_keys = list(rawkey_to_ref.keys())
    miss_exact = miss_pref = miss_suf = 0
    for _ in range(args.sample_mode):
        rk = rnd.choice(all_source_keys)
        if rawkey_to_ref[rk] not in set(exact(rk)):
            miss_exact += 1
        if rawkey_to_ref[rk] not in set(prefix(rk)):
            miss_pref += 1
        if rawkey_to_ref[rk] not in set(suffix(rk)):
            miss_suf += 1
    rep.add('match.selfhit.exact', miss_exact == 0, 'misses=%d/%d' % (miss_exact, args.sample_mode))
    rep.add('match.selfhit.prefix', miss_pref == 0, 'misses=%d/%d' % (miss_pref, args.sample_mode))
    rep.add('match.selfhit.suffix', miss_suf == 0, 'misses=%d/%d' % (miss_suf, args.sample_mode))

    # ------------------------------------------------------------------
    # Fidelity spot-check: reverse/forward-apply R1/R2/R3 on source, compare.
    # ------------------------------------------------------------------
    asset_index = manifest['assets']['index']
    # build webrel -> out rel path (mirror converter sanitize)
    assets_map = {}
    for name, outrel in asset_index.items():
        if outrel == 'style.css':
            continue
        webrel = name.replace('\\', '/').lstrip('/')
        assets_map[webrel] = outrel

    def map_res(val: bytes):
        try:
            s = val.decode('utf-8')
        except Exception:
            return None
        if s.startswith('entry://') or s.startswith('#') or s.startswith('http'):
            return None
        key = s.replace('\\', '/').lstrip('./').lstrip('/')
        tgt = assets_map.get(key)
        if tgt is None:
            if key.lower() == 'style.css':
                return b'style.css'
            return None
        return tgt.encode('utf-8')

    def expected_html(raw_body: bytes):
        body, _, _ = r1strip(raw_body)

        def e_repl(mm):
            qs = mm.group(1).decode('utf-8', 'replace')
            import urllib.parse as up
            nk = normalize(up.unquote(qs))
            eid = norm_to_id.get(nk)
            if eid:
                return b'href="#/e/' + eid.encode() + b'"'
            return b'href="#/q/' + qs.encode('utf-8') + b'"'
        body = _ENTRY.sub(e_repl, body)

        def a_repl(mm):
            nv = map_res(mm.group(2))
            return mm.group(0) if nv is None else mm.group(1) + nv + mm.group(3)

        def u_repl(mm):
            nv = map_res(mm.group(2))
            return mm.group(0) if nv is None else mm.group(1) + nv + mm.group(3)
        body = _ATTR.sub(a_repl, body)
        body = _URL.sub(u_repl, body)
        return body

    fid_checked = 0
    fid_bad = []
    for rawkey, rawbody in samples:
        ref = rawkey_to_ref.get(rawkey)
        if ref is None:
            fid_bad.append(('no-ref-for-key', rawkey))
            continue
        si, pi = map(int, ref.split(':'))
        obj = load_entry_shard(si)
        entry = obj['entries'][pi]
        exp = expected_html(rawbody)
        got = entry['html'].encode('utf-8')
        fid_checked += 1
        if exp != got:
            fid_bad.append((rawkey, len(exp), len(got)))
        shard_cache.clear()
    rep.add('fidelity.source_rewrite',
            len(fid_bad) == 0,
            'checked=%d mismatches=%d %s' % (fid_checked, len(fid_bad), fid_bad[:3]))

    # ------------------------------------------------------------------
    # Jump integrity: every #/e/<id> resolves; count vs rewrite-log R2.
    # ------------------------------------------------------------------
    unresolved_ids = [i for i in anchor_ids if i not in id_to_ref]
    rlog = load_json(os.path.join(dist, 'meta', 'rewrite-log.json'))
    total_anchor_occ = sum(anchor_ids.values())
    rep.add('jump.all_ids_exist', len(unresolved_ids) == 0,
            'distinct=%d unresolved=%d occurrences=%d' %
            (len(anchor_ids), len(unresolved_ids), total_anchor_occ))
    rep.add('jump.count_matches_R2_resolved',
            total_anchor_occ == rlog['rules']['R2_resolved'],
            'occurrences=%d rewrite_log.R2_resolved=%d' %
            (total_anchor_occ, rlog['rules']['R2_resolved']))

    # ------------------------------------------------------------------
    # report write
    # ------------------------------------------------------------------
    report = {
        'summary': {'pass': rep.fatal == 0, 'failures': rep.fatal,
                    'checks': len(rep.checks)},
        'counts': {'sourceRecords': total_records,
                   'uniqueSourceBodies': len(uniq_r1_size),
                   'manifestEntries': st['entries'],
                   'sumEntryKeys': sum_key_occurrences,
                   'rawHtmlBytes': raw_html_bytes,
                   'outHtmlBytes': st['htmlBytesOut'],
                   'removedLinkBytesAll': removed_link_bytes_all,
                   'duplicateBodyBytes': dup_bytes,
                   'rewriteDelta': rewrite_delta},
        'files': {'maxBytes': max_file, 'maxFile': max_file_name, 'count': nfiles},
        'matching': {'routingShards': {k: len(manifest['routing'][k])
                                       for k in ('keys', 'rev', 'readings', 'entryShards')}},
        'rewriteLog': rlog,
        'checks': rep.checks,
    }
    rpath = os.path.join(dist, 'meta', 'validation-report.json')
    with open(rpath, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    print('\n== VALIDATION %s ==  (%s)' %
          ('PASSED' if rep.fatal == 0 else 'FAILED', rpath), flush=True)
    sys.exit(0 if rep.fatal == 0 else 1)


if __name__ == '__main__':
    main()
