# USIGAN 文件夹替换检查

[返回文档导航](README.md)

模型试验日期：2026-10-07 至 2026-10-08；文档整理：2026-10-15。试验对象为当时替换后的 `USIGAN-main/`。本次整理核对默认权重 SHA-256 仍与下表一致，未重新运行本报告中的模型试验；后续工程验收见《问题修复与验证记录》。

## 检查结论

当前 `he2ck_40ep_single/latest_net_G.pth` 可以严格加载，项目的推理适配网络与新目录的原版生成器在同一输入上输出完全一致。真实图片在 CPU 和本机自动选择的 Apple MPS 上均完成推理。

这说明当前接入的网络结构和推理链路与该生成器兼容。没有旧权重的校验值，无法据此判断新旧权重是否相同；也不能把软件测试通过当作染色效果已经完成独立数据评价。

## 核验过的默认权重

| 项目 | 实测内容 |
|---|---|
| 文件 | `USIGAN-main/checkpoints/he2ck_40ep_single/latest_net_G.pth` |
| 文件大小 | 31,576,002 字节 |
| SHA-256 | `77d7f55d97fd04297469072102c7cc9b7afe66107a176901bbf0ae2c2f64f40f` |
| 参数规模 | 7,837,699 个参数，state_dict 含 76 个张量记录 |
| 网络 | RGB → ResNet 6 残差块 → RGB；ngf=64，InstanceNorm，谱归一化，抗混叠上下采样 |
| 训练记录 | `he2ck_data`、AtoB、load_size=512、crop_size=512 |
| Web 注册方向 | H&E → CK，模型 ID `usigan_he2ck` |

方向依据是所附训练记录、实验名称及项目原有约定。权重张量本身不包含可自动验证的组织或染色标签。

## 做过的验证

1. 直接导入新目录的 `models/networks.py`，按训练参数创建原版生成器，以 `strict=True` 加载权重。
2. 用同一权重加载 `backend/usigan_network.py`，两者都使用 eval 模式，在 CPU 上处理同一个 512×512 输入。最大绝对误差和平均绝对误差都是 **0**，输出均为有限数值。
3. 使用所附 `epoch040_real_A.png` 作为真实图像样例，验证 CPU 与自动设备推理能输出有效 RGB 图像并保留请求尺寸。本机自动设备为 MPS；本次没有 CUDA 验证。
4. 在独立临时数据目录执行切块、真实批量推理、Patch 配对接口、结果读取、按坐标拼接、从磁盘恢复。两块尺寸不同的边缘 Patch 都成功，拼接图的相应区域与保存结果逐像素一致。

可复跑的测试位于 `tests/test_usigan_replacement.py`。在项目根目录执行：

```bash
USIGAN_RUN_REAL_MODEL=1 .venv/bin/python -m unittest discover -s tests -v
```

## 替换后如何使用

**重启后端，再创建新的 CK 任务。** 生成器加载后会在进程内复用；替换磁盘文件不会自动更换已经加载的模型。旧任务图片是原来的处理结果，不会自动重新染色。前端选择“CK 免疫组化（H&E → CK）”及“USIGAN H&E → CK”，输入仍应为 H&E 图像。

目录内另一组 `experiment_name` 使用 9 残差块且没有谱归一化，训练参数指向 ER 数据。它不兼容当前默认生成器，也没有自动成为 Web 的真实 ER 模型。

新目录已补齐 `models/`、`util/`、`options/` 和 `test.py`，但没有 `train.py` 与配套训练数据。Web 推理只需要 G 权重和项目根目录的推理依赖；原研究 `requirements.txt` 和 `test.py` 服务于另一套训练/评估流程，不能等同于 Web 启动入口。
