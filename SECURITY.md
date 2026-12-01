# Security

## 报告

请通过赛事平台或仓库维护者的私密渠道报告安全问题，不要在公开 Issue 中贴出凭据、可复现的
攻击载荷或用户数据。

## 已知边界

- 上传试玩在 Linux + seccomp 网络隔离下运行；非 Linux 只允许绑定回环地址。
- 上传路径做 zip-slip、zip-bomb、SSRF（内网/回环/保留地址）与文件身份校验。
- 下载路由只允许 `games/` 与 `out/packs/` 下的文件；其他路径 403。
- 模型建议必须通过源码/行为证据核验，未核验建议整条丢弃并披露拒绝数量。
- 默认 Docker seccomp 臂在 Chromium 下会因 `No usable sandbox` 失败；这是真实局限，
  不用 `--no-sandbox` 换绿；官方 profile 臂通过时不代表默认臂也通过。
