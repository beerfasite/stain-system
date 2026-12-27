# USIGAN 接入对照组

2026-10-10。这里是已有训练可视化的复制件，不是独立测试集，也不是网上新下载的样例。

- `01_HE_input_512.png`：上传系统的输入，来自原 `epoch040_real_A.png`，512×512。
- `02_saved_training_output.png`：训练时保存的 `epoch040_fake_B.png`，仅供比较。
- `03_current_system_output.png`：当前 USIGANService 在 CPU 上处理同一输入的结果，仅供比较。

使用方法：只上传第一个文件；网格裁切尺寸设512、重叠0，选择 CK 方向和 USIGAN H&E → CK。不要把后两个生成结果再次上传当作 H&E。

当前推理与保存训练输出平均 RGB 绝对误差约2.46/255，视觉相近。这不是与真实 CK 的准确率或医学评价。

上述比较是直接调用 CPU 上的 USIGANService，保存无损 PNG。网页网格和批量结果会经过 JPEG 压缩，因此不应要求网页结果与这里的 PNG 逐像素相同。完整排查见 `docs/USIGAN效果排查与真实HE样本.md`。
