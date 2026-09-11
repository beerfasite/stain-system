# WSI 病理全切片智能染色系统

一个面向病理科医生和算法工程师的 **WSI（Whole Slide Image，全切片图像）AI 虚拟染色平台**。支持切片浏览、智能裁切、多模型批量染色、拼回大图对比、医生诊断批注等完整流程。

---

## 技术栈

| 层 | 技术 |
|----|------|
| 后端 | FastAPI (uvicorn)，Python 3.12 |
| WSI 处理 | OpenSlide，Pillow |
| 图像处理 | Pillow (Image, ImageEnhance) |
| 前端 | Vue 3 + `<script setup>` + Element Plus + Vite |
| 前端路由 | Vue Router 4 |
| 文件存储 | 本地文件系统（`backend/uploaded_wsi/`），元数据用 Python 内存字典（可升级为 SQLite / JSON） |
| 代理 | Vite proxy `/api` → `http://localhost:8001` |

---

## 快速开始

### 1. 启动后端

```bash
cd backend
python main.py
```

控制台输出 `Application startup complete` 后，后端运行在 **http://localhost:8001**。

### 2. 启动前端

另开一个终端：

```bash
cd frontend
npm run dev
```

看输出的 `Local:` 那一行（端口可能是 5173 / 5174 / 其他）。

### 3. 验证

打开浏览器访问前端地址，首页应显示工作台、上传区域和切片列表。

```bash
# 快速测试后端 API（PowerShell）
python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8001/api/slides').status)"
python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8001/api/stain-directions').status)"
```

---

## 项目结构

```
PythonProject10/
├── README.md                    ← 本文档
├── backend/
│   ├── main.py                  ← 整个后端（所有 API + mock 染色引擎）
│   └── uploaded_wsi/            ← 上传的 WSI 文件和生成的中间产物
│       ├── {file_id}.tif/.svs   ← 原始切片
│       ├── {file_id}_pyramid.tif
│       ├── stain_results/
│       └── rois/                ← 手动裁切的 ROI PNG
│
└── frontend/
    ├── vite.config.js           ← proxy 配置
    └── src/
        ├── main.js
        ├── App.vue
        ├── style.css
        ├── api/
        │   └── wsi.js           ← axios API 封装
        ├── router/
        │   └── index.js
        ├── views/
        │   └── Home.vue         ← 首页/工作台/上传/病例列表
        └── components/
            └── WSIViewer.vue    ← 核心组件：WSI 无级缩放浏览 + 顶栏工具栏 + 画布
```

---

## 核心实体关系

所有操作围绕这 5 个实体展开：

```
Case (病例)                    ← 顶层，一次就诊 / 一个患者
├── patient_name               ← 患者姓名
├── case_number                ← 病理号
├── gender / age               ← 性别 / 年龄
├── biopsy_site                ← 取材部位
├── clinical_diagnosis         ← 临床诊断
│
└── Slide (切片) × N           ← 一个病例可以有多张切片
    ├── file_id                ← 唯一 ID
    ├── original_filename      ← 原始文件名
    ├── dimensions             ← Level 0 物理尺寸 (width, height)
    ├── level_count            ← OpenSlide 金字塔层数
    │
    └── Patch (裁切块) × M     ← 一张切片被切成很多 patch
        ├── patch_id
        ├── x, y               ← 在原 WSI Level 0 中的坐标
        ├── w, h               ← 通常 1024×1024
        ├── mode               ← "grid" (自动网格) | "roi" (医生框选)
        ├── image_path
        │
        └── StainResult × K    ← 一个 patch 可以被多个模型染色
            ├── model_id
            ├── stain_direction    ← HE / Ki67 / PAS / Masson / IHC
            ├── stained_image_path
            ├── status             ← pending / running / done / failed
            │
            └── Evaluation         ← 医生诊断
                ├── is_best        ← 该 patch 的最佳模型
                ├── diagnosis      ← 自由文本批注
                ├── evaluator
                └── evaluated_at
```

---

## 完整操作流程（6 阶段）

### 阶段 1：上传病例

- 上传时弹出表单填写病例信息（姓名、病理号、取材部位...）
- 也允许不填（演示阶段），后期编辑
- 上传 → OpenSlide 打开 → 生成金字塔 → 存 Case + Slide 元数据

### 阶段 2：浏览 WSI

- Canvas 无级缩放（0.01x ~ 10x）+ 拖拽漫游
- 左侧导航：全局缩略图 + 视口指示框（点击快速定位）
- 实时染色预览（mock，viewport 级快速看效果）

### 阶段 3：裁切 Patch（两种模式）

#### 模式 A：自动网格裁切

```
参数:
  output_size = 1024          (固定，真实模型需要)
  overlap = 128 px            (相邻 patch 重叠，避免边缘丢信息)
  region = 整个 WSI 或医生框选的大区域

逻辑（Level 0 最高分辨率）:
for y in range(start_y, end_y, 1024 - overlap):
    for x in range(start_x, end_x, 1024 - overlap):
        patch = slide.read_region((x, y), 0, (1024, 1024))
        save_patch(patch, patch_id, x, y, 1024, 1024)
```

- **零像素损失**：Level 0 `read_region` 直接抠，不缩放
- overlap 处理：相邻 patch 共享 128px 边缘 → 拼回时无缝

#### 模式 B：医生手动 ROI 裁切

医生在 WSI 上框选任意区域 → 系统自动归一化到 1024×1024：

| 医生选的尺寸 | 系统处理 | 像素损失 |
|-------------|---------|---------|
| 刚好 1024×1024 | 直接用 | 零 |
| < 1024（如 800×600） | 居中 padding 黑边到 1024 | 真实区域零损失 |
| > 1024（如 2000×1500） | 自动切成 2×2 四个 1024×1024 | 零损失 |

裁切完成后 → Patch 列表页（缩略图网格 + 多选 + 批量送染入口）

### 阶段 4：批量多模型染色

```
界面:
  染色方向: [HE ▼]
  Patch 选择: [全选 837 个] [选特定区域]
  模型选择: ☑ mock_he  ☑ he_diffusion_v3  ☑ he_gan_v2  ☐ ki67_transformer (灰显)

提交后:
  后端 asyncio.create_task 并行执行
  每个 patch × 每个模型 × 每个方向 = 一个子任务

任务中心:
  进度条 + 已完成/运行中/等待/失败统计 + 失败重试
```

**真实模型接入点（预留）**：

```python
def stain_patch(patch_image, model_id, stain_direction, params):
    if model_id.startswith("mock"):
        return apply_mock_stain(patch_image, stain_direction, params)
    else:
        # TODO: 接真实模型（远程 RPC / 本地推理）
        return call_real_model(patch_image, model_id, stain_direction)
```

### 阶段 5：结果展示对比（两层视图）

#### 第一层：拼回大图（宏观）

```
┌──────────────────┬──────────────────┐
│   原始 WSI        │  mock_he 染色    │
└──────────────────┴──────────────────┘
┌──────────────────┬──────────────────┐
│ diffusion 染色    │  gan_v2 染色     │
└──────────────────┴──────────────────┘
```

拼接逻辑：

```python
assembled = Image.new('RGB', (slide_w, slide_h), (255, 255, 255))
for each stained_patch:
    assembled.paste(stained_patch, (original_x, original_y))
# overlap 区域：后贴覆盖先贴（简单）或 alpha 混合（高级）

# 拼好后生成金字塔缩略图 → 复用 WSIViewer 无级缩放浏览
```

#### 第二层：Patch 级下钻（微观）

```
Patch #P3,4 @ (3072, 4096)
┌────┬────┬────┬────┐
│原图│ A   │ B  │ C  │
└────┴────┴────┴────┘
每个模型下: 🔍 放大按钮
```

### 阶段 6：医生诊断批注

**简化版**（先做）：
- 每个模型结果下留一个文本框（自由文字批注）
- 一个「最佳模型」下拉选
- 保存 → 存入 SQLite 或 JSON

**量化评分版**（后续加）：

```python
Evaluation = {
    score: 1-5,
    nuclear_quality: 1-5,       # 核染色质量
    cytoplasmic_quality: 1-5,   # 胞质质量
    naturalness: 1-5,           # 整体自然度
    text_comment: "核着色清晰，胞质粉红自然",
    is_best: true,
    evaluator: "张医生",
    evaluated_at: "2026-09-08T15:00:00"
}
```

**归档追溯**：同一张切片不同时间/不同模型的染色历史可查询对比。

---

## 后端现有 API 清单

### 切片管理

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/slides` | 列出所有已上传切片 |
| POST | `/api/upload` | 上传 WSI 文件 |
| POST | `/api/reload` | 重新加载 |
| GET | `/api/slide-info` | 切片元信息（dimensions, level_count, filename） |
| GET | `/api/slide-block` | 指定 view 区域的原图 JPEG（WSIViewer 渲染用） |
| GET | `/api/overview` | 全局导航缩略图 |

### 染色方向 / 模型

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/stain-directions` | 5 种染色方向 |
| GET | `/api/models` | 模型列表 |
| GET | `/api/models/{model_id}` | 单个模型详情 |

### 实时染色（viewport 级，mock）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/stain/block` | 对指定 view 区域实时 mock 染色，返回 JPEG |

### ROI / Patch

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/roi/crop` | 手动 ROI 裁切 |
| GET | `/api/roi/image` | 获取裁切后的 ROI PNG |
| GET | `/api/patch/stain` | 对裁切好的 Patch 图片单独染色 |

### 染色任务（框架已在）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/stain/task` | 创建单个染色任务 |
| GET | `/api/stain/task/{task_id}` | 查询任务状态 |
| GET | `/api/stain/tasks` | 任务列表 |
| DELETE | `/api/stain/task/{task_id}` | 删除任务 |
| GET | `/api/stain/result` | 获取染色结果 |
| POST | `/api/stain/compare` | 对比多个模型结果 |
| GET | `/api/history` | 历史 |

---

## 需要实现的新增 API

### Patch 裁切

```
POST /api/slides/{file_id}/crop-grid
  body: {
    output_size: 1024,
    overlap: 128,
    region: null | {x, y, w, h}   # null = 整个 WSI
  }
  → [{patch_id, x, y, w, h, thumb_url}]

POST /api/slides/{file_id}/crop-roi
  body: {roi_x, roi_y, roi_w, roi_h, output_w=1024, output_h=1024}
  // 内部自动 padding/切分归一化到 1024×1024
  → [{patch_id, x, y, w, h, thumb_url}]

GET /api/patches?slide_id=xxx
  → [{patch_id, x, y, w, h, mode, thumb_url}]

GET /api/patches/{patch_id}/thumb
  → 缩略图 JPEG（缩小到 256×256）
```

### 批量染色任务

```
POST /api/stain/batch-task
  body: {
    patch_ids: [...],
    model_ids: [...],
    stain_direction: "HE",
    stain_params: {stain_intensity: 0.7, contrast: 1.2, saturation: 1.1}
  }
  → {task_id, total, status: "pending"}

GET /api/stain/tasks?slide_id=xxx
  → [{task_id, status, progress, total, model_ids, stain_direction, created_at}]

GET /api/stain/tasks/{task_id}
  → {task_id, status, done_count, total_count, failed_count, progress}

GET /api/stain/tasks/{task_id}/patch/{patch_id}
  → {results: [{model_id, stained_image_url, status}]}
```

### 拼回大图 + 结果展示

```
GET /api/stain/assembled-block?task_id=xxx&model_id=xxx&view_x=...&view_y=...&zoom=...&window_w=...&window_h=...
  → 拼回大图的指定区域 JPEG（让 WSIViewer 能浏览染色后的大图）
```

### 医生诊断

```
POST /api/stain/evaluation
  body: {task_id, patch_id, model_id, is_best, diagnosis, evaluator}

GET /api/stain/evaluations?task_id=xxx
  → [{patch_id, model_id, is_best, diagnosis, ...}]

GET /api/slides/{file_id}/history
  → [{task_id, stain_direction, model_ids, status, created_at, evaluations_count}]
```

### 病例

```
POST /api/cases
  body: {patient_name, case_number, gender, age, biopsy_site, clinical_diagnosis}
  → {case_id, ...}

POST /api/cases/{case_id}/slides
  body: {file_id}

GET /api/cases
  → [{case_id, patient_name, case_number, slide_count, upload_time}]

GET /api/cases/{case_id}
  → 病例详情 + 所有切片 + 染色历史
```

---

## 后端核心数据结构

### STAIN_DIRECTIONS（常量）

```python
STAIN_DIRECTIONS = [
    {"id": "HE",    "name": "HE 染色",    "description": "苏木精-伊红染色"},
    {"id": "Ki67",  "name": "Ki-67 染色", "description": "细胞增殖标志物"},
    {"id": "PAS",   "name": "PAS 染色",   "description": "糖原染色"},
    {"id": "Masson","name": "Masson 染色","description": "胶原纤维染色"},
    {"id": "IHC",   "name": "IHC 免疫组化","description": "免疫组织化学染色"},
]
```

### model_registry

每个模型必须包含 `supported_stains` 字段（数组，声明支持哪些染色方向）。前端下拉会根据它过滤。

```python
model_registry = {
    "mock_default": {
        "id": "mock_default",
        "name": "通用模拟染色引擎",
        "status": "可用",
        "is_mock": True,
        "supported_stains": ["HE", "Ki67", "PAS", "Masson", "IHC"],
        "params": {
            "stain_intensity": {"default": 0.7, "min": 0.1, "max": 1.0, "step": 0.05, "label": "染色强度"},
            "contrast":        {"default": 1.2, "min": 0.5, "max": 2.0, "step": 0.1,  "label": "对比度"},
            "saturation":      {"default": 1.1, "min": 0.5, "max": 2.0, "step": 0.1,  "label": "饱和度"},
        }
    }
}
```

### apply_mock_stain()（mock 染色引擎）

```python
def apply_mock_stain(img: Image, stain_direction: str, params: dict) -> Image:
    """对 PIL Image 进行 mock 色彩映射，返回染色后的 Image
    
    HE:     蓝紫色核(B增强) + 粉红色胞质(R调整)
    Ki67:   棕褐色(DAB，R/G增强+B降低)
    PAS:    紫红色(R/B增强+G降低)
    Masson: 蓝色胶原+红色肌纤维(R/B增强)
    IHC:    DAB 棕褐色
    """
    # main.py 内已有实现，按 stain_direction 分支处理
    # 不要修改它，直接复用
```

### get_cached_tile()（WSI 瓦片读取）

```python
def get_cached_tile(file_id, view_x, view_y, zoom, window_w, window_h):
    """从 WSI 读取指定区域的 PIL Image，带缓存。
    view_x/y 是 Level 0 坐标，zoom 是缩放比例。
    """
    # main.py 内已有实现
```

---

## 前端核心组件

### WSIViewer.vue 关键响应式变量

```javascript
const fileId = ref(route.params.fileId || 'demo')
const fileName = ref('')                          // 从 slide-info 获取
const viewX = ref(0); const viewY = ref(0)       // Level 0 物理坐标
const zoomLevel = ref(1.0)
const canvasWidth = ref(800); const canvasHeight = ref(600)
const slideDimensions = ref({width: 0, height: 0})
const displayMode = ref('original')               // 'original' | 'stained'
const stainDirection = ref('')                     // HE, Ki67, PAS, Masson, IHC
const stainModelId = ref('')
const stainDirections = ref([]); const stainModels = ref([])
const roiList = ref([])                           // [{roi_id, coords, thumb}]
const roiOutputSize = ref([512, 512])
const roiPopoverVisible = ref(false)
const patchDialogVisible = ref(false)
const currentPatch = ref(null)
const patchStainedDataUrl = ref('')
```

### updateViewport() 核心渲染逻辑

```javascript
// 每次视口变化（缩放 / 拖拽）触发
if displayMode === 'stained':
    // 请求 mock 实时染色
    GET /api/stain/block?file_id=...&view_x=...&zoom=...
        &model_id=...&stain_direction=...&stain_intensity=...
else:
    // 请求原图
    GET /api/slide-block?file_id=...&view_x=...&zoom=...

// 拿到 JPEG blob → new Image() → ctx.drawImage(img, 0, 0, windowW, windowH)
```

### 缓存机制

用 `Map` 做 LRU 缓存，key 格式：
```
modePrefix + file_id + viewX + viewY + zoom + windowWxwindowH
// 例: "stain_HE_mock_default_d156a524_0_0_0.05_800x600"
```

### 已知 ERR_ABORTED 是正常行为

浏览器 Console 里 Network 面板显示 `net::ERR_ABORTED` 是 **正常行为** — 旧请求被 `AbortController` 主动取消，代码里已用 `if (error.name !== 'AbortError')` 过滤了 JS console.error。不要修改这个行为。

---

## 需要实现的后端工具函数

### normalize_to_1024() — 送模型前归一化

```python
def normalize_to_1024(patch_image: Image.Image, target_size: int = 1024) -> Image.Image:
    """把任意尺寸的 patch 归一化到 target_size × target_size
    
    策略:
      1. 刚好是 target_size → 直接返回
      2. 短边 < target_size → 用黑边 padding 到 target_size（保持长宽比，居中）
      3. 长边 > target_size → center crop 到 target_size
    
    注意：保存 patch 原始文件时应该保存原始尺寸（不 padding），
          padding 只发生在送模型的瞬间。
    """
```

### assemble_stained_patches() — 拼回大图

```python
def assemble_stained_patches(patches_with_coords, slide_w, slide_h, overlap=128):
    """把一堆染色后的 patch 按坐标拼回完整大图
    
    patches_with_coords: [
        {"patch": Image, "x": 0, "y": 0, "w": 1024, "h": 1024},
        {"patch": Image, "x": 896, "y": 0, "w": 1024, "h": 1024},  # 有 overlap
        ...
    ]
    
    overlap 区域处理:
      简单版: 后贴的覆盖先贴的
      进阶版: alpha 混合 (靠近边缘的像素淡出)
    
    返回: 拼好的 PIL Image
    """
```

---

## 后端存储目录规划

```
backend/uploaded_wsi/
├── {file_id}/
│   ├── original.tiff                    ← 原始 WSI
│   ├── pyramid.tif                      ← OpenSlide 金字塔
│   ├── overview.jpg                     ← 全局缩略图
│   ├── metadata.json                    ← slide 元数据 + 所属 case_id
│   │
│   ├── patches/
│   │   ├── grid/                        ← 自动网格裁切的
│   │   │   ├── p_0_0.png
│   │   │   ├── p_0_1.png
│   │   │   └── ...
│   │   └── roi/                         ← 手动 ROI 裁切的
│   │       └── roi_{roi_id}.png
│   │
│   └── stained/
│       └── {task_id}/
│           ├── p_0_0_mock_he.jpg
│           ├── p_0_0_diffusion.jpg
│           └── ...
│
└── cases.json                           ← 病例元数据（或 SQLite）
```

---

## 前端页面规划

| 页面 | 路由 | 功能 |
|------|------|------|
| **Home**（已有 ✅） | `/` | 工作台 + 上传 + 病例列表（已改为从 `/api/cases` 拉真实数据） |
| **WSIViewer**（已有 ✅） | `/viewer/:fileId` | 浏览 + 实时染色预览 + 裁切入口 |
| **PatchList**（新增） | `/patches/:fileId` | Patch 缩略图网格页 + 多选 + 批量送染入口 |
| **TaskCenter**（完善） | `/tasks` | 批量染色任务列表 + 进度条 + 失败重试 |
| **Compare**（新增） | `/compare/:taskId` | 拼回大图多模型并排对比（复用 WSIViewer 布局，4 宫格） |
| **PatchDetail**（新增）| `/patch/:patchId` | Patch 级多模型对比 + 🔍 放大 + 医生诊断批注 |
| **History**（新增） | `/slides/:fileId/history` | 同一切片不同时间/模型的染色历史 |

---

## 已知坑和注意事项

| # | 问题 | 说明 |
|---|------|------|
| 1 | **Windows 路径** | 所有 Python 文件操作用 `os.path.join`，不要硬编码 `/` 或 `\` |
| 2 | **OpenSlide 支持格式** | 只支持真 WSI（.svs, .ndpi, .scn, .mrxs）。普通 TIFF/JPG 会自动 fallback 成 `convert_to_pyramid` 流程，已在 main.py 实现 |
| 3 | **缓存清理** | `slide_cache` 是内存 dict，后端重启会丢。启动时 `load_existing_files()` 会扫描 `uploaded_wsi/` 自动重新加载 |
| 4 | **ERR_ABORTED** | 是正常行为，旧请求被新请求 abort，不要"修复"它 |
| 5 | **mock 引擎不要改** | `apply_mock_stain()` 是整个 Demo 能跑起来的关键，将来接真实模型时只改调用处 |
| 6 | **模型格式** | 每个模型必须有 `supported_stains` 字段（数组），前端下拉会根据它过滤 |
| 7 | **端口** | 后端 8001，前端 Vite 端口可能变（看实际输出） |
| 8 | **启动** | 两个命令分别在两个终端运行，先启动后端再启动前端 |

---

## 实施优先级

| 阶段 | 做什么 | 依赖 | 状态 |
|------|--------|------|------|
| 0 | mock 实时染色 + 手动 ROI 裁切 + 保存 PNG + Home 接真实列表 | - | ✅ 已完成 |
| **1** | auto padding 归一化函数 + 自动网格裁切 API (`POST /api/slides/{file_id}/crop-grid`) | `normalize_to_1024` | 🔲 待实现 |
| **2** | Patch 列表页（缩略图网格 + 多选）+ 批量染色任务 API | `POST /api/stain/batch-task` + asyncio 并行 | 🔲 待实现 |
| **3** | 任务中心前端页（进度条 + 失败重试） | 阶段 2 | 🔲 待实现 |
| **4** | 拼回大图后端 + WSIViewer 级浏览染色结果 | `assemble_stained_patches` + `/api/stain/assembled-block` | 🔲 待实现 |
| **5** | Compare 多模型并排页 + PatchDetail 下钻页 | 阶段 4 | 🔲 待实现 |
| **6** | 医生诊断批注（保存/查询） | 先做简化文本框版 | 🔲 待实现 |
| **7** | Case 数据模型 + 上传时填病例信息 | 新增 cases.json 或 SQLite | 🔲 待实现 |
| **8** | 替换 mock → 真实模型远程调用 | 只改 `apply_mock_stain` 调用处 | 🔲 待实现 |

---

## 架构分层

```
┌────────────────────────────────────────────────────────────────┐
│                        前端页面                                │
├────────────────────────────────────────────────────────────────┤
│  Home │ WSIViewer │ PatchList │ TaskCenter │ Compare │ PatchDetail │
└────────────────────────────────────────────────────────────────┘
                              │ fetch / axios
                              ▼
┌────────────────────────────────────────────────────────────────┐
│                        后端 FastAPI                            │
├────────────────────────────────────────────────────────────────┤
│  病例管理 │ 切片/瓦片 │ Patch 裁切 │ 染色任务 │ 结果/诊断       │
└────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌────────────────────────────────────────────────────────────────┐
│                        核心引擎                                │
├────────────────────────────────────────────────────────────────┤
│  OpenSlide (read_region) │ Pillow (padding/拼接) │ asyncio     │
│  apply_mock_stain() — 当前 mock，未来替换为真实模型调用          │
└────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌────────────────────────────────────────────────────────────────┐
│                        存储层                                  │
├────────────────────────────────────────────────────────────────┤
│  uploaded_wsi/{file_id}/patches/  ← 原始裁切                 │
│  uploaded_wsi/{file_id}/stained/  ← 染色后                   │
│  uploaded_wsi/{file_id}/assembled/← 拼回大图                 │
│  内存缓存 slide_cache + patch_cache                           │
│  cases.json 或 SQLite — Case/Patch/Task/Evaluation 元数据       │
└────────────────────────────────────────────────────────────────┘
```
