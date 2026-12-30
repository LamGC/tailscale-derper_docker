# Tailscale DERP 单容器部署

[English](README.md) | 中文

一个容器运行一个 `derper`。默认开启客户端验证，在容器里运行同版本的 `tailscaled`，使用独立的登录会话。使用 Docker 桥接网络，无需宿主机安装 Tailscale、挂载 TUN 设备、授予 `NET_ADMIN` 或开启特权模式。

**升级注意**　旧版默认开放中继，新版默认要求登录。公开节点需显式设为 `DERP_ENABLE_VERIFY_CLIENTS=false`。原有的宿主机 socket 挂载仍受支持。升级前请找到并保留原来的状态卷和证书。

## 镜像和版本

[GitHub 容器镜像仓库](https://github.com/LamGC/tailscale-derper_docker/pkgs/container/tailscale-derper) 提供 Linux AMD64 和 ARM64 镜像，Docker 会自动选择架构。日常部署用 `latest`，固定正式版用 `vX.Y.Z`。要试用上游开发分支，选择 `main` 或固定日期的 `main-YYYYMMDD`。下表的提交链接指向对应的 Tailscale 源码。

<!-- ghcr-tags:start -->

| 镜像 | Tailscale 提交 |
|---|---|
| `ghcr.io/lamgc/tailscale-derper:latest` | [`d2641f8fb862`](https://github.com/tailscale/tailscale/commit/d2641f8fb86254fe12d145ff57e6846603ef0257) |
| `ghcr.io/lamgc/tailscale-derper:v1.106.7` | [`d2641f8fb862`](https://github.com/tailscale/tailscale/commit/d2641f8fb86254fe12d145ff57e6846603ef0257) |
| `ghcr.io/lamgc/tailscale-derper:main` | [`71dd0c84df5f`](https://github.com/tailscale/tailscale/commit/71dd0c84df5ff1b85cbe07bf5bdcef1a51b48238) |
| `ghcr.io/lamgc/tailscale-derper:main-20261225` | [`71dd0c84df5f`](https://github.com/tailscale/tailscale/commit/71dd0c84df5ff1b85cbe07bf5bdcef1a51b48238) |

<!-- ghcr-tags:end -->

本项目的镜像可匿名拉取。若使用私有镜像包，先按 [GHCR 登录说明](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry) 执行 `docker login ghcr.io -u 你的GitHub用户名`，在密码提示处粘贴具有 `read:packages` 权限的个人访问令牌（classic）。该账号需要有镜像包读取权限。镜像仓库登录与容器内的 Tailscale 登录相互独立。

## 快速部署

准备一个解析到服务器的域名，确保公网 TCP 80、443 和 UDP 3478 可达，宿主机上没有其他服务占用这组端口。使用 Docker Engine 25 或更高版本。下面两种方式任选一种。

### 直接运行镜像

替换 `derp.example.org`。要自动登录，先在当前终端导出 `TS_AUTHKEY`，并在 `docker run` 的镜像名前加 `-e TS_AUTHKEY`。留空时通过日志中的链接登录。

```bash
docker pull ghcr.io/lamgc/tailscale-derper:latest
docker run -d --name derp-one --restart unless-stopped \
  -e DERP_DOMAIN=derp.example.org -e TS_HOSTNAME=derp-one \
  -p 443:443 -p 80:80 -p 3478:3478/udp \
  -v one-derper:/var/lib/derper -v one-ts:/var/lib/tailscale \
  -v one-certs:/certs ghcr.io/lamgc/tailscale-derper:latest
docker logs -f derp-one
```

### 使用 Docker Compose

在仓库根目录执行以下命令，使用支持 `!override` 和 `!reset` 的新版 Compose。

```bash
cp .env.example .env
# 编辑 .env，至少替换 DERP_DOMAIN 和 TS_HOSTNAME
docker compose -p derp-one -f compose.yaml -f compose.ghcr.yaml up -d --pull always
docker compose -p derp-one logs -f derper
```

可在 `.env` 中用 `DERP_IMAGE_TAG` 指定上表中的标签，如 `latest`。升级时保留同一项目名和数据卷，再次执行上面的 `up` 命令。下文中使用 `--build` 的示例从源码构建。如需使用 GHCR，在 `up` 前加 `-f compose.ghcr.yaml`，并把 `--build` 换为 `--pull always`。

### 完成登录并验证

1. 首次启动时，留空 `TS_AUTHKEY` 即可在日志里看到登录链接。打开链接并选择目标 Tailnet。也可以在启动前将授权密钥填入 `.env` 的 `TS_AUTHKEY`，让容器自动登录。如需设备审批，在管理后台批准该节点。请勿分享登录链接。
2. 容器确认登录并能查询本机身份后才启动中继。等待期间健康状态可能为 `unhealthy`。按 Ctrl+C 退出日志，服务继续运行。
3. 用 `docker exec derp-one tailscale status` 确认账号。使用 Compose 时执行 `docker compose -p derp-one exec derper tailscale status`。执行 `curl -fsS https://derp.example.org/derp/probe` 检查 TLS，成功时通常没有响应正文。第一次 TLS 请求会触发 Let's Encrypt 签发。
4. 将节点加入目标 Tailnet 的 [DERP 配置](https://tailscale.com/kb/1232/derp-servers)。确保策略允许验证节点看到需要使用它的客户端。登录本身不会把自建中继加入客户端的 DERP 列表。

以下为合并到 Tailnet 策略中的示例片段。替换域名，选择未占用的区域编号，保留原有区域。客户端可以用 `tailscale netcheck` 检查可达性。

```json
{
  "derpMap": {
    "Regions": {
      "901": {
        "RegionID": 901,
        "RegionCode": "own1",
        "RegionName": "Private DERP 1",
        "Nodes": [
          {"Name": "901a", "RegionID": 901, "HostName": "derp.example.org", "DERPPort": 443, "STUNPort": 3478}
        ]
      }
    }
  }
}
```

### 从离线文件导入

如果已有通过 `docker save` 导出的镜像，按架构选择文件，例如执行 `docker load -i tailscale-derper-amd64.tar.gz`。跳过 `docker pull`，将运行命令中的镜像名替换为导入时显示的名称（如 `tailscale-derper:local`）。Tailscale 登录和公网证书签发仍需联网。

## 使用已有证书，同机运行多个实例

每个实例准备独立的配置文件和证书目录。下面的 `a.env` 使用宿主机的 TCP 8443 和 UDP 3479，容器内仍使用 443 和 3478。手动证书模式关闭 HTTP。

```dotenv
DERP_DOMAIN=a.example.org
TS_HOSTNAME=derp-a
CERT_DIR=/srv/derp-a/certs
PUBLISH_HTTPS=8443
PUBLISH_STUN=3479
```

将含完整证书链的 `a.example.org.crt` 和私钥 `a.example.org.key` 放入该目录。给 `b.env` 设置另一组域名、设备名、路径和端口，例如 9443 和 3480。可按 `192.0.2.10:443` 的格式限定宿主机监听 IP。

```bash
docker compose --env-file a.env -p derp-a -f compose.yaml -f compose.manual.yaml up -d --build
docker compose --env-file b.env -p derp-b -f compose.yaml -f compose.manual.yaml up -d --build
docker compose --env-file a.env -p derp-a -f compose.yaml -f compose.manual.yaml logs -f derper
```

- 每个项目使用不同的 `-p`，不要共享可写卷。日常操作继续使用相同的 `--env-file`、`-p` 和 `-f` 参数。手动证书更新后执行 `restart derper`。
- 宿主机进程及其他容器必须避开相同的 IP、端口和协议组合。DERP 配置使用客户端实际访问的公网端口。ACME 模式应保持公网标准端口可达。
- [上游部署说明](https://github.com/tailscale/tailscale/blob/main/cmd/derper/README.md) 建议每个 DERP 使用独立公网 IP。端口隔离能解决本机监听冲突，不能保证多个同 IP 节点在同一 Tailnet 的选路效果。未配置 mesh 的节点请分配不同区域，避免使用普通 HTTP 反向代理。

## 无人值守登录

在目标 Tailnet 创建非临时设备的授权密钥。使用 `docker run` 时，可通过 `-e TS_AUTHKEY` 传入已导出的同名环境变量。有 Docker 查看权限的人可以看到容器环境变量，建议用只读文件传入密钥。

使用 Compose 时，保持 `TS_AUTHKEY` 为空，并将 `TS_AUTHKEY_FILE` 指向宿主机上仅包含密钥的文件。以下命令会将它挂载为容器内的 `/run/secrets/authkey`。

```bash
TS_AUTHKEY_FILE=/srv/derp-one/authkey docker compose -p derp-one -f compose.yaml -f compose.authkey.yaml up -d --build
```

使用 `docker run` 时，`TS_AUTHKEY_FILE` 指向容器内的路径。每个实例更换容器名、域名、发布端口和卷名。

```bash
docker build -t tailscale-derper:local .
docker run -d --name derp-one --restart unless-stopped \
  -p 443:443 -p 80:80 -p 3478:3478/udp \
  -e DERP_DOMAIN=derp.example.org -e TS_HOSTNAME=derp-one \
  -e TS_AUTHKEY_FILE=/run/secrets/authkey \
  --mount type=bind,src=/srv/derp-one/authkey,dst=/run/secrets/authkey,readonly \
  -v one-derper:/var/lib/derper -v one-ts:/var/lib/tailscale \
  -v one-certs:/certs tailscale-derper:local
```

两种密钥来源只能选一种。首次登录时，密钥无效或文件不可读会导致启动失败。容器优先复用已有会话，首次成功后可保留卷并移除密钥配置及挂载再重建。请勿提交密钥或状态文件。需要切换账号时使用新的 Tailscale 状态卷。

## 复用外部 tailscaled socket

外部模式复用宿主机或其他容器已登录的会话。容器只查询身份，不会启动、登录或停止外部守护进程。使用与 `derper` 同一源码版本的外部 `tailscaled`。清除 `TS_HOSTNAME`、`TS_LOGIN_SERVER` 和授权密钥设置。

```bash
TS_SOCKET_DIR=/var/run/tailscale docker compose -p derp-one -f compose.yaml -f compose.external.yaml up -d --build
```

已有证书时再加入 `-f compose.manual.yaml` 并设置 `CERT_DIR`。也可在 `docker run` 中指定 `-e DERP_VERIFY_MODE=external -e DERP_TAILSCALED_SOCKET=/run/external/tailscaled.sock -v /var/run/tailscale:/run/external:ro`。

旧版 `-v /var/run/tailscale/tailscaled.sock:/var/run/tailscale/tailscaled.sock:ro` 由镜像默认的 `auto` 模式识别。优先挂载目录，以便外部进程重建 socket 后仍能访问。只读挂载仍允许调用本地 API，仅向受信任的容器开放。外部会话不可用时不会自动切换到公开模式。

## 配置与状态

| 镜像变量 | 默认值 | 作用 |
|---|---|---|
| `DERP_DOMAIN` | 必填 | 证书域名 |
| `DERP_ENABLE_VERIFY_CLIENTS` | `true` | 验证 DERP 客户端，STUN 仍可公开探测。兼容旧名 `DERP_ENABLE_VERIFY_CLIENT`，冲突时拒绝启动 |
| `DERP_VERIFY_MODE` | `auto` | 检测外部挂载，否则使用内置会话。基础 Compose 固定为 `internal`，外部覆盖文件使用 `external` |
| `DERP_TAILSCALED_SOCKET` | `/var/run/tailscale/tailscaled.sock` | 显式指定外部 socket 在容器内的绝对路径 |
| `TS_HOSTNAME` | 域名首段 | 内置设备名称 |
| `TS_LOGIN_SERVER` | Tailscale 官方服务 | 可选控制服务器 URL |
| `TS_AUTHKEY_FILE` / `TS_AUTHKEY` | 空 | 内置登录二选一，留空走交互登录 |
| `DERP_ENABLE_ACME` | `true` | 自动申请及续期，`false` 使用手动证书 |
| `DERP_HTTPS_PORT` | `443` | 容器 HTTPS 端口，仅手动模式可更改 |
| `DERP_HTTP_PORT` | `80` | 容器 ACME HTTP 端口 |
| `DERP_STUN_PORT` | `3478` | 容器 UDP 端口 |

Compose 的 `PUBLISH_HTTP`、`PUBLISH_HTTPS`、`PUBLISH_STUN` 控制宿主机映射。镜像还接受 `-home=blank`、`-accept-connection-limit=...`、`-accept-connection-burst=...` 和 `-tcp-keepalive-time=...` 形式的参数。

备份 `/var/lib/derper`（中继私钥）、`/var/lib/tailscale`（独立会话）和 `/certs`（ACME 缓存或手动证书）。`docker compose down -v` 会删除项目的命名卷。内置守护进程或中继退出时，容器会退出，由 Docker 重启。健康检查覆盖本地 HTTPS 监听和启用验证时的身份查询，公网 TLS 和 STUN 可达性需单独验证。

## 升级和排查问题

更新镜像前，记录当前版本，备份数据卷。以下命令适用于上面的 Compose 快速部署。

```bash
docker compose -p derp-one exec derper derper -version
docker compose -p derp-one ps
docker compose -p derp-one logs --tail 50 derper
```

要切换版本，在 `.env` 里修改 `DERP_IMAGE_TAG`，然后用原项目名重新执行 `up -d --pull always`。要回退，请选用此前验证过的固定标签。若需精确复用某次构建，请记录镜像摘要，使用 `ghcr.io/lamgc/tailscale-derper@sha256:…` 运行。分享日志前请去掉登录链接和身份信息。

| 现象 | 检查方法 |
|---|---|
| 拉取时提示 `denied` 或 `403` | 确认账号能访问 GHCR 镜像包。私有包需要登录，公开代码仓库与镜像包的可见性分别设置 |
| 端口已被占用 | 检查宿主机和其他容器的监听端口，必要时更换绑定 IP，或使用手动证书和另一组端口 |
| 容器一直显示 `unhealthy` | 查看日志，完成登录和设备审批。外部模式下在 socket 所属的宿主机或容器中执行 `tailscale whoami` |
| HTTPS 探测成功但客户端无法中继 | 检查 DERP 配置中的域名和公网端口、验证节点可见的客户端以及外部 `tailscaled` 版本。探测成功只代表 HTTPS 可达 |

## 构建和测试

从源码运行 `docker build -t tailscale-derper:local .` 时，三个程序均使用 [Dockerfile](Dockerfile) 开头指定的 Tailscale 版本。可用 `--build-arg TAILSCALE_VERSION=vX.Y.Z` 指定兼容的版本。

本地 Linux Docker、Python 3 和 OpenSSL 环境下运行 `python3 tests/integration.py`。测试使用临时控制服务和自签证书，无需真实账号。

## GitHub Actions 自动发布

[发布工作流](.github/workflows/docker.yml) 使用 GitHub 自动提供的 `GITHUB_TOKEN` 发布到 `ghcr.io/lamgc/tailscale-derper`。PR 和 `dev` 分支只运行测试和构建。首次发布后，请在包设置中确认可见性。若需要匿名拉取，请先阅读 [GitHub 的可见性说明](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)。镜像包一旦公开便无法改回私有。

| 时间（UTC） | 上游来源 | 发布规则 |
|---|---|---|
| 每天 03:17 | Tailscale 最新正式 Release | 发现新版本时发布 `latest` 和对应的 `vX.Y.Z`，缺少版本标签时补齐 |
| 每周五 03:17，或发现新正式版时 | Tailscale 的 `main` 分支 | 单独比较上游提交与已发布的 `main` 镜像，提交有变化才发布 `main` 和 `main-YYYYMMDD` |

正式版发布只会触发额外的主线检查。主线镜像始终从上游 `main` 的实际提交构建。两个通道分别解析并固定源码版本，各自通过集成测试后才发布 AMD64 和 ARM64 镜像。已有版本和日期标签保持不变。同一天多次更新主线时，日期标签保留当天首次发布的快照。

推送到本仓库的 `main` 会用当前正式版刷新 `latest`，仅修改两份 README 的推送除外。手动运行主分支工作流默认检查两个发布通道。若只需重试主线镜像，可在 **Run workflow** 中选择 `channel: main`，不会刷新正式版镜像。任一通道的上游查询失败，不会丢弃另一通道的构建计划。定时策略不变，下一次工作日运行不一定会重试失败的主线检查。工作流从 GHCR 镜像索引中读取上游版本和提交记录。

工作流验证标签摘要和两种架构后，将实际发布的标签及源码链接写入两份 README 的 `ghcr-tags` 标记之间。仅内容有变化时提交到 `main`。定时检查也会补同步文档。该步骤需要仓库允许 GitHub Actions 写入 `main`。运行 `python3 -m unittest discover -s tests -v` 可离线检查发布策略和文档更新逻辑。
