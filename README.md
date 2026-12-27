# WSI 病理全切片虚拟染色系统

把病理图像的**上传 → 浏览 → 切块 → 模型推理 → 逐块/整体对比 → 人工批注**串成一个本地研究与演示流程。前端使用 Vue，后端使用 FastAPI、OpenSlide 和 PyTorch。

当前真实深度学习模型是 **USIGAN H&E → CK**，输入应为 H&E 图像。“通用模拟染色引擎”按颜色规则生成演示效果，不是已经训练好的通用染色模型，也不用于把任意图片先转换成可靠的 H&E。

## 先启动

安装并启动 Docker（带 Compose v2），在项目根目录执行：

```bash
docker compose up -d --build
```

打开 **http://localhost:8080**。首次构建会下载基础镜像和依赖；启动后在“模型管理”确认 USIGAN 可用。默认使用 CPU，适合先用 1 至 4 个 Patch 检查流程。

必须保留生成器权重文件：

```text
USIGAN-main/checkpoints/he2ck_40ep_single/latest_net_G.pth
```

已有数据继续保存在 `backend/uploaded_wsi/`。完整的启动、日志、停止、数据备份和故障排查见 [Docker 启动指南](docs/Docker启动指南.md)。不使用 Docker、需要修改代码时，按[使用指南第 2、3 节](docs/项目使用与讲解指南.md)启动本地开发环境。

## 第一次看文档，按这个顺序

| 顺序 | 阅读内容 | 解决什么问题 |
|---|---|---|
| 1 | [项目使用与讲解指南](docs/项目使用与讲解指南.md)第 1、4–7 节 | 项目做什么、页面怎么操作、怎样讲解十分钟 |
| 2 | 同一指南第 8–10 节 | 切块、模型和拼接怎样连接，有哪些能力边界 |
| 3 | [代码文件介绍](docs/代码文件介绍.md) | 每个文件负责什么，核心代码如何调用 |
| 按需 | [USIGAN 效果排查与真实 H&E 样本](docs/USIGAN效果排查与真实HE样本.md) | 为什么结果可能偏色，如何用真实肺/结肠图片测试 |

**所有文档的分类入口：[docs/README.md](docs/README.md)。** 文档已于 2026-10-15 清理，操作说明统一维护为 Markdown；导航中解释了每份文档和说明图片的用途。

## 项目目录

```text
stain-system/
├── compose.yaml              Docker 启动入口
├── backend/                  API、裁切、任务管理、USIGAN 推理
│   └── uploaded_wsi/         上传数据、Patch、任务和批注
├── frontend/                 Vue 页面、查看器和结果对比
├── USIGAN-main/              原研究代码、训练参数和模型权重
├── samples/                  训练接入对照图、真实 H&E 测试样本
├── tests/                    后端回归与可选真实模型测试
└── docs/                     使用、原理、代码、部署和检查记录
```

项目目前按本地单用户、单后端进程运行。它提供图像生成与人工记录，未提供自动诊断或经过验证的 CK 表达判定。工程检查的范围和结果见[问题修复与验证记录](docs/问题修复与验证记录.md)，源码来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
