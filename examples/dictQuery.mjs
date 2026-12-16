// dictPartition v1.0 参考实现（Node ≥ 18，零依赖）。
// 浏览器端把 loadJson 换成 fetch(url).then(r=>r.json()) 即可，其余逻辑不变。
// 用法:
//   node examples/dictQuery.mjs <distDir> exact  <word>
//   node examples/dictQuery.mjs <distDir> prefix <word> [--limit N]
//   node examples/dictQuery.mjs <distDir> suffix <word> [--limit N]
//   node examples/dictQuery.mjs <distDir> jump   <eNNNNNN>
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

export class DictPartition {
  constructor(dir) { this.dir = dir; this.cache = new Map(); }

  async loadJson(rel) {
    if (!this.cache.has(rel))
      this.cache.set(rel, JSON.parse(await readFile(path.join(this.dir, rel), 'utf-8')));
    return this.cache.get(rel);
  }

  async init() {
    this.manifest = await this.loadJson('manifest.json');
    // entry id -> ref：id 为 0 基序号，等于全局词条序；对累积 count 二分
    const counts = this.manifest.routing.entryShards.map(s => s.count);
    this.cum = []; let acc = 0;
    for (const c of counts) { acc += c; this.cum.push(acc); }
  }

  // query-guide steps.normalize：按 manifest.normalization 顺序
  normalize(s) {
    s = s.normalize('NFKC');
    for (const op of this.manifest.normalization) {
      if (op === 'kana-fold')
        s = s.replace(/[\u30A1-\u30FA]/g, ch => String.fromCharCode(ch.charCodeAt(0) - 0x60));
      else if (op === 'casefold') s = s.toLowerCase();
      else if (op === 'strip') s = s.trim();
      else if (op === 'collapse-space') s = s.replace(/\s+/g, ' ').trim();
    }
    return s;
  }

  // steps.route + steps.match。JS 的 < > 即 utf-16 code-unit 序，与分片排序一致
  async findShard(kind, key) {
    const r = this.manifest.routing[kind];
    let lo = 0, hi = r.length; // upperBound(first <= key)
    while (lo < hi) { const m = (lo + hi) >> 1; if (r[m].first <= key) lo = m + 1; else hi = m; }
    return Math.max(lo - 1, 0);
  }

  async #scan(kind, key, mode) {
    const out = [];
    let si = await this.findShard(kind, key);
    const r = this.manifest.routing[kind];
    while (si < r.length) {
      const shard = await this.loadJson(r[si].file);
      const items = shard.items;
      let lo = 0, hi = items.length;
      while (lo < hi) { const m = (lo + hi) >> 1; if (items[m][0] < key) lo = m + 1; else hi = m; }
      for (let j = lo; j < items.length; j++) {
        const [k, ref] = items[j];
        if (mode === 'exact' ? k !== key : !k.startsWith(key)) return out;
        out.push(ref);
      }
      si++; // 跨片顺序续扫（FORMAT.md §3）
    }
    return out;
  }

  async search(input, mode = 'exact', limit = 20) {
    const nk = this.normalize(input);
    let refs = [];
    if (mode === 'exact' || mode === 'prefix') refs = await this.#scan('keys', nk, 'exact');
    if (mode === 'prefix' && refs.length < limit) {
      const p = await this.#scan('keys', nk, 'prefix');
      refs = dedupe(refs.concat(p));
    }
    if (mode === 'suffix') refs = await this.#scan('rev', [...nk].reverse().join(''), 'prefix');
    if (this.manifest.features.readings && mode !== 'suffix' && refs.length < limit) {
      refs = dedupe(refs.concat(await this.#scan('readings', nk, 'prefix')));
    }
    const entries = [];
    for (const ref of refs.slice(0, limit)) entries.push(await this.entry(ref));
    return entries;
  }

  async entry(ref) {
    const [s, i] = ref.split(':').map(Number);
    return (await this.loadJson(this.manifest.routing.entryShards[s].file)).entries[i];
  }

  // jump：#/e/<id>（id 0 基序号）→ 累积计数二分定位分片；#/q/<query> → 重入 search
  async entryById(id) {
    const n = Number(id.slice(1));
    let lo = 0, hi = this.cum.length - 1;
    while (lo < hi) { const m = (lo + hi) >> 1; if (this.cum[m] <= n) lo = m + 1; else hi = m; }
    const before = lo ? this.cum[lo - 1] : 0;
    return this.entry(`${lo}:${n - before}`);
  }
}

const dedupe = a => [...new Set(a)];

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , dir, mode, word, ...rest] = process.argv;
  const limit = Number(rest.find(r => r.startsWith('--limit'))?.split('=')[1] ?? rest[rest.indexOf('--limit') + 1] ?? 20);
  const d = new DictPartition(dir);
  await d.init();
  const hits = mode === 'jump' ? [await d.entryById(word)] : await d.search(word, mode, limit);
  console.log(`${mode} ${word}: ${hits.length} hit(s)`);
  for (const e of hits.slice(0, 5)) console.log(` ${e.id} [${e.keys.join(', ')}] ${e.html.replace(/<[^>]+>/g, '').slice(0, 60)}…`);
}
