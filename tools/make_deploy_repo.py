"""Generate a ready-to-push Cloudflare Pages deploy repo from a dictPartition dist dir.

Usage (repo root):
  python tools/make_deploy_repo.py --dist dist/jitendex-mdx-zh --out deploy/jitendex-mdx-zh-site
Result layout:
  deploy/<id>-site/
    site/                     # 站点根 = Pages output directory（词典全部产物 + viewer 作 index.html）
    .github/workflows/deploy.yml
    README.md                 # 两种部署方式（Git 集成 / Actions+wrangler）
  并自动完成 git init + 初始提交（不 push、不建远端）。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, '..'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dist', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--viewer', default=os.path.join(REPO, 'templates', 'viewer.html'))
    args = ap.parse_args()

    dist = os.path.abspath(args.dist)
    out = os.path.abspath(args.out)
    manifest = json.load(open(os.path.join(dist, 'manifest.json'), encoding='utf-8'))
    if manifest.get('format') != 'dictPartition/1.0':
        sys.exit('manifest.format 非 dictPartition/1.0: %r' % manifest.get('format'))
    if os.path.exists(out):
        sys.exit('输出目录已存在，拒绝覆盖: %s' % out)

    site = os.path.join(out, 'site')
    shutil.copytree(dist, site)
    viewer_src = os.path.abspath(args.viewer)
    if os.path.exists(viewer_src):
        shutil.copyfile(viewer_src, os.path.join(site, 'index.html'))
    else:
        print('警告: 未找到 viewer 模板 %s，index.html 保持说明页' % viewer_src)

    wf = os.path.join(out, '.github', 'workflows')
    os.makedirs(wf, exist_ok=True)
    shutil.copyfile(os.path.join(REPO, 'templates', 'deploy-workflow.yml'),
                    os.path.join(wf, 'deploy.yml'))

    dict_id = manifest['dict']['id']
    tmpl = open(os.path.join(REPO, 'templates', 'deploy-readme.md'), encoding='utf-8').read()
    readme = tmpl.format(
        TITLE=manifest['dict'].get('title', dict_id), DICT_ID=dict_id,
        LANG=manifest['dict'].get('lang', '?'), ENTRIES=manifest['stats']['entries'],
        KEYS=manifest['stats']['keys'], LICENSE=manifest['dict'].get('license', '见 NOTICE.md'))
    with open(os.path.join(out, 'README.md'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(readme)

    n_files = sum(len(fs) for _, _, fs in os.walk(site))
    subprocess.run(['git', 'init', '-q', '-b', 'main', out], check=True)
    subprocess.run(['git', '-C', out, 'add', '-A'], check=True)
    subprocess.run(['git', '-C', out, 'commit', '-qm',
                    'dictPartition site: %s (%s entries / %s keys)' %
                    (dict_id, manifest['stats']['entries'], manifest['stats']['keys'])], check=True)
    print('完成: %s（site/ 共 %d 文件）' % (out, n_files))
    print('下一步: 建 GitHub 空仓库并 push，然后按 README 两种方式之一部署')


if __name__ == '__main__':
    main()
