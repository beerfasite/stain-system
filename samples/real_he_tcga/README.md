# 真实 H&E 测试样本：肺、结肠

整理日期：2026-10-10。来源为美国国家癌症研究所 NCI 的 GDC/TCGA 公开诊断切片。原始 SVS 已下载并通过 GDC 提供的 MD5 校验。

| 来源项目 | 原始切片大小 | 扫描属性 | 可直接上传的 PNG |
|---|---|---|---|
| TCGA-LUAD，肺腺癌项目 | 30,695 × 21,707；约 50.5 MB | 40×；0.252 µm/像素 | [肺 H&E，1024×1024](patches_1024/TCGA-LUAD_HE_x14336_y9216_1024.png) |
| TCGA-COAD，结肠腺癌项目 | 27,818 × 25,991；约 58.8 MB | 40×；0.252 µm/像素 | [结肠 H&E，1024×1024](patches_1024/TCGA-COAD_HE_x12288_y16384_1024.png) |

PNG 从 SVS 的 level 0 直接取区域并保存为 RGB，没有缩放、增强或染色归一化。坐标和来源见 `patches_1024/patches.json`。项目名称表示来源病例所属队列；这里选的是可见组织区域，没有额外的病理医生肿瘤区域标注。

## 上传测试

1. 在“工作台 → 快速上传”中新建一个“公开样本测试”患者，上传上表的一张 PNG。
2. 进入查看器后，打开“Patch 管理 → 裁切 Patch → 自动网格裁切”。
3. 设置输出尺寸 **1024**、重叠区域 **0**、裁切区域“整个 WSI”。验证时可关闭“跳过空白背景”。开始裁切后，应得到 1 块。
4. 全选 → 批量染色。染色方向选择 **“CK 免疫组化（H&E → CK）”**，模型选择 **“USIGAN H&E → CK”**。
5. 开始染色，完成后在任务中心点击“查看对比”，查看“Patch 总览”。

“染色方向”表示输出目标，所以 H&E 输入要选 CK。若 USIGAN 离线，界面可能自动选择“通用模拟染色引擎”和“HE 染色”；这不是 USIGAN 推理。应先在模型管理中查看加载错误。

原始 SVS 也可上传，用于测试完整查看、切块和拼接流程。首次验证建议使用 PNG，避免整张扫描产生大量 Patch。

## 这里还有哪些文件

- `sources.json`：两个原始 SVS 的 GDC 文件 ID、下载链接、MD5、尺寸和扫描属性。
- `patches_1024/`：两张真实 H&E 输入和取样坐标。
- `usigan_outputs/`：当前模型在 CPU 上的**合成 CK 风格输出**，不能当作 H&E 输入或真实 CK 标签。
- `usigan_outputs/inference.json`：1024 输入的推理参数。
- `usigan_outputs/scale_comparison.json`：另取输入中央 512×512 区域的尺度试验记录；与整个 1024 视野覆盖范围不同。
- `usigan_outputs/original_network_comparison.json`：原版网络与系统适配网络的对照，两个输入的张量差和最终 PNG 像素差均为 0。

这些真实输入在当前权重下仍出现明显偏色。没有配对 CK 实验图，不能据此评价真实 CK 表达是否正确。具体排查见 [USIGAN 效果排查与真实 HE 样本](../../docs/USIGAN效果排查与真实HE样本.md)。

## 原始来源

- [肺切片：TCGA-55-A48X-01Z-00-DX1](https://portal.gdc.cancer.gov/files/5f739d40-1c4f-47f4-87d1-4368e8b6b0b9)
- [结肠切片：TCGA-A6-3810-01Z-00-DX1](https://portal.gdc.cancer.gov/files/70012428-8df8-4eb2-8d28-7d0b2a88d1d7)
- [NCI：TCGA 数据类型介绍](https://www.cancer.gov/ccg/research/genome-sequencing/tcga/using-tcga-data/types)

数据来源请注明 NCI / The Cancer Genome Atlas（TCGA）/ Genomic Data Commons（GDC）。原始 SVS 受项目现有 `.gitignore` 规则排除，不会随 Git 自动提交；`sources.json` 保留了重新下载入口。
