# Docker 启动指南

[返回文档导航](README.md) · [项目操作与讲解](项目使用与讲解指南.md)

这套部署把 Vue 页面构建后交给 Nginx 提供服务，再将 `/api` 请求转发给 FastAPI。后端在容器中读取切片、生成 Patch，并通过 **CPU** 运行本地 USIGAN。默认是本机研究和演示部署，端口只绑定 `127.0.0.1`。

## 1. 启动前准备

需要安装并启动 Docker，且命令行支持 Compose v2。macOS/Windows 可使用 Docker Desktop；Linux 使用 Docker Engine 和 Compose 插件。宿主机不必另外安装 Python、Node.js、OpenSlide 或 libvips。

在项目根目录确认 Docker 正常：

```bash
docker version
docker compose version
docker compose config
```

首次构建需要联网下载镜像和依赖，并为镜像、上传的切片和推理结果预留磁盘空间。必须保留下面的生成器权重文件；容器会只读挂载它，不会自动下载或重新训练：

```text
USIGAN-main/checkpoints/he2ck_40ep_single/latest_net_G.pth
```

请先停止仍在使用同一 `backend/uploaded_wsi/` 的本地后端，避免两个进程同时改写病例和任务 JSON。前端浏览器关闭并不会停止后端。

## 2. 一条命令启动

在包含 `compose.yaml` 的项目根目录执行：

```bash
docker compose up -d --build
```

构建完成后查看服务：

```bash
docker compose ps
docker compose logs --tail=100 backend
```

浏览器打开 **http://localhost:8080**。前端通过同一个地址的 `/api` 访问后端，不需要另外启动 Vite，也不需要在浏览器里连接 `backend:8001`。

可打开 **http://localhost:8080/api/slides** 检查接口是否返回切片列表，再在页面“模型管理”确认 **USIGAN H&E → CK** 状态可用。首次读取模型列表会加载权重，耗时可能比后续请求长。查看模型状态、设备和错误原因也可以访问 **http://localhost:8080/api/models**。

接口文档地址是 **http://localhost:8080/docs**，也可访问 `/redoc` 和 `/openapi.json`。默认不将后端 8001 端口发布到宿主机。

容器健康检查只检查服务存活，不加载真实模型。因此 `healthy` 或接口返回成功不代表模型已经可用，也不代表生成图像质量已验证。

## 3. 完成一次小图测试

1. 先上传[训练 H&E 对照图](../samples/usigan_control/01_HE_input_512.png)。
2. 进入 Patch 管理，选择网格尺寸 **512**、重叠 **0**，得到一块 Patch。
3. 目标方向选 **CK 免疫组化（H&E → CK）**，模型选 **USIGAN H&E → CK**。
4. 提交染色，在任务中心等待完成，再查看“Patch 总览”和“成对放大”。
5. 流程正常后，再按照[真实 H&E 样本说明](../samples/real_he_tcga/README.md)测试肺、结肠 PNG。

CPU 速度取决于机器配置，初次建议只提交 1 至 4 块。默认 Docker 配置不使用 Apple MPS 或 NVIDIA CUDA；单纯修改设备名称不会给容器增加 GPU 运行环境。

“通用模拟染色引擎”只用于颜色规则演示。USIGAN 不可用时，应先查看加载错误，不要用模拟引擎的结果代替真实模型测试，也不要先把其他染色图模拟成 HE 再用它判断模型质量。

## 4. 日常启动、日志和停止

| 需要做什么 | 在项目根目录执行 |
|---|---|
| 已经构建过，正常启动 | `docker compose up -d` |
| 代码或依赖更新后重新构建 | `docker compose up -d --build` |
| 查看运行状态 | `docker compose ps` |
| 持续查看全部服务日志 | `docker compose logs -f` |
| 只看后端最近日志 | `docker compose logs --tail=100 backend` |
| 停止并移除这套容器 | `docker compose down` |

在日志窗口按 `Ctrl+C` 只结束日志查看，不会停止后台容器。结束使用前先等待任务完成；停止后端会中断未完成的推理，重启后需在任务中心检查并重试。

替换同结构、同方向的生成器权重后，使用下面命令重新创建后端容器，确保重新挂载并加载文件：

```bash
docker compose up -d --force-recreate backend
```

历史任务仍保存替换前的输出。验证新权重需要创建新任务。

## 5. 数据放在哪里

| 宿主机文件/目录 | 容器如何使用 | 注意事项 |
|---|---|---|
| `backend/uploaded_wsi/` | 可写持久化数据目录 | 包含原图、Patch、任务、病例和批注；重建容器后继续使用 |
| `USIGAN-main/checkpoints/he2ck_40ep_single/latest_net_G.pth` | 只读模型文件 | 推理不会修改它；更换后重新创建后端容器 |
| `frontend/`、`backend/` 等源码 | 构建时复制进镜像 | 修改代码后需要重新构建 |

`docker compose down` 不会删除宿主机这个数据目录。但在界面里删除切片，仍会按业务规则删除相应磁盘文件，Docker 不会自动为这些操作做备份。

备份时先等待任务结束并停止服务，再整体复制 `backend/uploaded_wsi/`；同时保留所用权重和代码版本。不要只备份 `cases.json` 或单张结果图片。恢复时也应整体放回，并确保目录可写。

删除时先暂存待删文件并保存关联记录，提交成功后才清理暂存内容。若服务在中途退出，启动时会读取数据目录中的 `.deletions/` 日志，恢复未提交操作或继续清理已提交操作。备份数据时也要保留这个隐藏目录及 `.bak` 文件；不要自行清空。若日志提示恢复失败，先检查磁盘空间与写权限，再重启服务。它用于处理中断，不代替独立备份。

## 6. 可选配置

默认不需要 `.env`。需要改端口、数据目录或权重位置时，将项目根目录 `.env.example` 复制为 `.env` 后修改；已有 `.env` 时直接编辑，避免覆盖原配置。

| 变量 | 默认值 | 作用 |
|---|---|---|
| `WSI_WEB_PORT` | `8080` | 浏览器访问的宿主机端口 |
| `WSI_BIND_ADDRESS` | `127.0.0.1` | 默认只允许本机访问；当前系统没有登录和权限管理，不建议直接对外开放 |
| `WSI_DATA_DIR` | `./backend/uploaded_wsi` | 宿主机完整数据目录，不是某一张切片 |
| `USIGAN_CHECKPOINT_FILE` | `./USIGAN-main/checkpoints/he2ck_40ep_single/latest_net_G.pth` | 宿主机生成器权重文件；必须匹配当前 6 块网络和 H&E → CK 方向 |
| `WSI_CONTAINER_USER` | `0:0` | Linux 可设置为本机 `uid:gid`，减少容器创建文件的属主差异 |

Linux 如需使用自己的用户运行，先通过 `id -u`、`id -g` 查看 ID，提前创建数据目录并赋予该用户写权限。`WSI_CONTAINER_USER=1000:1000` 只是示例，应按实际 ID 填写。

Docker 内固定使用 `WSI_UPLOAD_DIR=/app/backend/uploaded_wsi`、`USIGAN_CHECKPOINT=/app/models/latest_net_G.pth` 和 `USIGAN_DEVICE=cpu`。改变宿主机目录请调整上表的挂载源变量，不要改容器内目标路径。修改 `.env` 后先执行 `docker compose config` 检查，再执行 `docker compose up -d` 应用。

## 7. 常见问题

| 现象 | 排查方法 |
|---|---|
| `docker: command not found` 或找不到 `compose` | 安装 Docker 和 Compose v2，重新打开终端检查版本 |
| 无法连接 Docker daemon | 启动 Docker Desktop 或 Docker 服务，再执行 `docker version` |
| 首次构建无法下载镜像或 Python/Node 依赖 | 检查网络、Docker 的代理设置和构建日志；这发生在镜像构建阶段 |
| 8080 端口被占用 | 停止占用该端口的程序，或在 `.env` 中修改 `WSI_WEB_PORT` 后重新启动；浏览器改用新端口 |
| 页面能打开但接口报 502 | 查看 `docker compose ps` 和后端日志，确认后端已启动且未退出 |
| 提示权重路径不存在 | 确认挂载源是实际 `.pth` 文件且目录名正确，不是空目录；从项目根目录启动 |
| USIGAN 不可用 | 读取 `/api/models` 中的错误；检查权重结构、文件是否完整、依赖和内存 |
| 切片列表为空 | 确认使用的是本项目的 `backend/uploaded_wsi/`，此前本地环境若设置过 `WSI_UPLOAD_DIR`，数据可能位于另一处 |
| 保存失败或 permission denied | 检查宿主机数据目录的写权限和 Docker 文件共享权限，并确认磁盘未满 |
| 生成图像偏色或细节模糊 | 按[模型效果排查](USIGAN效果排查与真实HE样本.md)核对输入类型、细胞尺度和训练域；Docker 不会自动改善模型效果 |

本版本使用文件和进程内状态管理数据，保持单后端进程即可。不要直接增加多个后端副本或多个 Uvicorn worker 共享同一数据目录。

## 8. 验证记录与配置说明

实际完成的构建、运行和测试范围，以[问题修复与验证记录](问题修复与验证记录.md)的日期条目为准。文件职责见[代码文件介绍](代码文件介绍.md)，当前服务编排以根目录 `compose.yaml` 为准。

后端使用多阶段构建：在安装依赖的阶段编译 OpenSlide 的 Python 扩展，运行镜像仅保留所需 Python 环境和动态库。CPU PyTorch 固定为本次验证的 2.14.1；无需安装研究仓库中的整套训练依赖。

配置语义参考：[Docker Compose 服务启动顺序](https://docs.docker.com/compose/how-tos/startup-order/)、[Nginx 反向代理模块](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)。
