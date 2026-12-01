# 魔搭创空间部署与匿名验收

> 本文是操作方案，不是上线回执。构建、推送、配置凭据、发布与正式提交均由用户本人完成；
> 助手只做本地验收和只读复核。DGX Spark 单台方案见 [`dgx-spark/README.md`](dgx-spark/README.md)，
> Spark 真机读数仍未测，不得写成实测。

## 1. 部署边界

- 服务监听 `0.0.0.0:7860`；非 Linux 本机只允许回环地址。
- 公开上传试玩依赖 Linux seccomp 网络隔离。默认 Docker seccomp 臂历史 rc=1，
  根因为 Chromium `No usable sandbox`；不得关闭沙箱换绿。
- 上传原件下载必须返回 **403**；复现包下载必须返回 **200**。
- 构建镜像需要下载 Python 依赖与 Chromium 时必须先获用户授权，下载内容放
  `D:\AI游戏比赛`。只有基础镜像、依赖与浏览器已在本机缓存时，才可使用：

```bash
docker build --pull=false --network none -t playtest-upload-safety:<digest> .
```

## 2. 模型环境变量

只配置下列变量名，不在文档、日志或截图中记录值：

| 变量 | 用途 |
|---|---|
| `PLAYTEST_BASE_URL` | OpenAI 兼容推理端点 |
| `PLAYTEST_API_KEY` | 推理端点凭据 |
| `PLAYTEST_MODEL` | 模型标识 |
| `MODELSCOPE_API_TOKEN` | 魔搭 API Inference 的替代凭据来源 |

`/healthz` 的 `model` 字段只表示配置是否完整：

- `configured`：必要配置存在，**不代表端点当前可用**；
- `degraded`：配置不完整，相关能力不可用；界面和报告必须如实标注。

健康检查不输出 key、token、base_url、model 名称或 cookie：

```json
{
  "status": "ok",
  "digest": "<64位SHA-256>",
  "model": "configured|degraded",
  "runs": 0
}
```

## 3. 公开匿名 smoke

必须使用本次真实运行产生的三个地址，不猜下载地址：

```bash
python tools/public_smoke.py \
  --url '<公开实例首页>' \
  --original-url '<本次运行上传原件的真实下载URL>' \
  --pack-url '<本次运行复现包的真实下载URL>' \
  --output '<仓外证据目录>/public-smoke.json'
```

通过条件：首页 200、`/healthz` 200 且 schema 有效、模型状态如实、上传原件 403、
复现包 200。工具拒绝 localhost、回环/私网 IP 与内嵌 userinfo，输出会去掉 URL 的
userinfo、query 与 fragment。完整公开竖切验收另跑 `tests/release_public.py`，它会把
三个实例的健康摘要与匿名 clone 的 `source_digest` 对账。

## 4. 证据与回执

每次验收保留命令、真实退出码、日志/JSON 与截图路径。公开 HEAD/tree、页面字节和
部署回执由用户操作后补齐；旧树标记 `superseded`，不删历史红牌。未部署、未发布或
未取得回执时，状态保持“未测”，不得以本文或历史通过记录代替当前公开字节证据。
