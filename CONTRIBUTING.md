# Contributing

## 开发环境

- Python 3.10+（生产容器为 3.12），Node 仅用于 Playwright 驱动。
- 安装：`pip install -r requirements.txt`，再 `python -m playwright install chromium`。
- 不提交 `.playtest.env`、token、cookie、私钥或任何实测凭据。

## 验证

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 python -B tools/check_docs.py
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 python -B tools/check_package.py
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 python -B tools/certify.py fast
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 python -B tests/release_ui.py
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 python -B tests/release_quickstart.py
```

发布候选先冻结源码，再把认证日志和 `latest.json` 写到源树外；不得在认证期间修改候选树。

```bash
python -B tools/certify.py full --evidence ../raw/sprint-1126/full-manual
python -B tools/soak.py . --runs 3 --evidence ../raw/sprint-1126/soak-manual
```

`soak` 串行执行 full，任一失败立即停止；证据目录必须为空，已有历史证据不会被覆盖。
安装包还需构建真实 wheel 并审计包内 `probe/*.js` 与凭据文件：

```bash
python -m build --wheel --outdir dist
python -B tools/check_package.py --wheel dist/*.whl
```

任何行为改动先写失败测试，保留 RED 日志，再写最小实现并跑 GREEN。不要为了通过测试放宽
判据、删除 FAIL 或改写历史红牌。

## 适配器

新增游戏适配器请遵循 [`protocol/GSPP.md`](protocol/GSPP.md)：`read / actions / apply` 必需，
`isOver / isWin / snapshot / restore / invariants` 按能力声明。注册模式行数用
`python tools/adapter_linecount.py` 现读，不把数字抄进文档。

## 提交

提交前确认没有把 `out/`、`evidence/runs/`、缓存或凭据带进 diff。PR 描述写清：改了什么、
怎么验证、哪些限制未测。
