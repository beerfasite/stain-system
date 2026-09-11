# -*- coding: utf-8 -*-
import os
import sys
import io
import json
import uuid
import time
import threading
from functools import lru_cache
from collections import OrderedDict

# 设置标准输出编码为 UTF-8（兼容 PowerShell 环境）
if sys.platform == 'win32':
    import codecs
    try:
        if hasattr(sys.stdout, 'buffer'):
            sys.stdout = codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict')
        if hasattr(sys.stderr, 'buffer'):
            sys.stderr = codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict')
    except AttributeError:
        pass  # 某些终端（如 PowerShell）没有 .buffer 属性，跳过

# ========== 【关键修复】配置 OpenSlide DLL 路径 ==========
if os.name == 'nt':
    OPENSLIDE_PATH = r'C:\Users\tzy\Downloads\openslide-bin-4.0.0.11-windows-x64\openslide-bin-4.0.0.11-windows-x64\bin'
    if os.path.exists(OPENSLIDE_PATH):
        try:
            os.add_dll_directory(OPENSLIDE_PATH)
            print(f"✅ OpenSlide DLL 路径已配置：{OPENSLIDE_PATH}")
        except Exception as e:
            print(f"⚠️ 配置 OpenSlide DLL 路径失败：{e}")
    else:
        print(f"❌ 错误：找不到 OpenSlide DLL 路径 {OPENSLIDE_PATH}")
        print("   请检查路径是否正确，或重新下载 openslide-bin")

# ========== 导入依赖库 ==========
from fastapi import FastAPI, UploadFile, File, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
import openslide
from PIL import Image

# ========== 导入原有核心代码 ==========
USER_CODE_DIR = r"C:\Users\tzy\PycharmProjects\PythonProject10"
if USER_CODE_DIR not in sys.path:
    sys.path.insert(0, USER_CODE_DIR)
    print(f"✅ 已添加用户代码目录：{USER_CODE_DIR}")

try:
    from slide_viewer import WSICanvas
    print("✅ 成功导入 slide_viewer.py")
except ImportError as e:
    print(f"⚠️ 无法导入 slide_viewer.py: {e}")
    WSICanvas = None

try:
    from convert_tif import convert_to_pyramid
    print("✅ 成功导入 convert_tif.py")
except ImportError as e:
    print(f"⚠️ 无法导入 convert_tif.py: {e}")
    convert_to_pyramid = None

# ========== 初始化配置 ==========
app = FastAPI(title="WSI 智能分析系统 API")

# 跨域配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 临时文件存储
UPLOAD_DIR = "./uploaded_wsi"
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ========== 【优化1】LRU缓存 ==========
MAX_CACHE_SIZE = 10
slide_cache = OrderedDict()
pyramid_cache = {}

# ========== 自动加载已有文件 ==========
def load_existing_files():
    """后端启动时自动扫描 uploaded_wsi 目录并加载已有文件"""
    global slide_cache, pyramid_cache
    
    if not os.path.exists(UPLOAD_DIR):
        print("⚠️ 上传目录不存在，跳过自动加载")
        return
    
    files = os.listdir(UPLOAD_DIR)
    loaded_count = 0
    
    for filename in files:
        # 从文件名中提取 file_id（格式: {file_id}_{原始文件名} 或 {file_id}_pyramid.tif）
        parts = filename.split('_', 1)
        if len(parts) < 2:
            continue
        
        file_id = parts[0]
        filepath = os.path.join(UPLOAD_DIR, filename)
        
        # 跳过已转换的 pyramid 文件（它们的 file_id 对应的原始文件应该也在列表中）
        if filename.endswith('_pyramid.tif'):
            # 检查是否已有对应的原始文件
            original_exists = any(
                f.startswith(file_id + '_') and not f.endswith('_pyramid.tif')
                for f in files
            )
            if original_exists:
                continue
        
        if file_id in slide_cache:
            continue
        
        try:
            slide = openslide.OpenSlide(filepath)
            if openslide.__version__.startswith('4'):
                cache = openslide.OpenSlideCache(100 * 1024 * 1024)
                slide.set_cache(cache)
            
            slide_cache[file_id] = slide
            pyramid_cache[file_id] = filepath
            loaded_count += 1
            print(f"  ✅ 加载文件: {filename} (ID: {file_id}, 尺寸: {slide.dimensions})")
        except Exception as e:
            print(f"  ⚠️ 跳过文件: {filename} - {e}")
    
    if loaded_count > 0:
        print(f"📦 已自动加载 {loaded_count} 个已有切片文件")
    else:
        print("📦 无已有切片文件需要加载")

# FastAPI 启动事件
@app.on_event("startup")
async def startup_event():
    print("\n" + "=" * 60)
    print("🚀 后端服务启动中，正在扫描已有切片文件...")
    load_existing_files()
    load_patch_meta()
    load_batch_tasks()  # model_registry 已在模块级初始化
    print("=" * 60 + "\n")

# ========== 【优化2】瓦片缓存 ==========
@lru_cache(maxsize=1000)
def get_cached_tile(file_id, view_x, view_y, zoom, window_w, window_h):
    if file_id not in slide_cache:
        return None
    
    slide = slide_cache[file_id]
    
    try:
        level0_w = int(window_w / zoom)
        level0_h = int(window_h / zoom)
        current_downsample = 1.0 / zoom
        
        best_level = slide.get_best_level_for_downsample(current_downsample)
        level_downsample = slide.level_downsamples[best_level]
        read_w = int(level0_w / level_downsample)
        read_h = int(level0_h / level_downsample)
        
        slide_w, slide_h = slide.dimensions
        view_x = max(0, min(view_x, slide_w - level0_w))
        view_y = max(0, min(view_y, slide_h - level0_h))
        
        patch = slide.read_region((int(view_x), int(view_y)), best_level, (read_w, read_h))
        patch = patch.convert("RGB")
        
        return patch
    except Exception as e:
        print(f"读取瓦片失败: {e}")
        return None

# ========== 【优化3】图片流转码 ==========
def pil2bytes(pil_img, format="JPEG", quality=90):
    byte_io = io.BytesIO()
    if format == "JPEG":
        pil_img.save(byte_io, format=format, quality=quality, subsampling=0)
    else:
        pil_img.save(byte_io, format=format)
    byte_io.seek(0)
    return byte_io

# ========== API接口 ==========
@app.get("/api/slides")
async def list_slides():
    """列出所有已加载的切片文件"""
    slides = []
    for file_id, slide in slide_cache.items():
        filepath = pyramid_cache.get(file_id, "")
        filename = os.path.basename(filepath) if filepath else file_id
        slides.append({
            "file_id": file_id,
            "filename": filename,
            "dimensions": list(slide.dimensions),
            "level_count": slide.level_count
        })
    return {"slides": slides, "total": len(slides)}

@app.post("/api/reload")
async def reload_slides():
    """手动重新扫描并加载所有切片文件"""
    # 清空现有缓存
    slide_cache.clear()
    pyramid_cache.clear()
    # 重新加载
    load_existing_files()
    return {"status": "success", "loaded": len(slide_cache)}

@app.post("/api/upload")
async def upload_wsi(file: UploadFile = File(...)):
    if not file.filename.endswith((".tif", ".tiff", ".svs", ".ndpi", ".scn", ".mrxs", ".jpg", ".jpeg", ".png")):
        raise HTTPException(status_code=400, detail="仅支持 .tif/.tiff/.svs/.ndpi/.scn/.mrxs/.jpg/.jpeg/.png 格式")
    
    file_id = str(uuid.uuid4())[:8]
    original_path = os.path.join(UPLOAD_DIR, f"{file_id}_{file.filename}")
    
    with open(original_path, "wb") as f:
        f.write(await file.read())
    
    try:
        slide = openslide.OpenSlide(original_path)
        if openslide.__version__.startswith('4'):
            cache = openslide.OpenSlideCache(100 * 1024 * 1024)
            slide.set_cache(cache)
        
        if len(slide_cache) >= MAX_CACHE_SIZE:
            oldest_id = next(iter(slide_cache))
            slide_cache.pop(oldest_id)
            pyramid_cache.pop(oldest_id, None)
        
        slide_cache[file_id] = slide
        pyramid_cache[file_id] = original_path
        
        return {
            "file_id": file_id,
            "filename": file.filename,
            "dimensions": slide.dimensions,
            "level_count": slide.level_count
        }
        
    except openslide.OpenSlideError as e:
        if convert_to_pyramid is None:
            os.remove(original_path)
            raise HTTPException(status_code=500, detail="pyvips未正确安装，无法转换普通TIFF文件")
        
        pyramid_path = os.path.join(UPLOAD_DIR, f"{file_id}_pyramid.tif")
        
        try:
            convert_to_pyramid(original_path, pyramid_path)
            slide = openslide.OpenSlide(pyramid_path)
            if openslide.__version__.startswith('4'):
                cache = openslide.OpenSlideCache(100 * 1024 * 1024)
                slide.set_cache(cache)
            
            if len(slide_cache) >= MAX_CACHE_SIZE:
                oldest_id = next(iter(slide_cache))
                slide_cache.pop(oldest_id)
                pyramid_cache.pop(oldest_id, None)
            
            slide_cache[file_id] = slide
            pyramid_cache[file_id] = pyramid_path
            os.remove(original_path)
            
            return {
                "file_id": file_id,
                "filename": file.filename,
                "dimensions": slide.dimensions,
                "level_count": slide.level_count
            }
        except Exception as e:
            if os.path.exists(original_path): os.remove(original_path)
            if os.path.exists(pyramid_path): os.remove(pyramid_path)
            raise HTTPException(status_code=500, detail=f"转换失败：{str(e)}")
            
    except Exception as e:
        if os.path.exists(original_path): os.remove(original_path)
        raise HTTPException(status_code=500, detail=f"处理失败：{str(e)}")

@app.get("/api/overview")
async def get_overview(file_id: str = Query(...)):
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    slide = slide_cache[file_id]
    thumb_size = (600, 600)
    overview_img = slide.get_thumbnail(thumb_size)
    return StreamingResponse(pil2bytes(overview_img, "JPEG", 85), media_type="image/jpeg")

@app.get("/api/slide-block")
async def get_slide_block(
    file_id: str = Query(...),
    view_x: float = Query(...),
    view_y: float = Query(...),
    zoom: float = Query(...),
    window_w: int = Query(...),
    window_h: int = Query(...)
):
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    
    view_x_rounded = round(view_x, 1)
    view_y_rounded = round(view_y, 1)
    zoom_rounded = round(zoom, 4)
    
    patch = get_cached_tile(
        file_id, view_x_rounded, view_y_rounded, zoom_rounded, window_w, window_h
    )
    
    if patch is None:
        raise HTTPException(status_code=500, detail="获取切片失败")
    
    patch = patch.resize((window_w, window_h), Image.LANCZOS)
    return StreamingResponse(pil2bytes(patch, "JPEG", 90), media_type="image/jpeg")

@app.get("/api/slide-info")
async def get_slide_info(file_id: str = Query(...)):
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    slide = slide_cache[file_id]
    return {
        "dimensions": slide.dimensions,
        "level_count": slide.level_count,
        "level_downsamples": slide.level_downsamples
    }

# ============================================================
# 【新增】AI 虚拟染色系统 - 模拟染色 + 任务队列 + ROI 裁切
# ============================================================
import numpy as np
from fastapi import Body
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import asyncio

# ---------- 全局状态 ----------
task_queue = {}       # task_id -> task info
task_results = {}     # task_id -> result image bytes
model_registry = {}   # model_id -> model config

# ---------- 染色方向定义 ----------
STAIN_DIRECTIONS = [
    {"id": "HE", "name": "HE 染色", "description": "苏木精-伊红染色，细胞核蓝紫色，胞质粉红色"},
    {"id": "Ki67", "name": "Ki-67 染色", "description": "细胞增殖标记，核棕褐色染色"},
    {"id": "PAS", "name": "PAS 染色", "description": "过碘酸-希夫染色，糖原紫红色"},
    {"id": "Masson", "name": "Masson 染色", "description": "三色染色，胶原蓝色，肌纤维红色"},
    {"id": "IHC", "name": "IHC 免疫组化", "description": "免疫组织化学染色，DAB 棕褐色核"},
]

# ---------- Mock 模型库 ----------
def init_model_registry():
    """初始化内置 Mock 模型"""
    model_registry.clear()
    models = [
        {
            "id": "mock_default",
            "name": "通用模拟染色引擎",
            "category": "模拟引擎",
            "status": "可用",
            "is_mock": True,
            "version": "1.0.0",
            "description": "内置色彩映射模拟，支持多种染色方向切换",
            "supported_stains": ["HE", "Ki67", "PAS", "Masson", "IHC"],
            "params": {
                "stain_intensity": {"default": 0.7, "min": 0.1, "max": 1.0, "step": 0.05, "label": "染色强度"},
                "contrast": {"default": 1.2, "min": 0.5, "max": 2.0, "step": 0.1, "label": "对比度"},
                "saturation": {"default": 1.1, "min": 0.5, "max": 2.0, "step": 0.1, "label": "色彩饱和度"},
            }
        },
        {
            "id": "real_model_placeholder",
            "name": "真实 AI 染色模型（占位）",
            "category": "真实模型",
            "status": "离线",
            "is_mock": False,
            "version": "2.0.0",
            "description": "待接入的真实深度学习模型服务",
            "supported_stains": ["HE", "Ki67", "PAS"],
            "params": {
                "stain_intensity": {"default": 0.7, "min": 0.1, "max": 1.0, "step": 0.05, "label": "染色强度"}
            }
        }
    ]
    for m in models:
        model_registry[m["id"]] = m

init_model_registry()

# ========== 核心工具函数 ==========

def normalize_to_1024(patch_image: Image.Image, target_size: int = 1024) -> Image.Image:
    """把任意尺寸的 patch 归一化到 target_size × target_size

    策略:
      1. 刚好是 target_size → 直接返回
      2. 短边 < target_size → 用黑边 padding 到 target_size（保持长宽比，居中）
      3. 长边 > target_size → center crop 到 target_size

    注意：保存 patch 原始文件时应该保存原始尺寸（不 padding），
          padding 只发生在送模型的瞬间。
    """
    w, h = patch_image.size

    # 情况1: 刚好是目标尺寸
    if w == target_size and h == target_size:
        return patch_image

    # 情况2: 小于目标尺寸，padding
    if w <= target_size and h <= target_size:
        # 创建黑色背景
        padded = Image.new('RGB', (target_size, target_size), (0, 0, 0))
        # 居中粘贴
        offset_x = (target_size - w) // 2
        offset_y = (target_size - h) // 2
        padded.paste(patch_image, (offset_x, offset_y))
        return padded

    # 情况3: 大于目标尺寸，center crop
    if w > target_size or h > target_size:
        # 中心裁切
        left = (w - target_size) // 2
        top = (h - target_size) // 2
        right = left + target_size
        bottom = top + target_size
        return patch_image.crop((left, top, right, bottom))

    return patch_image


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
    # 创建白色背景大图
    assembled = Image.new('RGB', (slide_w, slide_h), (255, 255, 255))

    # 按坐标拼贴（简单版：后贴覆盖先贴）
    for item in patches_with_coords:
        patch = item["patch"]
        x = item["x"]
        y = item["y"]

        # 确保不超出边界
        if x < 0 or y < 0 or x >= slide_w or y >= slide_h:
            continue

        # 有效区域优先用裁切时记录的 w/h（边缘 patch 图像已 padding 到标准尺寸，
        # 但真实内容只有 w×h，贴回时只贴有效区域，避免黑边溢出）
        valid_w = min(item.get("w", patch.width), patch.width)
        valid_h = min(item.get("h", patch.height), patch.height)

        # 如果 patch 超出边界，裁切
        paste_w = min(valid_w, slide_w - x)
        paste_h = min(valid_h, slide_h - y)

        if paste_w < patch.width or paste_h < patch.height:
            patch = patch.crop((0, 0, paste_w, paste_h))

        assembled.paste(patch, (x, y))

    return assembled


# ---------- 统一模拟染色引擎（根据方向选择色彩映射） ----------
def apply_mock_stain(img: Image.Image, stain_direction: str, params: dict) -> Image.Image:
    """根据染色方向选择不同的色彩映射"""
    arr = np.array(img.convert("RGB"), dtype=np.float32) / 255.0
    
    intensity = params.get("stain_intensity", 0.7)
    contrast = params.get("contrast", 1.2)
    saturation = params.get("saturation", 1.1)
    
    # 对比度调整
    arr = (arr - 0.5) * contrast + 0.5
    arr = np.clip(arr, 0, 1)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    
    if stain_direction == "HE":
        # HE: 蓝紫色核(Hematoxylin) + 粉红色胞质(Eosin)
        arr[..., 0] = r * (1.0 - intensity * 0.2) * (1.0 + intensity * 0.3) * saturation
        arr[..., 1] = g * (1.0 - intensity * 0.15) * saturation * 0.9
        arr[..., 2] = b * (1.0 + intensity * 0.5) * saturation * 1.1
    
    elif stain_direction == "Ki67":
        # Ki67: 棕褐色核染色 (DAB 风格)
        arr[..., 0] = r * (1.0 + intensity * 0.6) * saturation
        arr[..., 1] = g * (1.0 + intensity * 0.2) * saturation
        arr[..., 2] = b * (1.0 - intensity * 0.5) * saturation * 0.7
    
    elif stain_direction == "PAS":
        # PAS: 紫红色糖原
        arr[..., 0] = r * (1.0 + intensity * 0.4) * saturation
        arr[..., 1] = g * (1.0 - intensity * 0.3) * saturation * 0.8
        arr[..., 2] = b * (1.0 + intensity * 0.3) * saturation * 0.95
    
    elif stain_direction == "Masson":
        # Masson: 蓝色胶原 + 红色肌纤维
        arr[..., 0] = r * (1.0 + intensity * 0.5) * saturation
        arr[..., 1] = g * (1.0 - intensity * 0.1) * saturation * 0.85
        arr[..., 2] = b * (1.0 + intensity * 0.4) * saturation * 1.1
    
    elif stain_direction == "IHC":
        # IHC: DAB 棕褐色染色
        arr[..., 0] = r * (1.0 + intensity * 0.5) * saturation
        arr[..., 1] = g * (1.0 + intensity * 0.1) * saturation * 0.9
        arr[..., 2] = b * (1.0 - intensity * 0.4) * saturation * 0.75
    
    else:
        # 默认 HE
        arr[..., 0] = r * (1.0 + intensity * 0.3) * saturation
        arr[..., 1] = g * saturation * 0.9
        arr[..., 2] = b * (1.0 + intensity * 0.3) * saturation
    
    arr = np.clip(arr, 0, 1)
    arr = (arr * 255).astype(np.uint8)
    return Image.fromarray(arr)

# ---------- 模型管理 API ----------
@app.get("/api/stain-directions")
async def get_stain_directions():
    """获取所有支持的染色方向"""
    return {"directions": STAIN_DIRECTIONS, "total": len(STAIN_DIRECTIONS)}


@app.get("/api/models")
async def list_models():
    """获取所有可用模型列表"""
    return {
        "models": list(model_registry.values()),
        "total": len(model_registry)
    }


@app.get("/api/models/{model_id}")
async def get_model(model_id: str):
    """获取单个模型详情"""
    if model_id not in model_registry:
        raise HTTPException(status_code=404, detail="模型不存在")
    return model_registry[model_id]


# ---------- 【核心新增】实时 WSI 染色块 API ----------
@app.get("/api/stain/block")
async def get_stained_block(
    file_id: str = Query(...),
    model_id: str = Query(...),
    stain_direction: str = Query(...),
    view_x: float = Query(...),
    view_y: float = Query(...),
    zoom: float = Query(...),
    window_w: int = Query(...),
    window_h: int = Query(...),
    stain_intensity: float = Query(0.7),
    contrast: float = Query(1.2),
    saturation: float = Query(1.1),
):
    """实时对 WSI 指定区域进行 AI 模拟染色，返回染色后的 JPEG
    
    工作流程：
    1. 先按标准 OpenSlide 逻辑读出指定区域的图像块
    2. 调用 apply_mock_stain 进行色彩映射
    3. 返回染色后的 JPEG 给前端渲染
    """
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    if model_id not in model_registry:
        raise HTTPException(status_code=404, detail="模型不存在")
    
    model = model_registry[model_id]
    stain_params = {
        "stain_intensity": stain_intensity,
        "contrast": contrast,
        "saturation": saturation
    }
    
    # 1. 先读取原始图像块（复用现有瓦片缓存）
    patch = get_cached_tile(
        file_id, round(view_x, 1), round(view_y, 1), round(zoom, 4), window_w, window_h
    )
    if patch is None:
        raise HTTPException(status_code=500, detail="读取切片块失败")
    
    # 2. 缩放到显示尺寸
    patch = patch.resize((window_w, window_h), Image.LANCZOS)
    
    # 3. 应用模拟染色
    if model.get("is_mock", True):
        stained = apply_mock_stain(patch, stain_direction, stain_params)
    else:
        # 真实模型占位：暂时返回原图
        stained = patch
    
    # 4. 返回 JPEG
    return StreamingResponse(pil2bytes(stained, "JPEG", 90), media_type="image/jpeg")


# ---------- ROI 裁切 API ----------
@app.post("/api/roi/crop")
async def crop_roi(
    file_id: str = Body(...),
    roi_x: int = Body(...),
    roi_y: int = Body(...),
    roi_w: int = Body(...),
    roi_h: int = Body(...),
    output_w: int = Body(512),
    output_h: int = Body(512)
):
    """从 WSI 中裁切 ROI 区域"""
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    
    slide = slide_cache[file_id]
    slide_w, slide_h = slide.dimensions
    
    # 边界检查
    roi_x = max(0, min(roi_x, slide_w - 1))
    roi_y = max(0, min(roi_y, slide_h - 1))
    roi_w = max(1, min(roi_w, slide_w - roi_x))
    roi_h = max(1, min(roi_h, slide_h - roi_y))
    
    # 根据目标输出尺寸选择合适的金字塔层级（避免大视野时读取数十亿像素导致挂起）
    desired_downsample = max(roi_w / max(1, output_w), roi_h / max(1, output_h))
    best_level = slide.get_best_level_for_downsample(desired_downsample)
    level_downsample = slide.level_downsamples[best_level]
    read_w = max(1, round(roi_w / level_downsample))
    read_h = max(1, round(roi_h / level_downsample))

    patch = slide.read_region((roi_x, roi_y), best_level, (read_w, read_h))
    patch = patch.convert("RGB")
    patch = patch.resize((output_w, output_h), Image.LANCZOS)
    
    roi_id = str(uuid.uuid4())[:8]
    roi_dir = os.path.join(UPLOAD_DIR, "rois")
    os.makedirs(roi_dir, exist_ok=True)
    roi_path = os.path.join(roi_dir, f"{roi_id}.png")
    patch.save(roi_path, "PNG")

    # 注册到 patch_store，使其出现在 Patch 管理页面（可批量染色）
    patch_id = f"{file_id}_roi_{roi_id}"
    thumb_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "thumbs")
    os.makedirs(thumb_dir, exist_ok=True)
    thumb_path = os.path.join(thumb_dir, f"{patch_id}_thumb.jpg")
    thumb = patch.copy()
    thumb.thumbnail((256, 256), Image.LANCZOS)
    thumb.save(thumb_path, "JPEG", quality=85)

    with patch_store_lock:
        patch_store[patch_id] = {
            "patch_id": patch_id,
            "file_id": file_id,
            "x": roi_x,
            "y": roi_y,
            "w": roi_w,
            "h": roi_h,
            "mode": "roi",
            "image_path": roi_path,
            "thumb_path": thumb_path,
            "thumb_url": f"/api/patches/{patch_id}/thumb"
        }
    save_patch_meta(file_id)

    return {
        "roi_id": roi_id,
        "patch_id": patch_id,
        "file_id": file_id,
        "roi_coords": {"x": roi_x, "y": roi_y, "w": roi_w, "h": roi_h},
        "output_path": roi_path,
        "output_size": [output_w, output_h],
        "url": f"/api/roi/image?file_id={file_id}&roi_id={roi_id}"
    }


@app.get("/api/roi/image")
async def get_roi_image(file_id: str = Query(...), roi_id: str = Query(...)):
    """获取裁切后的 ROI 图片"""
    roi_path = os.path.join(UPLOAD_DIR, "rois", f"{roi_id}.png")
    if not os.path.exists(roi_path):
        raise HTTPException(status_code=404, detail="ROI 不存在")
    from fastapi.responses import FileResponse
    return FileResponse(roi_path, media_type="image/png")


@app.get("/api/patch/stain")
async def stain_patch(
    file_id: str = Query(...),
    roi_id: str = Query(...),
    model_id: str = Query(...),
    stain_direction: str = Query(...),
    stain_intensity: float = Query(0.7),
    contrast: float = Query(1.2),
    saturation: float = Query(1.1),
):
    """对 Patch (ROI) 图片进行染色并返回 JPEG
    
    工作流程：
    1. 直接读取裁切好的 ROI PNG 文件
    2. 调用 apply_mock_stain 进行色彩映射
    3. 返回染色后的 JPEG
    """
    roi_path = os.path.join(UPLOAD_DIR, "rois", f"{roi_id}.png")
    if not os.path.exists(roi_path):
        raise HTTPException(status_code=404, detail="ROI 不存在")
    if stain_direction not in [d["id"] for d in STAIN_DIRECTIONS]:
        raise HTTPException(status_code=400, detail=f"不支持的染色方向: {stain_direction}")
    
    # 读取 Patch 图片
    patch = Image.open(roi_path).convert("RGB")
    
    # 染色参数
    stain_params = {
        "stain_intensity": stain_intensity,
        "contrast": contrast,
        "saturation": saturation,
    }
    
    # 应用模拟染色
    stained = apply_mock_stain(patch, stain_direction, stain_params)
    
    # 转 JPEG 返回
    buf = io.BytesIO()
    stained.save(buf, format="JPEG", quality=92)
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/jpeg")



# ---------- AI 染色任务 API ----------
class StainTaskRequest(BaseModel):
    file_id: str
    model_id: str
    roi_coords: Optional[Dict[str, int]] = None   # {x, y, w, h} 可选，不传则处理全图
    params: Optional[Dict[str, Any]] = None
    output_size: Optional[List[int]] = [512, 512]


@app.post("/api/stain/task")
async def create_stain_task(req: StainTaskRequest):
    """创建 AI 染色任务（异步）"""
    model_id = req.model_id
    if model_id not in model_registry:
        raise HTTPException(status_code=404, detail="模型不存在")
    
    model = model_registry[model_id]
    task_id = str(uuid.uuid4())[:8]
    
    task_queue[task_id] = {
        "task_id": task_id,
        "file_id": req.file_id,
        "model_id": model_id,
        "model_name": model["name"],
        "is_mock": model.get("is_mock", True),
        "roi_coords": req.roi_coords,
        "params": req.params or {},
        "output_size": req.output_size or [512, 512],
        "status": "pending",
        "progress": 0,
        "created_at": time.time(),
        "started_at": None,
        "completed_at": None,
        "duration_ms": None
    }
    
    # 异步执行任务
    asyncio.create_task(_execute_stain_task(task_id))
    
    return {
        "task_id": task_id,
        "status": "pending",
        "message": "任务已创建，处理中..."
    }


async def _execute_stain_task(task_id: str):
    """后台异步执行染色任务"""
    task = task_queue.get(task_id)
    if not task:
        return
    
    task["status"] = "running"
    task["started_at"] = time.time()
    
    try:
        file_id = task["file_id"]
        if file_id not in slide_cache:
            raise Exception("切片不存在")
        
        slide = slide_cache[file_id]
        slide_w, slide_h = slide.dimensions
        
        # 确定读取区域
        roi = task["roi_coords"]
        output_w, output_h = task["output_size"]
        
        if roi:
            read_x = max(0, roi.get("x", 0))
            read_y = max(0, roi.get("y", 0))
            read_w = max(1, min(roi.get("w", 512), slide_w - read_x))
            read_h = max(1, min(roi.get("h", 512), slide_h - read_y))
        else:
            # 全图缩略处理
            read_x, read_y = 0, 0
            max_dim = 4096
            scale = min(max_dim / slide_w, max_dim / slide_h, 1.0)
            read_w = int(slide_w * scale)
            read_h = int(slide_h * scale)
        
        task["progress"] = 30
        
        # 读取图像块
        patch = slide.read_region((read_x, read_y), 0, (read_w, read_h))
        patch = patch.convert("RGB")
        patch = patch.resize((output_w, output_h), Image.LANCZOS)
        
        task["progress"] = 60
        
        # 执行模拟染色
        model_id = task["model_id"]
        params = task["params"] or {}
        
        if model_id in MOCK_STAIN_FUNCTIONS:
            stained = MOCK_STAIN_FUNCTIONS[model_id](patch, params)
        else:
            # 未知模型，返回原图（占位）
            stained = patch
        
        task["progress"] = 90
        
        # 保存结果
        result_dir = os.path.join(UPLOAD_DIR, "stain_results")
        os.makedirs(result_dir, exist_ok=True)
        
        result_path = os.path.join(result_dir, f"{task_id}.png")
        stained.save(result_path, "PNG")
        
        task_results[task_id] = result_path
        task["status"] = "completed"
        task["progress"] = 100
        task["completed_at"] = time.time()
        task["duration_ms"] = int((task["completed_at"] - task["started_at"]) * 1000)
        task["result_url"] = f"/api/stain/result?task_id={task_id}"
        
    except Exception as e:
        task["status"] = "failed"
        task["error"] = str(e)
        task["completed_at"] = time.time()


@app.get("/api/stain/task/{task_id}")
async def get_stain_task(task_id: str):
    """查询任务状态"""
    if task_id not in task_queue:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task_queue[task_id]


@app.get("/api/stain/tasks")
async def list_stain_tasks(status: Optional[str] = None):
    """列出所有任务"""
    tasks = list(task_queue.values())
    if status:
        tasks = [t for t in tasks if t["status"] == status]
    # 按创建时间倒序
    tasks.sort(key=lambda t: t["created_at"], reverse=True)
    return {"tasks": tasks, "total": len(tasks)}


@app.delete("/api/stain/task/{task_id}")
async def cancel_stain_task(task_id: str):
    """取消/删除任务"""
    if task_id not in task_queue:
        raise HTTPException(status_code=404, detail="任务不存在")
    task = task_queue[task_id]
    if task["status"] in ("pending", "running"):
        task["status"] = "cancelled"
    # 清理结果文件
    if task_id in task_results:
        result_path = task_results[task_id]
        if os.path.exists(result_path):
            os.remove(result_path)
        del task_results[task_id]
    return {"status": "success"}


@app.get("/api/stain/result")
async def get_stain_result(task_id: str = Query(...)):
    """获取染色结果图片"""
    if task_id not in task_results:
        raise HTTPException(status_code=404, detail="结果不存在")
    result_path = task_results[task_id]
    if not os.path.exists(result_path):
        raise HTTPException(status_code=404, detail="结果文件不存在")
    from fastapi.responses import FileResponse
    return FileResponse(result_path, media_type="image/png")


@app.post("/api/stain/compare")
async def compare_stain_results(task_ids: List[str] = Body(...)):
    """多模型对比 - 返回结果路径列表"""
    results = []
    for tid in task_ids:
        if tid in task_queue and task_queue[tid]["status"] == "completed":
            t = task_queue[tid]
            results.append({
                "task_id": tid,
                "model_id": t["model_id"],
                "model_name": t["model_name"],
                "is_mock": t["is_mock"],
                "result_url": f"/api/stain/result?task_id={tid}",
                "duration_ms": t.get("duration_ms")
            })
    return {"results": results, "total": len(results)}


# ---------- 历史图像库增强 ----------
# 已有 load_existing_files() 在启动时扫描 uploaded_wsi
# 这里添加 /api/history 接口返回更丰富的历史信息

@app.get("/api/history")
async def list_history(limit: int = 100, offset: int = 0):
    """获取历史图像库（含统计信息）"""
    slides = []
    for file_id, slide in slide_cache.items():
        filepath = pyramid_cache.get(file_id, "")
        filename = os.path.basename(filepath) if filepath else file_id
        file_size = os.path.getsize(filepath) if filepath and os.path.exists(filepath) else 0

        # 统计该文件关联的任务数
        related_tasks = sum(1 for t in task_queue.values() if t["file_id"] == file_id)

        slides.append({
            "file_id": file_id,
            "filename": filename,
            "dimensions": list(slide.dimensions),
            "level_count": slide.level_count,
            "file_size_mb": round(file_size / (1024 * 1024), 2),
            "stain_task_count": related_tasks,
            "overview_url": f"/api/overview?file_id={file_id}"
        })

    slides.sort(key=lambda x: x["filename"])
    total = len(slides)
    slides = slides[offset:offset + limit]
    return {"slides": slides, "total": total}


# ============================================================
# 【新增】Patch 裁切和批量染色系统
# ============================================================

# 全局存储
patch_store = {}  # patch_id -> {file_id, x, y, w, h, mode, image_path, thumb_path}
batch_task_store = {}  # task_id -> batch task info
assembled_images = {}  # task_id_model_id -> assembled image path
patch_store_lock = threading.Lock()

# 网格裁切后台任务：job_id -> {status, progress, total, file_id, message, total_patches}
crop_jobs = {}


def save_patch_meta(file_id: str):
    """将指定 slide 的 patch 元数据持久化到 meta.json（后端重启后可恢复）"""
    try:
        with patch_store_lock:
            meta = [p for p in patch_store.values() if p["file_id"] == file_id]
        meta_dir = os.path.join(UPLOAD_DIR, file_id, "patches")
        os.makedirs(meta_dir, exist_ok=True)
        meta_path = os.path.join(meta_dir, "meta.json")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ 保存 patch 元数据失败 ({file_id}): {e}")


def load_patch_meta():
    """启动时从磁盘 meta.json 重建 patch_store"""
    count = 0
    if not os.path.exists(UPLOAD_DIR):
        return
    for entry in os.listdir(UPLOAD_DIR):
        meta_path = os.path.join(UPLOAD_DIR, entry, "patches", "meta.json")
        if not os.path.isfile(meta_path):
            continue
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                patches = json.load(f)
            for p in patches:
                # 校验图像与缩略图文件仍然存在
                if os.path.exists(p.get("image_path", "")) and os.path.exists(p.get("thumb_path", "")):
                    patch_store[p["patch_id"]] = p
                    count += 1
        except Exception as e:
            print(f"⚠️ 加载 patch 元数据失败 ({entry}): {e}")
    if count > 0:
        print(f"📦 已从磁盘恢复 {count} 个 Patch 元数据")


def save_batch_task(task: dict):
    """将批量染色任务元数据持久化到结果目录（后端重启后可恢复）"""
    try:
        result_dir = os.path.join(UPLOAD_DIR, "stained", task["task_id"])
        os.makedirs(result_dir, exist_ok=True)
        with open(os.path.join(result_dir, "task.json"), "w", encoding="utf-8") as f:
            json.dump(task, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ 保存任务元数据失败 ({task['task_id']}): {e}")


def load_batch_tasks():
    """启动时从磁盘恢复批量染色任务（task.json 优先；孤儿目录从结果文件名重建）"""
    stained_root = os.path.join(UPLOAD_DIR, "stained")
    if not os.path.isdir(stained_root):
        return
    restored = 0
    for entry in os.listdir(stained_root):
        task_dir = os.path.join(stained_root, entry)
        if not os.path.isdir(task_dir) or not entry.startswith("batch_"):
            continue
        if entry in batch_task_store:
            continue

        meta_path = os.path.join(task_dir, "task.json")
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    task = json.load(f)
                # 中断的任务标记失败（可通过重试恢复执行）
                if task.get("status") in ("pending", "running"):
                    task["status"] = "failed"
                batch_task_store[entry] = task
                restored += 1
                continue
            except Exception as e:
                print(f"⚠️ 加载任务元数据失败 ({entry}): {e}")

        # 孤儿目录：从结果文件名重建（文件名格式 {patch_id}_{model_id}.jpg）
        try:
            files = [f for f in os.listdir(task_dir) if f.endswith(".jpg")]
            known_models = list(model_registry.keys())
            patch_ids, model_ids = [], []
            for fn in files:
                for mid in known_models:
                    suffix = f"_{mid}.jpg"
                    if fn.endswith(suffix):
                        pid = fn[:-len(suffix)]
                        if pid not in patch_ids:
                            patch_ids.append(pid)
                        if mid not in model_ids:
                            model_ids.append(mid)
                        break
            if not patch_ids or not model_ids:
                continue

            results = {}
            done = 0
            for fn in files:
                for mid in model_ids:
                    suffix = f"_{mid}.jpg"
                    if fn.endswith(suffix):
                        pid = fn[:-len(suffix)]
                        results.setdefault(pid, {})[mid] = {
                            "status": "done",
                            "stained_image_path": os.path.join(task_dir, fn),
                            "stained_image_url": f"/api/stain/batch-result?task_id={entry}&patch_id={pid}&model_id={mid}"
                        }
                        done += 1
                        break

            batch_task_store[entry] = {
                "task_id": entry,
                "patch_ids": patch_ids,
                "model_ids": model_ids,
                "stain_direction": "HE",  # 孤儿恢复无法得知，默认 HE
                "stain_params": {"stain_intensity": 0.7, "contrast": 1.2, "saturation": 1.1},
                "status": "completed",
                "total": len(patch_ids) * len(model_ids),
                "done_count": done,
                "failed_count": 0,
                "progress": 100,
                "created_at": os.path.getmtime(task_dir),
                "started_at": None,
                "completed_at": os.path.getmtime(task_dir),
                "results": results
            }
            restored += 1
        except Exception as e:
            print(f"⚠️ 重建孤儿任务失败 ({entry}): {e}")

    if restored > 0:
        print(f"🧪 已从磁盘恢复 {restored} 个批量染色任务")


# ---------- Patch 裁切 API ----------

class CropGridRequest(BaseModel):
    output_size: int = 1024
    overlap: int = 128
    region: Optional[Dict[str, int]] = None  # {x, y, w, h} or None for entire WSI


def _run_grid_crop(file_id: str, req: CropGridRequest, job_id: str):
    """在后台线程中执行网格裁切（避免阻塞事件循环）"""
    try:
        slide = slide_cache[file_id]
        slide_w, slide_h = slide.dimensions

        if req.region:
            start_x = max(0, req.region.get("x", 0))
            start_y = max(0, req.region.get("y", 0))
            end_x = min(slide_w, start_x + req.region.get("w", slide_w))
            end_y = min(slide_h, start_y + req.region.get("h", slide_h))
        else:
            start_x, start_y = 0, 0
            end_x, end_y = slide_w, slide_h

        output_size = req.output_size
        overlap = req.overlap
        step = output_size - overlap

        patch_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "grid")
        thumb_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "thumbs")
        os.makedirs(patch_dir, exist_ok=True)
        os.makedirs(thumb_dir, exist_ok=True)

        patch_count = 0
        y = start_y
        while y < end_y:
            x = start_x
            while x < end_x:
                read_w = min(output_size, end_x - x)
                read_h = min(output_size, end_y - y)

                try:
                    patch = slide.read_region((x, y), 0, (read_w, read_h))
                    patch = patch.convert("RGB")

                    if read_w < output_size or read_h < output_size:
                        patch = normalize_to_1024(patch, output_size)

                    patch_id = f"{file_id}_grid_{job_id}_{patch_count}"
                    patch_path = os.path.join(patch_dir, f"{patch_id}.png")
                    thumb_path = os.path.join(thumb_dir, f"{patch_id}_thumb.jpg")

                    patch.save(patch_path, "PNG")

                    thumb = patch.copy()
                    thumb.thumbnail((256, 256), Image.LANCZOS)
                    thumb.save(thumb_path, "JPEG", quality=85)

                    with patch_store_lock:
                        patch_store[patch_id] = {
                            "patch_id": patch_id,
                            "file_id": file_id,
                            "x": x,
                            "y": y,
                            "w": read_w,
                            "h": read_h,
                            "mode": "grid",
                            "image_path": patch_path,
                            "thumb_path": thumb_path,
                            "thumb_url": f"/api/patches/{patch_id}/thumb"
                        }

                    patch_count += 1
                    crop_jobs[job_id]["progress"] = patch_count

                except Exception as e:
                    print(f"裁切失败 at ({x}, {y}): {e}")

                x += step
            y += step

        # 持久化元数据
        save_patch_meta(file_id)

        crop_jobs[job_id]["status"] = "completed"
        crop_jobs[job_id]["total_patches"] = patch_count
        print(f"✅ 网格裁切完成: {file_id} job={job_id} 共 {patch_count} 个 patch")

    except Exception as e:
        crop_jobs[job_id]["status"] = "failed"
        crop_jobs[job_id]["message"] = str(e)
        print(f"❌ 网格裁切失败: {file_id} job={job_id} - {e}")


@app.post("/api/slides/{file_id}/crop-grid")
async def crop_grid(file_id: str, req: CropGridRequest):
    """自动网格裁切 WSI（后台任务，立即返回 job_id 用于轮询进度）"""
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")

    slide = slide_cache[file_id]
    slide_w, slide_h = slide.dimensions

    # 确定裁切区域
    if req.region:
        start_x = max(0, req.region.get("x", 0))
        start_y = max(0, req.region.get("y", 0))
        end_x = min(slide_w, start_x + req.region.get("w", slide_w))
        end_y = min(slide_h, start_y + req.region.get("h", slide_h))
    else:
        start_x, start_y = 0, 0
        end_x, end_y = slide_w, slide_h

    step = req.output_size - req.overlap
    if step <= 0:
        raise HTTPException(status_code=400, detail="overlap 必须小于 output_size")

    # 预估 patch 总数
    total = 0
    if end_x > start_x and end_y > start_y:
        cols = (end_x - start_x + step - 1) // step
        rows = (end_y - start_y + step - 1) // step
        total = cols * rows

    job_id = uuid.uuid4().hex[:12]
    crop_jobs[job_id] = {
        "job_id": job_id,
        "status": "running",
        "progress": 0,
        "total": total,
        "file_id": file_id,
        "message": ""
    }

    thread = threading.Thread(target=_run_grid_crop, args=(file_id, req, job_id), daemon=True)
    thread.start()

    return {
        "job_id": job_id,
        "status": "running",
        "total": total,
        "file_id": file_id,
        "output_size": req.output_size,
        "overlap": req.overlap,
        "region": req.region
    }


@app.get("/api/crop-grid/{job_id}/status")
async def get_crop_job_status(job_id: str):
    """查询网格裁切后台任务进度"""
    if job_id not in crop_jobs:
        raise HTTPException(status_code=404, detail="裁切任务不存在")
    return crop_jobs[job_id]


class CropROIRequest(BaseModel):
    roi_x: int
    roi_y: int
    roi_w: int
    roi_h: int
    output_w: int = 1024
    output_h: int = 1024


@app.post("/api/slides/{file_id}/crop-roi")
async def crop_roi_normalized(file_id: str, req: CropROIRequest):
    """医生手动 ROI 裁切，自动归一化到 1024×1024"""
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")

    slide = slide_cache[file_id]
    slide_w, slide_h = slide.dimensions

    # 边界检查
    roi_x = max(0, min(req.roi_x, slide_w - 1))
    roi_y = max(0, min(req.roi_y, slide_h - 1))
    roi_w = max(1, min(req.roi_w, slide_w - roi_x))
    roi_h = max(1, min(req.roi_h, slide_h - roi_y))

    # 读取 ROI（Level 0）
    patch = slide.read_region((roi_x, roi_y), 0, (roi_w, roi_h))
    patch = patch.convert("RGB")

    # 归一化处理
    patches_result = []

    # 情况1: 尺寸刚好或小于 1024x1024，直接归一化
    if roi_w <= req.output_w and roi_h <= req.output_h:
        normalized = normalize_to_1024(patch, req.output_w)

        patch_id = f"{file_id}_roi_{uuid.uuid4().hex[:8]}"
        patch_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "roi")
        thumb_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "thumbs")
        os.makedirs(patch_dir, exist_ok=True)
        os.makedirs(thumb_dir, exist_ok=True)

        patch_path = os.path.join(patch_dir, f"{patch_id}.png")
        thumb_path = os.path.join(thumb_dir, f"{patch_id}_thumb.jpg")

        normalized.save(patch_path, "PNG")

        thumb = normalized.copy()
        thumb.thumbnail((256, 256), Image.LANCZOS)
        thumb.save(thumb_path, "JPEG", quality=85)

        patch_store[patch_id] = {
            "patch_id": patch_id,
            "file_id": file_id,
            "x": roi_x,
            "y": roi_y,
            "w": roi_w,
            "h": roi_h,
            "mode": "roi",
            "image_path": patch_path,
            "thumb_path": thumb_path,
            "thumb_url": f"/api/patches/{patch_id}/thumb"
        }

        patches_result.append(patch_store[patch_id])

    # 情况2: 尺寸大于 1024x1024，自动切分成多个 patch
    else:
        grid_x_count = (roi_w + req.output_w - 1) // req.output_w
        grid_y_count = (roi_h + req.output_h - 1) // req.output_h

        for gy in range(grid_y_count):
            for gx in range(grid_x_count):
                sub_x = gx * req.output_w
                sub_y = gy * req.output_h
                sub_w = min(req.output_w, roi_w - sub_x)
                sub_h = min(req.output_h, roi_h - sub_y)

                sub_patch = patch.crop((sub_x, sub_y, sub_x + sub_w, sub_y + sub_h))
                sub_patch = normalize_to_1024(sub_patch, req.output_w)

                patch_id = f"{file_id}_roi_{uuid.uuid4().hex[:8]}"
                patch_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "roi")
                thumb_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "thumbs")
                os.makedirs(patch_dir, exist_ok=True)
                os.makedirs(thumb_dir, exist_ok=True)

                patch_path = os.path.join(patch_dir, f"{patch_id}.png")
                thumb_path = os.path.join(thumb_dir, f"{patch_id}_thumb.jpg")

                sub_patch.save(patch_path, "PNG")

                thumb = sub_patch.copy()
                thumb.thumbnail((256, 256), Image.LANCZOS)
                thumb.save(thumb_path, "JPEG", quality=85)

                patch_store[patch_id] = {
                    "patch_id": patch_id,
                    "file_id": file_id,
                    "x": roi_x + sub_x,
                    "y": roi_y + sub_y,
                    "w": sub_w,
                    "h": sub_h,
                    "mode": "roi",
                    "image_path": patch_path,
                    "thumb_path": thumb_path,
                    "thumb_url": f"/api/patches/{patch_id}/thumb"
                }

                patches_result.append(patch_store[patch_id])

    # 持久化元数据
    save_patch_meta(file_id)

    return {
        "file_id": file_id,
        "roi_coords": {"x": roi_x, "y": roi_y, "w": roi_w, "h": roi_h},
        "total_patches": len(patches_result),
        "patches": patches_result
    }


@app.get("/api/patches")
async def list_patches(slide_id: Optional[str] = None):
    """列出所有 patch 或指定 slide 的 patch"""
    patches = list(patch_store.values())

    if slide_id:
        patches = [p for p in patches if p["file_id"] == slide_id]

    return {
        "patches": patches,
        "total": len(patches)
    }


@app.get("/api/patches/{patch_id}/thumb")
async def get_patch_thumb(patch_id: str):
    """获取 patch 缩略图"""
    if patch_id not in patch_store:
        raise HTTPException(status_code=404, detail="Patch 不存在")

    thumb_path = patch_store[patch_id]["thumb_path"]
    if not os.path.exists(thumb_path):
        raise HTTPException(status_code=404, detail="缩略图文件不存在")

    from fastapi.responses import FileResponse
    return FileResponse(thumb_path, media_type="image/jpeg")


# ---------- 批量染色任务 API ----------

class BatchStainTaskRequest(BaseModel):
    patch_ids: List[str]
    model_ids: List[str]
    stain_direction: str
    stain_params: Optional[Dict[str, Any]] = None


@app.post("/api/stain/batch-task")
async def create_batch_stain_task(req: BatchStainTaskRequest):
    """创建批量染色任务（多个 patch × 多个模型）"""
    # 验证输入
    for model_id in req.model_ids:
        if model_id not in model_registry:
            raise HTTPException(status_code=404, detail=f"模型不存在: {model_id}")

    for patch_id in req.patch_ids:
        if patch_id not in patch_store:
            raise HTTPException(status_code=404, detail=f"Patch 不存在: {patch_id}")

    if req.stain_direction not in [d["id"] for d in STAIN_DIRECTIONS]:
        raise HTTPException(status_code=400, detail=f"不支持的染色方向: {req.stain_direction}")

    # 创建批量任务
    task_id = f"batch_{uuid.uuid4().hex[:8]}"
    total = len(req.patch_ids) * len(req.model_ids)

    batch_task_store[task_id] = {
        "task_id": task_id,
        "patch_ids": req.patch_ids,
        "model_ids": req.model_ids,
        "stain_direction": req.stain_direction,
        "stain_params": req.stain_params or {"stain_intensity": 0.7, "contrast": 1.2, "saturation": 1.1},
        "status": "pending",
        "total": total,
        "done_count": 0,
        "failed_count": 0,
        "progress": 0,
        "created_at": time.time(),
        "started_at": None,
        "completed_at": None,
        "results": {}  # {patch_id: {model_id: stained_image_path}}
    }

    # 异步执行批量任务
    asyncio.create_task(_execute_batch_stain_task(task_id))

    return {
        "task_id": task_id,
        "status": "pending",
        "total": total,
        "message": "批量染色任务已创建"
    }


async def _execute_batch_stain_task(task_id: str):
    """后台异步执行批量染色任务"""
    task = batch_task_store.get(task_id)
    if not task:
        return

    task["status"] = "running"
    task["started_at"] = time.time()

    stain_params = task["stain_params"]
    stain_direction = task["stain_direction"]

    # 创建结果目录
    result_dir = os.path.join(UPLOAD_DIR, "stained", task_id)
    os.makedirs(result_dir, exist_ok=True)

    # 逐个处理 patch × model 组合
    for patch_id in task["patch_ids"]:
        if patch_id not in patch_store:
            continue

        patch_info = patch_store[patch_id]
        patch_path = patch_info["image_path"]

        if not os.path.exists(patch_path):
            continue

        # 读取 patch 图像
        patch_img = Image.open(patch_path).convert("RGB")

        if patch_id not in task["results"]:
            task["results"][patch_id] = {}

        for model_id in task["model_ids"]:
            try:
                # 应用染色
                model = model_registry.get(model_id, {})
                if model.get("is_mock", True):
                    stained = apply_mock_stain(patch_img, stain_direction, stain_params)
                else:
                    # 真实模型占位
                    stained = patch_img

                # 保存结果
                result_filename = f"{patch_id}_{model_id}.jpg"
                result_path = os.path.join(result_dir, result_filename)
                stained.save(result_path, "JPEG", quality=92)

                task["results"][patch_id][model_id] = {
                    "status": "done",
                    "stained_image_path": result_path,
                    "stained_image_url": f"/api/stain/batch-result?task_id={task_id}&patch_id={patch_id}&model_id={model_id}"
                }

                task["done_count"] += 1

            except Exception as e:
                print(f"染色失败 {patch_id} × {model_id}: {e}")
                task["results"][patch_id][model_id] = {
                    "status": "failed",
                    "error": str(e)
                }
                task["failed_count"] += 1

            # 更新进度
            task["progress"] = int((task["done_count"] + task["failed_count"]) / task["total"] * 100)

    task["status"] = "completed"
    task["completed_at"] = time.time()
    task["progress"] = 100
    save_batch_task(task)


def _recount_batch_task(task: dict):
    """根据 results 重算任务计数（重试后调用）"""
    done = failed = 0
    for models in task.get("results", {}).values():
        for r in models.values():
            if r.get("status") == "done":
                done += 1
            elif r.get("status") == "failed":
                failed += 1
    task["done_count"] = done
    task["failed_count"] = failed
    task["progress"] = int((done + failed) / task["total"] * 100) if task["total"] else 100


@app.post("/api/stain/tasks/{task_id}/retry")
async def retry_batch_task(task_id: str):
    """重试批量染色任务中失败的子任务"""
    task = batch_task_store.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    # 收集失败的 patch × model 组合
    failed_combos = [
        (pid, mid)
        for pid, models in task.get("results", {}).items()
        for mid, r in models.items()
        if r.get("status") == "failed"
    ]
    if not failed_combos:
        return {"task_id": task_id, "retried": 0, "message": "没有需要重试的失败项"}

    # 重置任务状态为运行中
    task["status"] = "running"
    asyncio.create_task(_execute_retry(task_id, failed_combos))

    return {"task_id": task_id, "retried": len(failed_combos), "message": f"正在重试 {len(failed_combos)} 个失败项"}


async def _execute_retry(task_id: str, combos: list):
    """后台重试失败的子任务"""
    task = batch_task_store.get(task_id)
    if not task:
        return

    stain_params = task["stain_params"]
    stain_direction = task["stain_direction"]
    result_dir = os.path.join(UPLOAD_DIR, "stained", task_id)
    os.makedirs(result_dir, exist_ok=True)

    for patch_id, model_id in combos:
        try:
            patch_info = patch_store.get(patch_id)
            if not patch_info:
                raise RuntimeError("patch 元数据丢失")

            patch_img = Image.open(patch_info["image_path"]).convert("RGB")
            stained = apply_mock_stain(patch_img, stain_direction, stain_params)

            result_path = os.path.join(result_dir, f"{patch_id}_{model_id}.jpg")
            stained.save(result_path, "JPEG", quality=92)

            task["results"][patch_id][model_id] = {
                "status": "done",
                "stained_image_path": result_path,
                "stained_image_url": f"/api/stain/batch-result?task_id={task_id}&patch_id={patch_id}&model_id={model_id}"
            }
        except Exception as e:
            print(f"重试失败 {patch_id} × {model_id}: {e}")
            task["results"].setdefault(patch_id, {}).setdefault(model_id, {"status": "failed", "error": str(e)})
            task["results"][patch_id][model_id] = {"status": "failed", "error": str(e)}

        _recount_batch_task(task)

    task["status"] = "completed"
    task["completed_at"] = time.time()
    save_batch_task(task)


@app.get("/api/stain/batch-tasks")
async def list_batch_tasks(status: Optional[str] = None, patch_id: Optional[str] = None):
    """获取批量染色任务列表（前端任务中心用；可按状态或包含某 patch 过滤）"""
    tasks = []
    for task_id, task in batch_task_store.items():
        if status and task["status"] != status:
            continue
        if patch_id and patch_id not in task.get("patch_ids", []):
            continue

        # 从第一个 patch_id 推导 file_id（patch_id 格式: {file_id}_x_y）
        file_id = None
        for pid in task.get("patch_ids", []):
            info = patch_store.get(pid)
            if info:
                file_id = info.get("file_id")
                break
            file_id = pid.split("_")[0]
            break

        # 计算 patch 覆盖的坐标范围（前端对比页初始定位用）
        bounds = None
        coords = [(patch_store[pid]["x"], patch_store[pid]["y"],
                   patch_store[pid]["w"], patch_store[pid]["h"])
                  for pid in task.get("patch_ids", []) if pid in patch_store]
        if coords:
            x0 = min(c[0] for c in coords)
            y0 = min(c[1] for c in coords)
            x1 = max(c[0] + c[2] for c in coords)
            y1 = max(c[1] + c[3] for c in coords)
            bounds = {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}

        tasks.append({
            "task_id": task_id,
            "file_id": file_id,
            "bounds": bounds,
            "patch_ids": task.get("patch_ids", []),
            "stain_direction": task["stain_direction"],
            "model_ids": task["model_ids"],
            "model_names": [
                model_registry.get(mid, {}).get("name", mid)
                for mid in task["model_ids"]
            ],
            "patch_count": len(task.get("patch_ids", [])),
            "status": task["status"],
            "total": task["total"],
            "done_count": task["done_count"],
            "failed_count": task["failed_count"],
            "progress": task["progress"],
            "created_at": task["created_at"],
            "completed_at": task.get("completed_at")
        })

    tasks.sort(key=lambda t: t["created_at"], reverse=True)
    return {"tasks": tasks, "total": len(tasks)}


@app.get("/api/stain/tasks/{task_id}")
async def get_batch_task_status(task_id: str):
    """查询批量任务状态"""
    if task_id not in batch_task_store:
        raise HTTPException(status_code=404, detail="任务不存在")
    return batch_task_store[task_id]


@app.get("/api/stain/tasks/{task_id}/patch/{patch_id}")
async def get_batch_task_patch_results(task_id: str, patch_id: str):
    """获取指定 patch 的所有模型染色结果"""
    if task_id not in batch_task_store:
        raise HTTPException(status_code=404, detail="任务不存在")

    task = batch_task_store[task_id]
    if patch_id not in task["results"]:
        raise HTTPException(status_code=404, detail="Patch 结果不存在")

    return {
        "task_id": task_id,
        "patch_id": patch_id,
        "results": [
            {
                "model_id": model_id,
                "model_name": model_registry.get(model_id, {}).get("name", model_id),
                **result
            }
            for model_id, result in task["results"][patch_id].items()
        ]
    }


@app.get("/api/stain/batch-result")
async def get_batch_stain_result(
    task_id: str = Query(...),
    patch_id: str = Query(...),
    model_id: str = Query(...)
):
    """获取批量染色结果图片"""
    if task_id not in batch_task_store:
        raise HTTPException(status_code=404, detail="任务不存在")

    task = batch_task_store[task_id]
    if patch_id not in task["results"] or model_id not in task["results"][patch_id]:
        raise HTTPException(status_code=404, detail="结果不存在")

    result_path = task["results"][patch_id][model_id].get("stained_image_path")
    if not result_path or not os.path.exists(result_path):
        raise HTTPException(status_code=404, detail="结果文件不存在")

    from fastapi.responses import FileResponse
    return FileResponse(result_path, media_type="image/jpeg")


# ---------- 拼回大图 API ----------

# 染色结果图缓存: (task_id, model_id, patch_id) -> PIL Image（内存友好，单张 1024² 很小）
_stained_img_cache = {}


def _get_stained_image(task_id: str, model_id: str, patch_id: str):
    """带缓存地读取某个 patch 的染色结果图"""
    key = (task_id, model_id, patch_id)
    if key in _stained_img_cache:
        return _stained_img_cache[key]
    task = batch_task_store.get(task_id, {})
    result_info = task.get("results", {}).get(patch_id, {}).get(model_id)
    if not result_info or result_info.get("status") != "done":
        return None
    path = result_info.get("stained_image_path")
    if not path or not os.path.exists(path):
        return None
    img = Image.open(path).convert("RGB")
    # 简单 LRU：超过 64 张就清空
    if len(_stained_img_cache) > 64:
        _stained_img_cache.clear()
    _stained_img_cache[key] = img
    return img


@app.get("/api/stain/assembled-block")
async def get_assembled_stain_block(
    task_id: str = Query(...),
    model_id: str = Query(...),
    view_x: float = Query(...),
    view_y: float = Query(...),
    zoom: float = Query(...),
    window_w: int = Query(...),
    window_h: int = Query(...)
):
    """按视口实时拼接染色结果，返回区域 JPEG（避免生成超大整图）"""
    if task_id not in batch_task_store:
        raise HTTPException(status_code=404, detail="任务不存在")

    task = batch_task_store[task_id]
    if task["status"] != "completed":
        raise HTTPException(status_code=400, detail="任务尚未完成")

    # 视口的 level0 覆盖范围
    view_w = int(window_w / zoom)
    view_h = int(window_h / zoom)
    vx = int(view_x)
    vy = int(view_y)

    # 视口画布（白色背景 = 未染色区域）
    canvas = Image.new("RGB", (window_w, window_h), (255, 255, 255))

    pasted = False
    for patch_id in task["patch_ids"]:
        patch_info = patch_store.get(patch_id)
        if not patch_info:
            continue

        px, py = patch_info["x"], patch_info["y"]
        pw, ph = patch_info["w"], patch_info["h"]

        # 与视口求交集（level0 坐标）
        ix0 = max(vx, px)
        iy0 = max(vy, py)
        ix1 = min(vx + view_w, px + pw)
        iy1 = min(vy + view_h, py + ph)
        if ix0 >= ix1 or iy0 >= iy1:
            continue  # 不在视口内

        stained = _get_stained_image(task_id, model_id, patch_id)
        if stained is None:
            continue

        # 染色图像素空间与 level0 patch 空间的比例（ROI 裁切的 patch 是缩小的，如 72304→512）
        sx = stained.width / pw
        sy = stained.height / ph

        # 从染色图中裁出交集区域（先把 level0 交集坐标映射到染色图像素坐标）
        crop_x0 = int((ix0 - px) * sx)
        crop_y0 = int((iy0 - py) * sy)
        crop_x1 = int((ix1 - px) * sx)
        crop_y1 = int((iy1 - py) * sy)
        crop_x1 = max(crop_x0 + 1, min(crop_x1, stained.width))
        crop_y1 = max(crop_y0 + 1, min(crop_y1, stained.height))
        region = stained.crop((crop_x0, crop_y0, crop_x1, crop_y1))

        # 缩放到窗口尺寸并贴到画布对应位置
        dst_w = max(1, int((ix1 - ix0) * zoom))
        dst_h = max(1, int((iy1 - iy0) * zoom))
        if dst_w != region.width or dst_h != region.height:
            region = region.resize((dst_w, dst_h), Image.LANCZOS)

        canvas.paste(region, (int((ix0 - vx) * zoom), int((iy0 - vy) * zoom)))
        pasted = True

    if not pasted:
        raise HTTPException(status_code=404, detail="视口内无染色结果")

    return StreamingResponse(pil2bytes(canvas, "JPEG", 90), media_type="image/jpeg")


# ============================================================
# 【新增】医生诊断批注系统
# ============================================================

evaluation_store = {}  # evaluation_id -> evaluation data


class EvaluationRequest(BaseModel):
    task_id: str
    patch_id: str
    model_id: str
    is_best: bool = False
    diagnosis: Optional[str] = None
    evaluator: Optional[str] = "医生"


@app.post("/api/stain/evaluation")
async def create_evaluation(req: EvaluationRequest):
    """创建医生诊断批注"""
    eval_id = f"eval_{uuid.uuid4().hex[:8]}"

    evaluation_store[eval_id] = {
        "evaluation_id": eval_id,
        "task_id": req.task_id,
        "patch_id": req.patch_id,
        "model_id": req.model_id,
        "is_best": req.is_best,
        "diagnosis": req.diagnosis,
        "evaluator": req.evaluator,
        "evaluated_at": time.time()
    }

    return {
        "evaluation_id": eval_id,
        "status": "success",
        "message": "诊断批注已保存"
    }


@app.get("/api/stain/evaluations")
async def list_evaluations(task_id: Optional[str] = None):
    """获取所有诊断批注或指定任务的批注"""
    evaluations = list(evaluation_store.values())

    if task_id:
        evaluations = [e for e in evaluations if e["task_id"] == task_id]

    return {
        "evaluations": evaluations,
        "total": len(evaluations)
    }


@app.get("/api/slides/{file_id}/history")
async def get_slide_history(file_id: str):
    """获取切片的染色历史"""
    # 查找所有相关的批量任务
    related_tasks = []

    for task_id, task in batch_task_store.items():
        # 检查任务中是否有该 file_id 的 patch
        has_slide = any(
            patch_store.get(pid, {}).get("file_id") == file_id
            for pid in task.get("patch_ids", [])
        )

        if has_slide:
            # 统计该任务的评价数
            eval_count = sum(
                1 for e in evaluation_store.values()
                if e["task_id"] == task_id
            )

            related_tasks.append({
                "task_id": task_id,
                "stain_direction": task["stain_direction"],
                "model_ids": task["model_ids"],
                "status": task["status"],
                "created_at": task["created_at"],
                "evaluations_count": eval_count
            })

    # 按创建时间倒序
    related_tasks.sort(key=lambda t: t["created_at"], reverse=True)

    return {
        "file_id": file_id,
        "history": related_tasks,
        "total": len(related_tasks)
    }


# ============================================================
# 【新增】病例管理系统
# ============================================================

case_store = {}  # case_id -> case data

CASE_STORE_PATH = os.path.join(UPLOAD_DIR, "cases.json")


def save_case_store():
    """持久化病例数据（患者档案不能因重启丢失）"""
    try:
        with open(CASE_STORE_PATH, "w", encoding="utf-8") as f:
            json.dump(case_store, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ 保存病例数据失败: {e}")


def load_case_store():
    """启动时从磁盘恢复病例数据"""
    global case_store
    if not os.path.isfile(CASE_STORE_PATH):
        return
    try:
        with open(CASE_STORE_PATH, "r", encoding="utf-8") as f:
            case_store = json.load(f)
        print(f"👤 已从磁盘恢复 {len(case_store)} 个病例（患者档案）")
    except Exception as e:
        print(f"⚠️ 加载病例数据失败: {e}")


class CaseRequest(BaseModel):
    patient_name: Optional[str] = None
    case_number: Optional[str] = None
    gender: Optional[str] = None
    age: Optional[int] = None
    biopsy_site: Optional[str] = None
    clinical_diagnosis: Optional[str] = None


@app.post("/api/cases")
async def create_case(req: CaseRequest):
    """创建病例"""
    case_id = f"case_{uuid.uuid4().hex[:8]}"

    case_store[case_id] = {
        "case_id": case_id,
        "patient_name": req.patient_name,
        "case_number": req.case_number,
        "gender": req.gender,
        "age": req.age,
        "biopsy_site": req.biopsy_site,
        "clinical_diagnosis": req.clinical_diagnosis,
        "slides": [],
        "created_at": time.time(),
        "updated_at": time.time()
    }

    return case_store[case_id]


@app.post("/api/cases/{case_id}/slides")
async def add_slide_to_case(case_id: str, file_id: str = Body(..., embed=True)):
    """将切片关联到病例"""
    if case_id not in case_store:
        raise HTTPException(status_code=404, detail="病例不存在")

    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")

    case = case_store[case_id]
    if file_id not in case["slides"]:
        case["slides"].append(file_id)
        case["updated_at"] = time.time()
        save_case_store()

    return {
        "case_id": case_id,
        "slides": case["slides"],
        "status": "success"
    }


@app.get("/api/cases")
async def list_cases():
    """获取所有病例列表"""
    cases = []

    for case_id, case in case_store.items():
        cases.append({
            "case_id": case_id,
            "patient_name": case.get("patient_name", "未命名"),
            "case_number": case.get("case_number", ""),
            "slide_count": len(case.get("slides", [])),
            "created_at": case.get("created_at", 0)
        })

    # 按创建时间倒序
    cases.sort(key=lambda c: c["created_at"], reverse=True)

    return {
        "cases": cases,
        "total": len(cases)
    }


@app.get("/api/cases/{case_id}")
async def get_case_detail(case_id: str):
    """获取病例详情"""
    if case_id not in case_store:
        raise HTTPException(status_code=404, detail="病例不存在")

    case = case_store[case_id]

    # 获取关联的切片信息
    slides_info = []
    for file_id in case.get("slides", []):
        if file_id in slide_cache:
            slide = slide_cache[file_id]
            filepath = pyramid_cache.get(file_id, "")
            filename = os.path.basename(filepath) if filepath else file_id

            slides_info.append({
                "file_id": file_id,
                "filename": filename,
                "dimensions": list(slide.dimensions),
                "level_count": slide.level_count
            })

    # 获取染色历史统计
    stain_history_count = 0
    for task_id, task in batch_task_store.items():
        has_case_slide = any(
            patch_store.get(pid, {}).get("file_id") in case.get("slides", [])
            for pid in task.get("patch_ids", [])
        )
        if has_case_slide:
            stain_history_count += 1

    return {
        **case,
        "slides_info": slides_info,
        "stain_history_count": stain_history_count
    }


# ========== 启动服务 ==========
if __name__ == "__main__":
    import uvicorn
    print("""
╔═══════════════════════════════════════════════╗
║  病理图像AI虚拟染色分析系统 - 数据引擎已启动  ║
╠═══════════════════════════════════════════════╣
║  API 接口层: http://localhost:8001/           ║
║  支持 WSI 查看 + AI 染色模拟 + ROI 裁切       ║
╚═══════════════════════════════════════════════╝
    """)
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=True, log_level="info")