# -*- coding: utf-8 -*-
import os
import sys
import io
import json
import uuid
import time
import shutil
import threading
import math
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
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

# ========== 配置 OpenSlide DLL 路径（Windows） ==========
if os.name == 'nt':
    # 优先使用环境变量 OPENSLIDE_BIN_PATH，其次尝试项目内的 openslide-bin/bin
    OPENSLIDE_PATH = os.environ.get("OPENSLIDE_BIN_PATH", "")
    if not OPENSLIDE_PATH:
        for candidate in (
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "openslide-bin", "bin"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "openslide-bin", "bin"),
        ):
            if os.path.isdir(candidate):
                OPENSLIDE_PATH = candidate
                break
    if OPENSLIDE_PATH and os.path.isdir(OPENSLIDE_PATH):
        try:
            os.add_dll_directory(OPENSLIDE_PATH)
            os.environ['PATH'] = OPENSLIDE_PATH + os.pathsep + os.environ.get('PATH', '')
            print(f"✅ OpenSlide DLL 路径已配置：{OPENSLIDE_PATH}")
        except Exception as e:
            print(f"⚠️ 配置 OpenSlide DLL 路径失败：{e}")
    else:
        print("⚠️ 未找到 OpenSlide DLL。请下载 openslide-bin 并设置环境变量 OPENSLIDE_BIN_PATH 指向其 bin 目录，")
        print("   或将 openslide-bin 解压到项目目录下，否则无法打开 WSI 文件。")

# ========== 导入依赖库 ==========
from fastapi import FastAPI, UploadFile, File, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

# macOS(Homebrew)的 OpenSlide 库装在 /opt/homebrew/lib,不在默认动态库搜索路径中
if sys.platform == 'darwin':
    _brew_lib = '/opt/homebrew/lib'
    if os.path.isdir(_brew_lib) and _brew_lib not in os.environ.get('DYLD_FALLBACK_LIBRARY_PATH', ''):
        os.environ['DYLD_FALLBACK_LIBRARY_PATH'] = _brew_lib + ':' + os.environ.get('DYLD_FALLBACK_LIBRARY_PATH', '')

import openslide
from PIL import Image

# ========== 导入原有核心代码（自动把项目根目录加入 sys.path） ==========
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
    print(f"✅ 已添加项目根目录：{PROJECT_ROOT}")

from backend.deletion import DeletionTransaction, recover_deletions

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
UPLOAD_DIR = os.path.abspath(os.path.expanduser(os.environ.get(
    "WSI_UPLOAD_DIR", os.path.join(PROJECT_ROOT, "backend", "uploaded_wsi")
)))
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ========== 【优化1】LRU缓存 ==========
# This is the registered slide collection, not an evictable tile cache. Removing
# its entries makes previously uploaded files disappear from every API.
slide_cache = OrderedDict()
pyramid_cache = {}

# openslide-python 的句柄不是线程安全的，且其底层 TIFF 缓存跨句柄共享，
# 多线程同时操作（即使是不同文件）会触发
# "tiffcache_destroy: assertion failed (tc->outstanding == 0)" 崩溃。
# 用一把全局可重入锁串行化所有 OpenSlide 操作（打开/读元数据/读块/缩略图）。
_openslide_global_lock = threading.RLock()


def _get_slide_lock(file_id):
    """历史接口：返回全局 OpenSlide 串行锁（file_id 参数仅为兼容保留）"""
    return _openslide_global_lock


_metadata_lock = threading.RLock()
# Lock short registration/deletion/finalization sections, never model inference.
# Acquire before OpenSlide/patch/metadata locks; do not await I/O while held.
_task_lifecycle_lock = threading.RLock()


def _write_json_atomic(path, value):
    """Replace complete JSON snapshots, so interruption cannot truncate a record."""
    with _metadata_lock:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temporary = f"{path}.{uuid.uuid4().hex}.tmp"
        try:
            with open(temporary, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False, indent=2)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)


def _stored_path(path):
    """Resolve portable paths and legacy host paths after moving the data volume."""
    if not path:
        return path
    parts = path.replace("\\", "/").split("/")
    if "uploaded_wsi" in parts:
        migrated = os.path.join(UPLOAD_DIR, *parts[parts.index("uploaded_wsi") + 1:])
        if os.path.exists(migrated) or not os.path.exists(path):
            return migrated
    if os.path.isabs(path):
        return path
    return os.path.abspath(os.path.join(UPLOAD_DIR, path))


def _portable_path(path):
    """Persist paths relative to the data root, without changing in-memory paths."""
    if not isinstance(path, str) or not os.path.isabs(path):
        return path
    root = os.path.abspath(UPLOAD_DIR)
    try:
        if os.path.commonpath((root, path)) == root:
            return os.path.relpath(path, root).replace(os.sep, "/")
    except ValueError:
        pass  # Windows paths on different drives do not share a common root.
    return path

# ========== 自动加载已有文件 ==========
def load_existing_files():
    """后端启动时自动扫描 uploaded_wsi 目录并加载已有文件"""
    global slide_cache, pyramid_cache
    
    if not os.path.exists(UPLOAD_DIR):
        print("⚠️ 上传目录不存在，跳过自动加载")
        return
    
    files = [name for name in os.listdir(UPLOAD_DIR)
             if os.path.isfile(os.path.join(UPLOAD_DIR, name))
             and name.lower().endswith((".tif", ".tiff", ".svs", ".ndpi", ".scn", ".mrxs", ".jpg", ".jpeg", ".png"))]
    files.sort(key=lambda name: not name.endswith("_pyramid.tif"))
    loaded_count = 0
    
    for filename in files:
        # 从文件名中提取 file_id（格式: {file_id}_{原始文件名} 或 {file_id}_pyramid.tif）
        parts = filename.split('_', 1)
        if len(parts) < 2:
            continue
        
        file_id = parts[0]
        filepath = os.path.join(UPLOAD_DIR, filename)
        
        if file_id in slide_cache:
            continue
        
        slide = None  # 每次循环重置，防止异常分支误关上一次循环的句柄
        try:
            with _openslide_global_lock:
                slide = openslide.OpenSlide(filepath)
                if openslide.__version__.startswith('4'):
                    cache = openslide.OpenSlideCache(100 * 1024 * 1024)
                    slide.set_cache(cache)
                # 先校验元数据可读再注册，避免损坏/半截文件进入缓存导致列表接口 500
                dims = slide.dimensions
            slide_cache[file_id] = slide
            pyramid_cache[file_id] = filepath
            loaded_count += 1
            prewarm_overview(file_id, slide)
            print(f"  ✅ 加载文件: {filename} (ID: {file_id}, 尺寸: {dims})")
        except Exception as e:
            print(f"  ⚠️ 跳过文件: {filename} - {e}")
            if slide is not None:
                try:
                    with _openslide_global_lock:
                        slide.close()
                except Exception:
                    pass
    
    if loaded_count > 0:
        print(f"📦 已自动加载 {loaded_count} 个已有切片文件")
    else:
        print("📦 无已有切片文件需要加载")

# FastAPI 启动事件
@app.on_event("startup")
async def startup_event():
    print("\n" + "=" * 60)
    print("🚀 后端服务启动中，正在扫描已有切片文件...")
    recover_deletions(UPLOAD_DIR)
    load_existing_files()
    load_patch_meta()
    load_batch_tasks()  # model_registry 已在模块级初始化
    load_case_store()   # 恢复病例档案（cases.json）
    load_evaluation_store()  # 恢复诊断批注（evaluations.json）
    print("=" * 60 + "\n")


@app.on_event("shutdown")
def shutdown_event():
    with _openslide_global_lock:
        for slide in slide_cache.values():
            slide.close()
        slide_cache.clear()
        overview_cache.clear()
        get_cached_tile.cache_clear()

# ========== 【优化2】瓦片缓存 + 虚拟金字塔 ==========
# 单层金字塔切片（如 CMU-1.svs）在低倍率视图下会解码整个 Level 0（上亿像素），
# 极慢且吃内存。这里为每张切片按需构建一张降采样概览图，低倍率请求直接从概览图裁剪。
VIRTUAL_OVERVIEW_WIDTH = 8192
OVERVIEW_READ_THRESHOLD = 2048   # 请求区域超过该宽度（Level 0 像素）时走概览图
overview_cache = {}              # file_id -> PIL Image | None（构建失败占位）
# A tile read can request an overview while holding the OpenSlide lock. Sharing
# the reentrant lock prevents the inverse acquisition order from deadlocking.
_overview_build_lock = _openslide_global_lock


def get_virtual_overview(file_id, slide):
    """懒构建切片的内存概览图（宽不超过 VIRTUAL_OVERVIEW_WIDTH），供低倍率视图使用"""
    if file_id in overview_cache:
        return overview_cache[file_id]
    with _overview_build_lock:
        # 双重检查：等锁期间可能已被其他线程构建完成
        if file_id in overview_cache:
            return overview_cache[file_id]
        try:
            with _get_slide_lock(file_id):
                img = slide.get_thumbnail((VIRTUAL_OVERVIEW_WIDTH, VIRTUAL_OVERVIEW_WIDTH)).convert("RGB")
        except Exception as e:
            print(f"⚠️ 生成概览缓存失败 {file_id}: {e}")
            img = None
        overview_cache[file_id] = img
        return img


def prewarm_overview(file_id, slide):
    """后台线程预构建概览图，避免用户首次低倍率浏览时等待"""
    try:
        threading.Thread(target=get_virtual_overview, args=(file_id, slide), daemon=True).start()
    except Exception:
        pass


@lru_cache(maxsize=1000)
def get_cached_tile(file_id, view_x, view_y, zoom, window_w, window_h):
    if file_id not in slide_cache:
        return None

    slide = slide_cache[file_id]

    try:
        with _get_slide_lock(file_id):
            return _read_tile_locked(file_id, slide, view_x, view_y, zoom, window_w, window_h)
    except Exception as e:
        print(f"读取瓦片失败: {e}")
        return None


def _read_tile_locked(file_id, slide, view_x, view_y, zoom, window_w, window_h):
    return _read_region_locked(file_id, slide, view_x, view_y,
                               window_w / zoom, window_h / zoom, window_w, window_h)


def _read_region_locked(file_id, slide, x, y, width, height, output_w, output_h):
    """Read exactly the requested coordinate rectangle, preserving white margins."""
    slide_w, slide_h = slide.dimensions
    if max(width, height) > OVERVIEW_READ_THRESHOLD:
        overview = get_virtual_overview(file_id, slide)
        if overview is not None:
            sx, sy = overview.width / slide_w, overview.height / slide_h
            return overview.transform(
                (output_w, output_h), Image.Transform.EXTENT,
                (x * sx, y * sy, (x + width) * sx, (y + height) * sy),
                Image.Resampling.BICUBIC, fillcolor=(255, 255, 255)
            )
    ix0, iy0 = max(0, x), max(0, y)
    ix1, iy1 = min(slide_w, x + width), min(slide_h, y + height)
    canvas = Image.new("RGB", (output_w, output_h), "white")
    if ix1 <= ix0 or iy1 <= iy0:
        return canvas
    downsample = max(width / output_w, height / output_h, 1.0)
    level = slide.get_best_level_for_downsample(downsample)
    scale = slide.level_downsamples[level]
    read_w = max(1, math.ceil((ix1 - ix0) / scale))
    read_h = max(1, math.ceil((iy1 - iy0) / scale))
    patch = slide.read_region((int(ix0), int(iy0)), level, (read_w, read_h)).convert("RGB")
    dx0, dy0 = round((ix0 - x) * output_w / width), round((iy0 - y) * output_h / height)
    dx1, dy1 = round((ix1 - x) * output_w / width), round((iy1 - y) * output_h / height)
    patch = patch.resize((max(1, dx1 - dx0), max(1, dy1 - dy0)), Image.Resampling.LANCZOS)
    canvas.paste(patch, (dx0, dy0))
    return canvas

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
        try:
            dims = list(slide.dimensions)
            level_count = slide.level_count
        except Exception as e:
            print(f"⚠️ 切片 {file_id} 元数据读取失败，已跳过: {e}")
            continue
        filepath = pyramid_cache.get(file_id, "")
        filename = os.path.basename(filepath) if filepath else file_id
        slides.append({
            "file_id": file_id,
            "filename": filename,
            "dimensions": dims,
            "level_count": level_count
        })
    return {"slides": slides, "total": len(slides)}

def _assert_slide_idle(file_id):
    cropping = any(job.get("file_id") == file_id and job.get("status") in ("pending", "running")
                   for job in crop_jobs.values())
    staining = any(task.get("file_id") == file_id and task.get("status") in ("pending", "running")
                   for task in task_queue.values())
    batching = any(task.get("status") in ("pending", "running") and
                   any(patch_store.get(pid, {}).get("file_id") == file_id for pid in task.get("patch_ids", []))
                   for task in batch_task_store.values())
    if cropping or staining or batching:
        raise HTTPException(status_code=409, detail="该切片仍有处理中的任务，请完成后再操作")


def _invalidate_task_images(task_id):
    for key in list(_stained_img_cache):
        if key[0] == task_id:
            _stained_img_cache.pop(key, None)
    for key in list(assembled_overview_cache):
        if key[0] == task_id:
            assembled_overview_cache.pop(key, None)


def _delete_with_rollback(paths, snapshots):
    """Persist all affected records and stage pixels before committing deletion."""
    transaction = DeletionTransaction(UPLOAD_DIR)
    try:
        for path, writer in snapshots:
            transaction.snapshot(path, writer)
        # Parents first: a whole slide/task directory need only be moved once.
        for path in sorted({os.path.abspath(p) for p in paths if p}, key=len):
            transaction.remove(path)
        transaction.commit()
    except Exception as exc:
        detail = "删除失败：文件或关联记录无法保存，已恢复原有数据，请检查磁盘空间和目录权限后重试"
        try:
            transaction.rollback()
        except OSError as rollback_error:
            detail = "删除失败；部分数据未能回滚，恢复日志和备份已保留，请修复磁盘权限后重启服务恢复"
            print(f"⚠️ 删除回滚失败 ({transaction.directory}): {rollback_error}")
        raise HTTPException(status_code=500, detail=detail) from exc
    try:
        transaction.cleanup()
    except OSError as exc:
        # Logical deletion is committed. The journal retries cleanup at startup.
        print(f"⚠️ 删除已提交，暂存文件将在下次启动清理 ({transaction.directory}): {exc}")


def _remove_patch_records(patch_ids, *, file_id=None):
    """Delete patches, or a complete slide, as one reversible operation."""
    patch_ids = set(patch_ids)
    paths, snapshots, updated_tasks = [], [], {}
    for pid in patch_ids:
        info = patch_store.get(pid, {})
        paths.extend(info.get(key) for key in ("image_path", "thumb_path"))
    for task_id, task in list(batch_task_store.items()):
        if not patch_ids.intersection(task.get("patch_ids", [])):
            continue
        updated = deepcopy(task)
        updated["patch_ids"] = [pid for pid in task["patch_ids"] if pid not in patch_ids]
        for pid in patch_ids:
            for result in updated.get("results", {}).pop(pid, {}).values():
                paths.append(result.get("stained_image_path"))
        if updated["patch_ids"]:
            _recount_batch_task(updated)
            snapshots.append((os.path.join(UPLOAD_DIR, "stained", task_id, "task.json"),
                              lambda task=updated: save_batch_task(task)))
            updated_tasks[task_id] = updated
        else:
            paths.append(os.path.join(UPLOAD_DIR, "stained", task_id))
            updated_tasks[task_id] = None

    file_ids = {patch_store[pid]["file_id"] for pid in patch_ids if pid in patch_store}
    for fid in file_ids - {file_id}:
        remaining = [{**info, **{key: _portable_path(info.get(key)) for key in ("image_path", "thumb_path")}}
                     for pid, info in patch_store.items() if info["file_id"] == fid and pid not in patch_ids]
        path = os.path.join(UPLOAD_DIR, fid, "patches", "meta.json")
        snapshots.append((path, lambda path=path, value=remaining: _write_json_atomic(path, value)))
    evaluations = {eid: value for eid, value in evaluation_store.items()
                   if value.get("patch_id") not in patch_ids}
    if evaluations != evaluation_store:
        snapshots.append((EVAL_STORE_PATH, lambda: _write_json_atomic(EVAL_STORE_PATH, evaluations)))

    cases = deepcopy(case_store)
    single_tasks = []
    removed = []
    if file_id is not None:
        for name in os.listdir(UPLOAD_DIR):
            path = os.path.join(UPLOAD_DIR, name)
            if name.startswith(file_id + "_") and os.path.isfile(path):
                removed.append(path)
        patch_dir = os.path.join(UPLOAD_DIR, file_id)
        if os.path.isdir(patch_dir):
            removed.append(patch_dir)
        paths.extend(removed)
        for task_id, task in task_queue.items():
            if task.get("file_id") == file_id:
                single_tasks.append(task_id)
                paths.append(task_results.get(task_id))
        for case in cases.values():
            if file_id in case.get("slides", []):
                case["slides"] = [sid for sid in case["slides"] if sid != file_id]
                case["updated_at"] = time.time()
        if cases != case_store:
            snapshots.append((CASE_STORE_PATH, lambda: _write_json_atomic(CASE_STORE_PATH, cases)))

    _delete_with_rollback(paths, snapshots)
    with patch_store_lock:
        for pid in patch_ids:
            patch_store.pop(pid, None)
    for task_id, updated in updated_tasks.items():
        _invalidate_task_images(task_id)
        if updated is None:
            batch_task_store.pop(task_id, None)
        else:
            batch_task_store[task_id].clear()
            batch_task_store[task_id].update(updated)
    evaluation_store.clear()
    evaluation_store.update(evaluations)
    if file_id is not None:
        case_store.clear()
        case_store.update(cases)
        for task_id in single_tasks:
            task_results.pop(task_id, None)
            task_queue.pop(task_id, None)
    return removed


@app.post("/api/reload")
async def reload_slides():
    with _task_lifecycle_lock:
        for file_id in list(slide_cache):
            _assert_slide_idle(file_id)
        with _openslide_global_lock:
            for slide in slide_cache.values():
                slide.close()
            slide_cache.clear()
            pyramid_cache.clear()
            overview_cache.clear()
            get_cached_tile.cache_clear()
            load_existing_files()
        return {"status": "success", "loaded": len(slide_cache)}


@app.delete("/api/slide/{file_id}")
async def delete_slide(file_id: str):
    with _task_lifecycle_lock:
        if file_id not in slide_cache:
            raise HTTPException(status_code=404, detail="切片不存在")
        _assert_slide_idle(file_id)
        with _openslide_global_lock:
            # Serialize file moves with OpenSlide reads. On Unix an open slide can
            # be renamed; Windows requires closing it and reopening after rollback.
            slide = slide_cache[file_id]
            path = pyramid_cache.get(file_id)
            if os.name == "nt":
                slide.close()
            try:
                removed = _remove_patch_records(
                    [pid for pid, info in patch_store.items() if info["file_id"] == file_id], file_id=file_id)
            except BaseException:
                if os.name == "nt" and path:
                    slide_cache[file_id] = openslide.OpenSlide(path)
                raise
            slide_cache.pop(file_id)
            if os.name != "nt":
                slide.close()
            pyramid_cache.pop(file_id, None)
            overview_cache.pop(file_id, None)
            get_cached_tile.cache_clear()
        return {"status": "success", "removed": removed}


def _close_upload_slide(slide):
    if slide is not None:
        try:
            with _openslide_global_lock:
                slide.close()
        except Exception as error:
            print(f"⚠️ 关闭未完成上传的切片失败: {error}")


async def _convert_upload_before_cleanup(original_path, pyramid_path):
    # Cancelling to_thread only cancels its awaiter; libvips keeps writing. Keep
    # the worker alive and wait for it before the upload's finally removes files.
    conversion = asyncio.create_task(asyncio.to_thread(convert_to_pyramid, original_path, pyramid_path))
    try:
        await asyncio.shield(conversion)
    except asyncio.CancelledError:
        while not conversion.done():
            try:
                await asyncio.shield(conversion)
            except asyncio.CancelledError:
                continue  # A second cancellation must not race file cleanup either.
            except Exception:
                break
        if not conversion.cancelled():
            conversion.exception()  # Retrieve a worker failure but preserve cancellation.
        raise


@app.post("/api/upload")
async def upload_wsi(file: UploadFile = File(...)):
    filename = os.path.basename((file.filename or "").replace("\\", "/"))
    if not filename.lower().endswith((".tif", ".tiff", ".svs", ".ndpi", ".scn", ".mrxs", ".jpg", ".jpeg", ".png")):
        raise HTTPException(status_code=400, detail="仅支持 .tif/.tiff/.svs/.ndpi/.scn/.mrxs/.jpg/.jpeg/.png 格式")

    file_id = str(uuid.uuid4())[:8]
    original_path = os.path.join(UPLOAD_DIR, f"{file_id}_{filename}")
    pyramid_path = None
    slide = None
    succeeded = False
    phase = "处理"
    try:
        # Include streaming failures/cancellation in the same cleanup lifecycle.
        # 分块写入，避免大 WSI（数 GB）整体读入内存。
        with open(original_path, "wb") as stream:
            while chunk := await file.read(1024 * 1024):
                stream.write(chunk)

        active_path = original_path
        try:
            with _openslide_global_lock:
                slide = openslide.OpenSlide(active_path)
                if openslide.__version__.startswith('4'):
                    slide.set_cache(openslide.OpenSlideCache(100 * 1024 * 1024))
                # 校验元数据可读后才能注册，避免损坏文件导致列表接口 500。
                dims = slide.dimensions
                level_count = slide.level_count
        except openslide.OpenSlideError:
            _close_upload_slide(slide)
            slide = None
            if convert_to_pyramid is None:
                raise HTTPException(status_code=500, detail="pyvips未正确安装，无法转换普通TIFF文件")
            phase = "转换"
            pyramid_path = os.path.join(UPLOAD_DIR, f"{file_id}_pyramid.tif")
            await _convert_upload_before_cleanup(original_path, pyramid_path)
            active_path = pyramid_path
            with _openslide_global_lock:
                slide = openslide.OpenSlide(active_path)
                if openslide.__version__.startswith('4'):
                    slide.set_cache(openslide.OpenSlideCache(100 * 1024 * 1024))
                dims = slide.dimensions
                level_count = slide.level_count

        slide_cache[file_id] = slide
        pyramid_cache[file_id] = active_path
        prewarm_overview(file_id, slide)
        succeeded = True
        return {
            "file_id": file_id,
            "filename": filename,
            "dimensions": dims,
            "level_count": level_count,
        }
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"{phase}失败：{error}") from error
    finally:
        if not succeeded:
            slide_cache.pop(file_id, None)
            pyramid_cache.pop(file_id, None)
            overview_cache.pop(file_id, None)
            # Close before unlinking: on Windows an open handle prevents removal.
            _close_upload_slide(slide)
            for path in (original_path, pyramid_path):
                if path is None:
                    continue
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
                except OSError as error:
                    print(f"⚠️ 清理未完成的上传文件失败 {path}: {error}")

@app.get("/api/slides/{file_id}/download")
async def download_slide(file_id: str):
    path = pyramid_cache.get(file_id)
    if not path or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="切片文件不存在")
    candidates = [name for name in os.listdir(UPLOAD_DIR)
                  if name.startswith(file_id + "_") and not name.endswith("_pyramid.tif")
                  and os.path.isfile(os.path.join(UPLOAD_DIR, name))]
    if candidates:
        path = os.path.join(UPLOAD_DIR, sorted(candidates)[0])
    from fastapi.responses import FileResponse
    filename = os.path.basename(path)
    return FileResponse(path, filename=filename.split("_", 1)[-1])


@app.get("/api/overview")
def get_overview(file_id: str = Query(...)):
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    slide = slide_cache[file_id]
    # 优先复用内存概览缓存；缓存未就绪时直接生成 600px 缩略图（不触发 8192 大图构建）
    overview_img = overview_cache.get(file_id)
    if overview_img is not None:
        overview_img = overview_img.copy()
        overview_img.thumbnail((600, 600), Image.LANCZOS)
    else:
        with _get_slide_lock(file_id):
            overview_img = slide.get_thumbnail((600, 600))
    return StreamingResponse(pil2bytes(overview_img, "JPEG", 85), media_type="image/jpeg")

@app.get("/api/slide-block")
def get_slide_block(
    file_id: str = Query(...),
    view_x: float = Query(..., allow_inf_nan=False),
    view_y: float = Query(..., allow_inf_nan=False),
    zoom: float = Query(..., ge=0.0001, le=10),
    window_w: int = Query(..., ge=1, le=4096),
    window_h: int = Query(..., ge=1, le=4096)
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
# AI 虚拟染色系统 - USIGAN / 模拟染色 + 任务队列 + ROI 裁切
# ============================================================
import numpy as np
from fastapi import Body
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
import asyncio
from backend.usigan import MODEL_ID as USIGAN_MODEL_ID, USIGANUnavailable, usigan_service

# ---------- 全局状态 ----------
task_queue = {}       # task_id -> task info
task_results = {}     # task_id -> result image path
_task_state_lock = threading.RLock()
model_registry = {}   # model_id -> model config

# ---------- 染色方向定义 ----------
STAIN_DIRECTIONS = [
    {"id": "CK", "name": "CK 免疫组化（H&E → CK）", "description": "USIGAN 将 H&E 图像转换为 CK（细胞角蛋白）虚拟免疫组化图像"},
    {"id": "HE", "name": "HE 染色", "description": "苏木精-伊红染色，细胞核蓝紫色，胞质粉红色"},
    {"id": "Ki67", "name": "Ki-67 染色", "description": "细胞增殖标记，核棕褐色染色"},
    {"id": "PAS", "name": "PAS 染色", "description": "过碘酸-希夫染色，糖原紫红色"},
    {"id": "Masson", "name": "Masson 染色", "description": "三色染色，胶原蓝色，肌纤维红色"},
    {"id": "IHC", "name": "IHC 免疫组化", "description": "免疫组织化学染色，DAB 棕褐色核"},
]

# ---------- 模型库 ----------
def init_model_registry():
    """注册本地 USIGAN 和内置模拟模型，加载状态由模型 API 检查。"""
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
            "id": USIGAN_MODEL_ID,
            "name": "USIGAN H&E → CK",
            "category": "真实模型",
            "status": "离线",
            "is_mock": False,
            "version": "he2ck_40ep_single",
            "description": "本地 USIGAN 生成器推理：输入 H&E，输出 CK；按训练配置缩放至 512×512 后恢复输出尺寸",
            "supported_stains": ["CK"],
            "input_stain": "HE",
            "input_size": [512, 512],
            "params": {}
        }
    ]
    for m in models:
        model_registry[m["id"]] = m

init_model_registry()


def validate_stain_model(model_id: str, stain_direction: str):
    model = model_registry.get(model_id)
    if model is None:
        raise HTTPException(status_code=404, detail=f"模型不存在: {model_id}")
    if stain_direction not in model.get("supported_stains", []):
        raise HTTPException(status_code=400, detail=f"{model['name']} 不支持染色方向 {stain_direction}")
    if not model.get("is_mock", False):
        if model_id != USIGAN_MODEL_ID:
            raise HTTPException(status_code=503, detail=f"模型尚未接入: {model_id}")
        try:
            usigan_service.ensure_loaded()
        except USIGANUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return model


def apply_stain(img: Image.Image, model_id: str, stain_direction: str, params: dict) -> Image.Image:
    """所有染色入口共用真实/模拟推理分发，失败时不返回原图冒充结果。"""
    model = validate_stain_model(model_id, stain_direction)
    if model["is_mock"]:
        return apply_mock_stain(img, stain_direction, params)
    try:
        return usigan_service.predict(img)
    except USIGANUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

def _clip_roi(slide, x, y, width, height):
    """Intersect the original rectangle; never shift an off-slide selection."""
    with _openslide_global_lock:
        slide_w, slide_h = slide.dimensions
    left, top = max(0, x), max(0, y)
    right, bottom = min(slide_w, x + width), min(slide_h, y + height)
    if width <= 0 or height <= 0 or right <= left or bottom <= top:
        raise HTTPException(status_code=400, detail="裁切区域必须与切片相交且宽高大于零")
    return {"x": left, "y": top, "w": right - left, "h": bottom - top}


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
def list_models():
    """获取所有可用模型列表"""
    model_registry[USIGAN_MODEL_ID].update(usigan_service.describe())
    return {
        "models": list(model_registry.values()),
        "total": len(model_registry)
    }


@app.get("/api/models/{model_id}")
def get_model(model_id: str):
    """获取单个模型详情"""
    if model_id not in model_registry:
        raise HTTPException(status_code=404, detail="模型不存在")
    if model_id == USIGAN_MODEL_ID:
        model_registry[model_id].update(usigan_service.describe())
    return model_registry[model_id]


# ---------- 【核心新增】实时 WSI 染色块 API ----------
@app.get("/api/stain/block")
def get_stained_block(
    file_id: str = Query(...),
    model_id: str = Query(...),
    stain_direction: str = Query(...),
    view_x: float = Query(..., allow_inf_nan=False),
    view_y: float = Query(..., allow_inf_nan=False),
    zoom: float = Query(..., ge=0.0001, le=10),
    window_w: int = Query(..., ge=1, le=4096),
    window_h: int = Query(..., ge=1, le=4096),
    stain_intensity: float = Query(0.7),
    contrast: float = Query(1.2),
    saturation: float = Query(1.1),
):
    """实时对 WSI 指定区域进行模型推理，返回染色后的 JPEG
    
    工作流程：
    1. 先按标准 OpenSlide 逻辑读出指定区域的图像块
    2. 根据 model_id 调用真实 USIGAN 或模拟染色
    3. 返回染色后的 JPEG 给前端渲染
    """
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    validate_stain_model(model_id, stain_direction)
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
    
    # 3. 模型推理
    stained = apply_stain(patch, model_id, stain_direction, stain_params)
    
    # 4. 返回 JPEG
    return StreamingResponse(pil2bytes(stained, "JPEG", 90), media_type="image/jpeg")


# ---------- ROI 裁切 API ----------
@app.post("/api/roi/crop")
async def crop_roi(
    file_id: str = Body(...),
    roi_x: int = Body(...),
    roi_y: int = Body(...),
    roi_w: int = Body(..., gt=0),
    roi_h: int = Body(..., gt=0),
    output_w: int = Body(512, ge=1, le=4096),
    output_h: int = Body(512, ge=1, le=4096)
):
    """从 WSI 中裁切 ROI 区域"""
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")
    
    slide = slide_cache[file_id]
    slide_w, slide_h = slide.dimensions
    
    # 边界检查
    clipped = _clip_roi(slide, roi_x, roi_y, roi_w, roi_h)
    roi_x, roi_y, roi_w, roi_h = (clipped[key] for key in ("x", "y", "w", "h"))
    
    with _get_slide_lock(file_id):
        patch = _read_region_locked(file_id, slide, roi_x, roi_y, roi_w, roi_h, output_w, output_h)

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
            "content_box": [0, 0, output_w, output_h],
            "image_path": roi_path,
            "thumb_path": thumb_path,
            "thumb_url": f"/api/patches/{patch_id}/thumb"
        }
    save_patch_meta(file_id, required=True)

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
async def get_roi_image(file_id: str = Query(...), roi_id: str = Query(..., pattern=r"^[A-Za-z0-9_-]+$")):
    """获取裁切后的 ROI 图片"""
    roi_path = os.path.join(UPLOAD_DIR, "rois", f"{roi_id}.png")
    if not os.path.exists(roi_path):
        raise HTTPException(status_code=404, detail="ROI 不存在")
    from fastapi.responses import FileResponse
    return FileResponse(roi_path, media_type="image/png")


@app.get("/api/patch/stain")
def stain_patch(
    file_id: str = Query(...),
    roi_id: str = Query(..., pattern=r"^[A-Za-z0-9_-]+$"),
    model_id: str = Query(...),
    stain_direction: str = Query(...),
    stain_intensity: float = Query(0.7),
    contrast: float = Query(1.2),
    saturation: float = Query(1.1),
):
    """对 Patch (ROI) 图片进行染色并返回 JPEG
    
    工作流程：
    1. 直接读取裁切好的 ROI PNG 文件
    2. 根据 model_id 调用真实 USIGAN 或模拟染色
    3. 返回染色后的 JPEG
    """
    roi_path = os.path.join(UPLOAD_DIR, "rois", f"{roi_id}.png")
    if not os.path.exists(roi_path):
        raise HTTPException(status_code=404, detail="ROI 不存在")
    validate_stain_model(model_id, stain_direction)
    
    # 读取 Patch 图片
    patch = Image.open(roi_path).convert("RGB")
    
    # 染色参数
    stain_params = {
        "stain_intensity": stain_intensity,
        "contrast": contrast,
        "saturation": saturation,
    }
    
    stained = apply_stain(patch, model_id, stain_direction, stain_params)
    
    # 转 JPEG 返回
    buf = io.BytesIO()
    stained.save(buf, format="JPEG", quality=92)
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/jpeg")



# ---------- AI 染色任务 API ----------
class StainTaskRequest(BaseModel):
    file_id: str
    model_id: str
    stain_direction: Optional[str] = None           # 不传时采用所选模型的第一个支持方向
    roi_coords: Optional[Dict[str, int]] = None   # {x, y, w, h} 可选，不传则处理全图
    params: Optional[Dict[str, Any]] = None
    output_size: Optional[List[int]] = [512, 512]


@app.post("/api/stain/task")
def create_stain_task(req: StainTaskRequest):
    """创建 AI 染色任务（异步）"""
    model_id = req.model_id
    if model_id not in model_registry:
        raise HTTPException(status_code=404, detail="模型不存在")

    stain_direction = req.stain_direction or model_registry[model_id]["supported_stains"][0]
    model = validate_stain_model(model_id, stain_direction)
    with _task_lifecycle_lock:
        if req.file_id not in slide_cache:
            raise HTTPException(status_code=404, detail="切片不存在")
        if req.output_size is not None and (
            len(req.output_size) != 2 or any(size < 1 or size > 4096 for size in req.output_size)
        ):
            raise HTTPException(status_code=400, detail="output_size 必须是两个 1～4096 的尺寸")
        if req.roi_coords is not None:
            roi = req.roi_coords
            req.roi_coords = _clip_roi(slide_cache[req.file_id], roi.get("x", 0), roi.get("y", 0),
                                       roi.get("w", 512), roi.get("h", 512))
        task_id = str(uuid.uuid4())[:8]

        task_queue[task_id] = {
            "task_id": task_id,
            "file_id": req.file_id,
            "model_id": model_id,
            "model_name": model["name"],
            "is_mock": model.get("is_mock", True),
            "stain_direction": stain_direction,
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
    
        # 后台线程执行任务（避免 CPU 密集操作阻塞事件循环）
        threading.Thread(target=_execute_stain_task, args=(task_id,), daemon=True).start()

        return {
            "task_id": task_id,
            "status": "pending",
            "message": "任务已创建，处理中..."
        }


def _execute_stain_task(task_id: str):
    """后台线程执行染色任务"""
    task = task_queue.get(task_id)
    if not task or task.get("status") == "cancelled":
        return
    
    task["status"] = "running"
    task["started_at"] = time.time()
    
    try:
        file_id = task["file_id"]
        if file_id not in slide_cache:
            raise Exception("切片不存在")
        
        slide = slide_cache[file_id]
        slide_w, slide_h = slide.dimensions
        
        # 确定读取区域（Level 0 坐标与尺寸）
        roi = task["roi_coords"]
        output_w, output_h = task["output_size"]

        if roi:
            read_x = max(0, min(slide_w - 1, roi.get("x", 0)))
            read_y = max(0, min(slide_h - 1, roi.get("y", 0)))
            read_w = max(1, min(roi.get("w", 512), slide_w - read_x))
            read_h = max(1, min(roi.get("h", 512), slide_h - read_y))
        else:
            # 全图缩略处理：目标是覆盖整张切片，而不是只读 Level 0 的左上角
            read_x, read_y = 0, 0
            read_w, read_h = slide_w, slide_h

        task["progress"] = 30

        with _get_slide_lock(file_id):
            patch = _read_region_locked(file_id, slide, read_x, read_y, read_w, read_h, output_w, output_h)
        if task.get("status") == "cancelled":
            return

        task["progress"] = 60

        # 执行所选模型推理
        model_id = task["model_id"]
        params = task["params"] or {}
        stain_direction = task.get("stain_direction") or "HE"

        stained = apply_stain(patch, model_id, stain_direction, params)

        with _task_state_lock:
            if task.get("status") == "cancelled":
                return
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
        if task.get("status") == "cancelled":
            return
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
    with _task_state_lock:
        task = task_queue[task_id]
        task["status"] = "cancelled"
        task["completed_at"] = time.time()
        task.pop("result_url", None)
        result_path = task_results.pop(task_id, None)
        if result_path and os.path.isfile(result_path):
            os.remove(result_path)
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
        try:
            dims = list(slide.dimensions)
            level_count = slide.level_count
        except Exception as e:
            print(f"⚠️ 切片 {file_id} 元数据读取失败，已跳过: {e}")
            continue
        filepath = pyramid_cache.get(file_id, "")
        filename = os.path.basename(filepath) if filepath else file_id
        file_size = os.path.getsize(filepath) if filepath and os.path.exists(filepath) else 0

        # 统计该文件关联的任务数
        related_tasks = sum(1 for t in task_queue.values() if t["file_id"] == file_id)
        related_tasks += sum(1 for task in batch_task_store.values()
                             if any(patch_store.get(pid, {}).get("file_id") == file_id
                                    for pid in task.get("patch_ids", [])))

        slides.append({
            "file_id": file_id,
            "filename": filename,
            "dimensions": dims,
            "level_count": level_count,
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


def save_patch_meta(file_id: str, *, required=False):
    """将指定 slide 的 patch 元数据持久化到 meta.json（后端重启后可恢复）"""
    try:
        with patch_store_lock:
            meta = [{**p, **{key: _portable_path(p.get(key)) for key in ("image_path", "thumb_path")}}
                    for p in patch_store.values() if p["file_id"] == file_id]
        meta_dir = os.path.join(UPLOAD_DIR, file_id, "patches")
        os.makedirs(meta_dir, exist_ok=True)
        meta_path = os.path.join(meta_dir, "meta.json")
        _write_json_atomic(meta_path, meta)
    except Exception as e:
        print(f"⚠️ 保存 patch 元数据失败 ({file_id}): {e}")
        if required:
            raise HTTPException(
                status_code=500,
                detail=f"裁切图片已生成，但 Patch 元数据保存失败，请检查磁盘空间或写入权限后重试：{e}",
            ) from e


def _ensure_patch_thumbnail(info):
    """Rebuild a disposable thumbnail without losing the original patch record."""
    thumb_path = info.get("thumb_path")
    if isinstance(thumb_path, str) and os.path.isfile(thumb_path):
        return thumb_path
    image_path = info.get("image_path")
    if not isinstance(image_path, str) or not os.path.isfile(image_path):
        raise FileNotFoundError("Patch 原图不存在，无法生成缩略图")

    thumb_dir = os.path.join(UPLOAD_DIR, info["file_id"], "patches", "thumbs")
    os.makedirs(thumb_dir, exist_ok=True)
    thumb_path = os.path.join(thumb_dir, f"{info['patch_id']}_thumb.jpg")
    if not os.path.isfile(thumb_path):
        temporary = f"{thumb_path}.{uuid.uuid4().hex}.tmp"
        try:
            with Image.open(image_path) as source:
                thumb = source.convert("RGB")
                thumb.thumbnail((256, 256), Image.Resampling.LANCZOS)
                thumb.save(temporary, "JPEG", quality=85)
            os.replace(temporary, thumb_path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
    info["thumb_path"] = thumb_path
    info["thumb_url"] = f"/api/patches/{info['patch_id']}/thumb"
    return thumb_path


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
            if not isinstance(patches, list):
                raise ValueError("Patch 元数据必须是列表")
        except Exception as e:
            print(f"⚠️ 加载 patch 元数据失败 ({entry}): {e}")
            continue
        for index, p in enumerate(patches):
            try:
                if not isinstance(p, dict):
                    raise ValueError("Patch 记录必须是对象")
                patch_id = p.get("patch_id")
                if (not isinstance(patch_id, str) or not patch_id
                        or patch_id in (".", "..") or "/" in patch_id or "\\" in patch_id
                        or p.get("file_id") != entry):
                    raise ValueError("Patch 标识或所属切片无效")
                for key in ("image_path", "thumb_path"):
                    value = p.get(key)
                    p[key] = _stored_path(value) if isinstance(value, str) else None
                if not p["image_path"] or not os.path.isfile(p["image_path"]):
                    continue
                # 缩略图是可重建的派生文件，丢失或生成失败不应隐藏原图。
                try:
                    _ensure_patch_thumbnail(p)
                except Exception as e:
                    print(f"⚠️ 重建 Patch 缩略图失败 ({patch_id}): {e}")
                patch_store[patch_id] = p
                count += 1
            except Exception as e:
                print(f"⚠️ 跳过无效 Patch 记录 ({entry}, #{index}): {e}")
    if count > 0:
        print(f"📦 已从磁盘恢复 {count} 个 Patch 元数据")


def save_batch_task(task: dict):
    """将批量染色任务元数据持久化到结果目录（后端重启后可恢复）"""
    result_dir = os.path.join(UPLOAD_DIR, "stained", task["task_id"])
    os.makedirs(result_dir, exist_ok=True)
    snapshot = deepcopy(task)
    for models in snapshot.get("results", {}).values():
        for result in models.values():
            if "stained_image_path" in result:
                result["stained_image_path"] = _portable_path(result["stained_image_path"])
    _write_json_atomic(os.path.join(result_dir, "task.json"), snapshot)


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
                    # 补全未记录的组合为失败，让"重试失败"能接上中断点
                    task.setdefault("results", {})
                    for pid in task.get("patch_ids", []):
                        task["results"].setdefault(pid, {})
                        for mid in task.get("model_ids", []):
                            result = task["results"][pid].get(mid, {})
                            if result.get("status") in (None, "pending", "running"):
                                task["results"][pid][mid] = {
                                    "status": "failed", "error": "任务被中断，可通过重试恢复"
                                }
                for models in task.get("results", {}).values():
                    for result in models.values():
                        if result.get("stained_image_path"):
                            result["stained_image_path"] = _stored_path(result["stained_image_path"])
                            if result.get("status") == "done" and not os.path.isfile(result["stained_image_path"]):
                                result.update(status="failed", error="结果图片丢失，可重试")
                _recount_batch_task(task)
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

            common_stains = set.intersection(*(set(model_registry[mid]["supported_stains"]) for mid in model_ids))
            # The model uniquely identifies CK, but a multi-direction mock result
            # cannot reveal its original stain. Never invent historical metadata.
            recovered_stain = next(iter(common_stains)) if len(common_stains) == 1 else "unknown"
            batch_task_store[entry] = {
                "task_id": entry,
                "patch_ids": patch_ids,
                "model_ids": model_ids,
                "stain_direction": recovered_stain,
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
            task = batch_task_store[entry]
            for pid in patch_ids:
                for mid in model_ids:
                    task["results"].setdefault(pid, {}).setdefault(mid, {"status": "failed", "error": "结果图片丢失，可重试"})
            _recount_batch_task(task)
            restored += 1
        except Exception as e:
            print(f"⚠️ 重建孤儿任务失败 ({entry}): {e}")

    if restored > 0:
        print(f"🧪 已从磁盘恢复 {restored} 个批量染色任务")


# ---------- Patch 裁切 API ----------

# Bound the number of positions/futures/files in a single crop request, including
# requests with valid but nearly equal patch size and overlap (a one-pixel step).
MAX_CROP_PATCHES = 100_000


def _validate_crop_patch_count(total):
    if total > MAX_CROP_PATCHES:
        raise HTTPException(
            status_code=400,
            detail=(f"预计生成 {total} 个 Patch，超过单次上限 {MAX_CROP_PATCHES}。"
                    "请增大 Patch 尺寸、减小重叠区域或缩小裁切区域后重试。"),
        )


class CropGridRequest(BaseModel):
    output_size: int = Field(1024, ge=1, le=4096)
    overlap: int = Field(128, ge=0)
    region: Optional[Dict[str, int]] = None      # {x, y, w, h} or None for entire WSI
    skip_background: bool = True                 # 跳过空白背景 patch（绝大多数 WSI 大部分面积是白的）
    save_format: str = "jpeg"                    # "jpeg"（快、省磁盘，推荐）或 "png"
    num_workers: int = Field(0, ge=0, le=8)                         # 并行线程数，0 = 自动（CPU 核数，最多 8）


def _is_background(img: Image.Image, sample_size: int = 128,
                   white_mean: float = 225.0, std_thresh: float = 18.0) -> bool:
    """快速判断一块 patch 是否为空白背景（近白且无纹理，或近黑且无纹理）"""
    small = img.convert("L").resize((sample_size, sample_size), Image.BILINEAR)
    arr = np.array(small, dtype=np.float32)
    mean = float(arr.mean())
    std = float(arr.std())
    return (mean > white_mean and std < std_thresh) or (mean < 10.0 and std < 5.0)


def _run_grid_crop(file_id: str, req: CropGridRequest, job_id: str):
    """在后台线程中执行网格裁切（多线程并行读取 + 跳过空白背景）"""
    try:
        slide = slide_cache[file_id]
        slide_w, slide_h = slide.dimensions
        filepath = pyramid_cache.get(file_id)

        if req.region:
            region = _clip_roi(slide, req.region.get("x", 0), req.region.get("y", 0),
                               req.region.get("w", slide_w), req.region.get("h", slide_h))
            start_x, start_y = region["x"], region["y"]
            end_x, end_y = start_x + region["w"], start_y + region["h"]
        else:
            start_x, start_y = 0, 0
            end_x, end_y = slide_w, slide_h

        output_size = req.output_size
        overlap = req.overlap
        step = output_size - overlap
        if step <= 0:
            raise HTTPException(status_code=400, detail="overlap 必须小于 output_size")
        _validate_crop_patch_count(
            ((end_x - start_x + step - 1) // step)
            * ((end_y - start_y + step - 1) // step)
        )
        save_jpeg = req.save_format != "png"
        ext = "jpg" if save_jpeg else "png"

        patch_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "grid")
        thumb_dir = os.path.join(UPLOAD_DIR, file_id, "patches", "thumbs")
        os.makedirs(patch_dir, exist_ok=True)
        os.makedirs(thumb_dir, exist_ok=True)

        # 枚举所有网格位置（编号确定，与执行顺序无关）
        positions = []
        y = start_y
        while y < end_y:
            x = start_x
            while x < end_x:
                read_w = min(output_size, end_x - x)
                read_h = min(output_size, end_y - y)
                positions.append((x, y, read_w, read_h))
                x += step
            y += step

        if not positions:
            crop_jobs[job_id]["status"] = "completed"
            crop_jobs[job_id]["total_patches"] = 0
            crop_jobs[job_id]["skipped_count"] = 0
            return

        num_workers = req.num_workers if req.num_workers and req.num_workers > 0 else min(8, max(1, (os.cpu_count() or 4)))
        saved = 0
        skipped = 0
        processed = 0
        first_error = ""

        def process(idx: int, pos: tuple):
            x, y, read_w, read_h = pos
            try:
                with _get_slide_lock(file_id):
                    patch = slide.read_region((x, y), 0, (read_w, read_h)).convert("RGB")

                if req.skip_background and _is_background(patch):
                    return "skipped", ""

                patch_id = f"{file_id}_grid_{job_id}_{idx}"
                patch_path = os.path.join(patch_dir, f"{patch_id}.{ext}")
                thumb_path = os.path.join(thumb_dir, f"{patch_id}_thumb.jpg")

                if save_jpeg:
                    patch.save(patch_path, "JPEG", quality=92)
                else:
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
                        "content_box": [0, 0, read_w, read_h],
                        "image_path": patch_path,
                        "thumb_path": thumb_path,
                        "thumb_url": f"/api/patches/{patch_id}/thumb"
                    }
                return "saved", ""
            except Exception as e:
                print(f"裁切失败 at ({x}, {y}): {e}")
                return "failed", f"({x}, {y}): {e}"

        with ThreadPoolExecutor(max_workers=num_workers) as pool:
            for result, error in pool.map(process, range(len(positions)), positions):
                processed += 1
                if result == "saved":
                    saved += 1
                elif result == "skipped":
                    skipped += 1
                elif not first_error:
                    first_error = error
                crop_jobs[job_id]["progress"] = processed
                crop_jobs[job_id]["skipped_count"] = skipped

        failed = processed - saved - skipped
        crop_jobs[job_id]["failed_count"] = failed
        crop_jobs[job_id]["total_patches"] = saved
        crop_jobs[job_id]["skipped_count"] = skipped
        crop_jobs[job_id]["progress"] = processed
        # 只有元数据也成功保存，才能报告整个裁切工作完成。
        save_patch_meta(file_id, required=True)
        crop_jobs[job_id]["status"] = "failed" if failed and not saved else "completed"
        crop_jobs[job_id]["message"] = (
            f"已生成 {saved} 个 Patch，{failed} 个位置裁切失败；首个错误：{first_error}"
            if failed else ""
        )
        indicator = "❌" if failed and not saved else "⚠️" if failed else "✅"
        print(f"{indicator} 网格裁切结束: {file_id} job={job_id} 共 {saved} 个 patch"
              f"（跳过空白 {skipped} 个，失败 {failed} 个，并行线程 {num_workers}）")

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
        region = _clip_roi(slide, req.region.get("x", 0), req.region.get("y", 0),
                           req.region.get("w", slide_w), req.region.get("h", slide_h))
        start_x, start_y = region["x"], region["y"]
        end_x, end_y = start_x + region["w"], start_y + region["h"]
    else:
        start_x, start_y = 0, 0
        end_x, end_y = slide_w, slide_h

    if end_x <= start_x or end_y <= start_y:
        raise HTTPException(status_code=400, detail="裁切区域必须与切片相交且宽高大于零")
    step = req.output_size - req.overlap
    if step <= 0:
        raise HTTPException(status_code=400, detail="overlap 必须小于 output_size")
    if req.save_format not in ("jpeg", "png"):
        raise HTTPException(status_code=400, detail="save_format 仅支持 jpeg 或 png")

    # 预估 patch 总数
    total = 0
    if end_x > start_x and end_y > start_y:
        cols = (end_x - start_x + step - 1) // step
        rows = (end_y - start_y + step - 1) // step
        total = cols * rows

    _validate_crop_patch_count(total)

    job_id = uuid.uuid4().hex[:12]
    crop_jobs[job_id] = {
        "job_id": job_id,
        "status": "running",
        "progress": 0,
        "total": total,
        "file_id": file_id,
        "message": "",
        "skipped_count": 0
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
    roi_w: int = Field(..., gt=0)
    roi_h: int = Field(..., gt=0)
    output_w: int = Field(1024, ge=1, le=4096)
    output_h: int = Field(1024, ge=1, le=4096)


@app.post("/api/slides/{file_id}/crop-roi")
async def crop_roi_normalized(file_id: str, req: CropROIRequest):
    """医生手动 ROI 裁切，自动归一化到 1024×1024"""
    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")

    slide = slide_cache[file_id]
    slide_w, slide_h = slide.dimensions

    # 边界检查
    clipped = _clip_roi(slide, req.roi_x, req.roi_y, req.roi_w, req.roi_h)
    roi_x, roi_y, roi_w, roi_h = (clipped[key] for key in ("x", "y", "w", "h"))

    _validate_crop_patch_count(
        ((roi_w + req.output_w - 1) // req.output_w)
        * ((roi_h + req.output_h - 1) // req.output_h)
    )

    # 归一化处理
    patches_result = []

    # 情况1: 尺寸刚好或小于 1024x1024，整块读取后归一化
    if roi_w <= req.output_w and roi_h <= req.output_h:
        with _get_slide_lock(file_id):
            patch = slide.read_region((roi_x, roi_y), 0, (roi_w, roi_h))
        patch = patch.convert("RGB")
        normalized = patch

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
            "content_box": [0, 0, roi_w, roi_h],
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

                # 按 cell 直接从 WSI 读取，避免大 ROI 整块读入内存
                with _get_slide_lock(file_id):
                    sub_patch = slide.read_region((roi_x + sub_x, roi_y + sub_y), 0, (sub_w, sub_h))
                sub_patch = sub_patch.convert("RGB")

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
                    "content_box": [0, 0, sub_w, sub_h],
                    "image_path": patch_path,
                    "thumb_path": thumb_path,
                    "thumb_url": f"/api/patches/{patch_id}/thumb"
                }

                patches_result.append(patch_store[patch_id])

    # 持久化元数据
    save_patch_meta(file_id, required=True)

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

    try:
        thumb_path = _ensure_patch_thumbnail(patch_store[patch_id])
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Patch 原图及缩略图文件不存在")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"缩略图生成失败：{e}")

    from fastapi.responses import FileResponse
    return FileResponse(thumb_path, media_type="image/jpeg")


@app.get("/api/patches/{patch_id}/image")
async def get_patch_image(patch_id: str):
    info = patch_store.get(patch_id)
    path = info.get("image_path") if info else None
    if not path or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Patch 原图不存在")
    from fastapi.responses import FileResponse
    return FileResponse(path)


@app.delete("/api/patches/{patch_id}")
async def delete_patch(patch_id: str):
    with _task_lifecycle_lock:
        info = patch_store.get(patch_id)
        if not info:
            raise HTTPException(status_code=404, detail="Patch 不存在")
        _assert_slide_idle(info["file_id"])
        _remove_patch_records([patch_id])
        return {"status": "success", "patch_id": patch_id}


# ---------- 批量染色任务 API ----------

class BatchStainTaskRequest(BaseModel):
    patch_ids: List[str]
    model_ids: List[str]
    stain_direction: str
    stain_params: Optional[Dict[str, Any]] = None


@app.post("/api/stain/batch-task")
def create_batch_stain_task(req: BatchStainTaskRequest):
    """创建批量染色任务（多个 patch × 多个模型）"""
    # 每个 Patch × 模型组合只处理一次；一批结果属于同一张切片。
    req.patch_ids = list(dict.fromkeys(req.patch_ids))
    req.model_ids = list(dict.fromkeys(req.model_ids))
    # 验证输入
    if not req.patch_ids:
        raise HTTPException(status_code=400, detail="请至少选择一个 Patch")
    if not req.model_ids:
        raise HTTPException(status_code=400, detail="请至少选择一个模型")
    for model_id in req.model_ids:
        validate_stain_model(model_id, req.stain_direction)

    with _task_lifecycle_lock:
        for patch_id in req.patch_ids:
            if patch_id not in patch_store:
                raise HTTPException(status_code=404, detail=f"Patch 不存在: {patch_id}")

        if req.stain_direction not in [d["id"] for d in STAIN_DIRECTIONS]:
            raise HTTPException(status_code=400, detail=f"不支持的染色方向: {req.stain_direction}")

        file_ids = {patch_store[pid].get("file_id") for pid in req.patch_ids} - {None}
        if len(file_ids) > 1:
            raise HTTPException(status_code=400, detail="同一批染色任务只能包含一张切片的 Patch")

        # 创建批量任务
        task_id = f"batch_{uuid.uuid4().hex[:8]}"
        total = len(req.patch_ids) * len(req.model_ids)

        task = {
            "task_id": task_id,
            "patch_ids": req.patch_ids,
            "model_ids": req.model_ids,
            "stain_direction": req.stain_direction,
            "stain_params": req.stain_params if req.stain_params is not None else {"stain_intensity": 0.7, "contrast": 1.2, "saturation": 1.1},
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

        try:
            save_batch_task(task)
        except OSError as exc:
            raise HTTPException(status_code=500, detail="任务记录保存失败，请检查磁盘后重试；任务未启动") from exc
        batch_task_store[task_id] = task

        # 后台线程执行批量任务（避免 CPU 密集操作阻塞事件循环，导致所有接口无响应）
        threading.Thread(target=_execute_batch_stain_task, args=(task_id,), daemon=True).start()

        return {
            "task_id": task_id,
            "status": "pending",
            "total": total,
            "message": "批量染色任务已创建"
        }


def _execute_batch_stain_task(task_id: str):
    task = batch_task_store.get(task_id)
    if not task:
        return
    task["status"] = "running"
    task["started_at"] = time.time()
    combos = [(pid, mid) for pid in task["patch_ids"] for mid in task["model_ids"]]
    try:
        save_batch_task(task)
    except OSError as exc:
        _fail_batch_persistence(task, combos, exc)
        return
    _process_batch_combinations(task_id, combos)


def _fail_batch_persistence(task, unfinished_combos, error):
    """Stop work on a failed snapshot write, leaving uncommitted work retryable."""
    with _task_lifecycle_lock:
        updated = deepcopy(task)
        message = f"任务记录保存失败，请检查磁盘后重试：{error}"
        for patch_id, model_id in unfinished_combos:
            updated["results"].setdefault(patch_id, {})[model_id] = {
                "status": "failed", "error": message,
            }
        updated["status"] = "failed"
        updated["error"] = message
        updated["completed_at"] = time.time()
        _recount_batch_task(updated)
        try:
            save_batch_task(updated)
        except OSError:
            # The earlier atomic snapshot remains recoverable if disk stays full.
            print(f"⚠️ {task['task_id']}: {message}")
        # No more writes may follow publication of a deletable terminal state.
        task.clear()
        task.update(updated)
        _invalidate_task_images(task["task_id"])


def _process_batch_combinations(task_id, combos):
    """Record every combination, including absent/unreadable source images."""
    task = batch_task_store[task_id]
    result_dir = os.path.join(UPLOAD_DIR, "stained", task_id)
    for index, (patch_id, model_id) in enumerate(combos):
        task["results"].setdefault(patch_id, {})
        try:
            patch_info = patch_store.get(patch_id)
            if not patch_info:
                raise RuntimeError("Patch 元数据丢失")
            with Image.open(patch_info["image_path"]) as source:
                patch_img = source.convert("RGB")
            stained = apply_stain(patch_img, model_id, task["stain_direction"], task["stain_params"])
            os.makedirs(result_dir, exist_ok=True)
            result_path = os.path.join(result_dir, f"{patch_id}_{model_id}.jpg")
            stained.save(result_path, "JPEG", quality=92)
            task["results"][patch_id][model_id] = {
                "status": "done", "stained_image_path": result_path,
                "stained_image_url": f"/api/stain/batch-result?task_id={task_id}&patch_id={patch_id}&model_id={model_id}"
            }
        except Exception as exc:
            task["results"][patch_id][model_id] = {"status": "failed", "error": str(exc)}
        _stained_img_cache.pop((task_id, model_id, patch_id), None)
        assembled_overview_cache.pop((task_id, model_id), None)
        _recount_batch_task(task)
        try:
            save_batch_task(task)
        except OSError as exc:
            _fail_batch_persistence(task, combos[index:], exc)
            return
    with _task_lifecycle_lock:
        updated = deepcopy(task)
        updated["status"] = "failed" if task["failed_count"] and not task["done_count"] else "completed"
        updated["completed_at"] = time.time()
        try:
            save_batch_task(updated)
        except OSError as exc:
            _fail_batch_persistence(task, combos[-1:], exc)
            return
        task.clear()
        task.update(updated)
    if task["done_count"]:
        prewarm_assembled_overviews(task_id)


def _recount_batch_task(task: dict):
    """根据 results 重算任务计数（重试后调用）"""
    task["total"] = len(task.get("patch_ids", [])) * len(task.get("model_ids", []))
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
    with _task_lifecycle_lock:
        task = batch_task_store.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")

        if task.get("status") in ("pending", "running"):
            raise HTTPException(status_code=400, detail="任务正在运行中，请稍后再试")
        if task.get("stain_direction") == "unknown":
            raise HTTPException(status_code=400, detail="该历史任务缺少染色方向，请重新选择 Patch 和方向创建任务")

        # 也恢复图片丢失或未写入结果的组合；不能仅检查记录中的 failed。
        failed_combos = [
            (pid, mid)
            for pid in task.get("patch_ids", [])
            for mid in task.get("model_ids", [])
            if _batch_result_view(task, pid, mid)["status"] in ("failed", "missing")
        ]
        if not failed_combos:
            return {"task_id": task_id, "retried": 0, "message": "没有需要重试的失败或缺失结果"}

        updated = deepcopy(task)
        for pid, mid in failed_combos:
            updated.setdefault("results", {}).setdefault(pid, {})[mid] = {"status": "pending"}
        _recount_batch_task(updated)
        # 重置任务状态为运行中，在后台线程重试（避免阻塞事件循环）
        updated["status"] = "running"
        updated["completed_at"] = None
        updated.pop("error", None)
        try:
            save_batch_task(updated)
        except OSError as exc:
            raise HTTPException(status_code=500, detail="重试记录保存失败，请检查磁盘后重试；原任务未更改") from exc
        task.clear()
        task.update(updated)
        _invalidate_task_images(task_id)
        threading.Thread(target=_execute_retry, args=(task_id, failed_combos), daemon=True).start()

        return {"task_id": task_id, "retried": len(failed_combos), "message": f"正在重试 {len(failed_combos)} 个失败项"}


def _execute_retry(task_id: str, combos: list):
    if task_id in batch_task_store:
        _process_batch_combinations(task_id, combos)


@app.delete("/api/stain/batch-tasks/{task_id}")
async def delete_batch_task(task_id: str):
    """删除批量染色任务：清理结果文件、拼回概览缓存与关联诊断批注"""
    with _task_lifecycle_lock:
        task = batch_task_store.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task.get("status") in ("pending", "running"):
            raise HTTPException(status_code=400, detail="任务正在运行中，无法删除，请等待完成")

        # Snapshot annotations and stage the entire result directory together.
        result_dir = os.path.join(UPLOAD_DIR, "stained", task_id)
        evaluations = {eid: value for eid, value in evaluation_store.items() if value.get("task_id") != task_id}
        removed_evals = len(evaluation_store) - len(evaluations)
        snapshots = []
        if removed_evals:
            snapshots.append((EVAL_STORE_PATH, lambda: _write_json_atomic(EVAL_STORE_PATH, evaluations)))
        _delete_with_rollback([result_dir], snapshots)

        del batch_task_store[task_id]
        _invalidate_task_images(task_id)

        # 清理拼回概览缓存
        for mid in task.get("model_ids", []):
            assembled_overview_cache.pop((task_id, mid), None)

        # 清理关联的诊断批注
        evaluation_store.clear()
        evaluation_store.update(evaluations)

        return {"status": "success", "task_id": task_id, "removed_evaluations": removed_evals}


@app.get("/api/stain/batch-tasks")
async def list_batch_tasks(status: Optional[str] = None, patch_id: Optional[str] = None):
    """获取批量染色任务列表（前端任务中心用；可按状态或包含某 patch 过滤）"""
    tasks = []
    for task_id, task in batch_task_store.items():
        if status and task["status"] != status:
            continue
        if patch_id and patch_id not in task.get("patch_ids", []):
            continue

        # 从 patch 元数据推导 file_id；找不到时回退到 patch_id 前缀（{file_id}_grid/roi_...）
        file_id = None
        for pid in task.get("patch_ids", []):
            info = patch_store.get(pid)
            if info:
                file_id = info.get("file_id")
                break
        if not file_id and task.get("patch_ids"):
            file_id = task["patch_ids"][0].split("_")[0]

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


def _batch_result_view(task, patch_id, model_id):
    """总览、详情和重试共享实际结果状态；不修改持久化记录。"""
    from urllib.parse import urlencode

    result = dict(task.get("results", {}).get(patch_id, {}).get(model_id, {}))
    active = task.get("status") in ("pending", "running")
    status = result.get("status", "pending" if active else "missing")
    error = result.get("error")
    result_url = None
    if status == "done":
        path = result.get("stained_image_path")
        if path and os.path.isfile(path):
            result_url = "/api/stain/batch-result?" + urlencode({
                "task_id": task["task_id"], "patch_id": patch_id, "model_id": model_id,
            })
        else:
            status, error = "missing", "染色结果文件不存在，可在任务中心重试"
    elif status in ("pending", "running") and not active:
        status, error = "missing", "任务已结束但该结果未生成，可在任务中心重试"
    if status == "missing":
        error = error or "该 Patch 没有对应染色结果，可在任务中心重试"
    return {**result, "status": status, "error": error, "stained_image_url": result_url}


@app.get("/api/stain/tasks/{task_id}/patch-comparisons")
async def get_patch_comparisons(
    task_id: str,
    model_id: str = Query(...),
    page: int = Query(1, ge=1),
    page_size: int = Query(12, ge=1, le=48),
    query: str = Query("", max_length=200),
):
    """分页返回同一任务、同一模型的原图与结果配对，不遗漏失败项。"""
    from urllib.parse import quote

    task = batch_task_store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if model_id not in task.get("model_ids", []):
        raise HTTPException(status_code=404, detail="该任务不包含所选模型")

    def position(pid):
        info = patch_store.get(pid, {})
        return (info.get("y", float("inf")), info.get("x", float("inf")), pid)

    search = query.strip().casefold()
    ids = sorted((pid for pid in dict.fromkeys(task.get("patch_ids", []))
                  if search in pid.casefold()), key=position)
    rows = []
    for index, pid in enumerate(ids[(page - 1) * page_size:page * page_size], (page - 1) * page_size + 1):
        info = patch_store.get(pid, {})
        result = _batch_result_view(task, pid, model_id)
        original_path = info.get("image_path")
        original_exists = bool(original_path and os.path.isfile(original_path))
        rows.append({
            "index": index, "patch_id": pid,
            **{key: info.get(key) for key in ("x", "y", "w", "h", "mode")},
            "original_url": f"/api/patches/{quote(pid, safe='')}/image" if original_exists else None,
            "original_error": None if original_exists else "原始 Patch 文件不存在",
            "stained_url": result["stained_image_url"], "status": result["status"], "error": result["error"],
        })
    return {
        "task_id": task_id, "model_id": model_id,
        "model_name": model_registry.get(model_id, {}).get("name", model_id),
        "page": page, "page_size": page_size, "total": len(ids), "patches": rows,
    }


@app.get("/api/stain/tasks/{task_id}/patch/{patch_id}")
async def get_batch_task_patch_results(task_id: str, patch_id: str):
    """获取指定 patch 的所有模型染色结果"""
    if task_id not in batch_task_store:
        raise HTTPException(status_code=404, detail="任务不存在")

    task = batch_task_store[task_id]
    if patch_id not in task.get("patch_ids", []):
        raise HTTPException(status_code=404, detail="该任务不包含所选 Patch")

    return {
        "task_id": task_id,
        "patch_id": patch_id,
        "results": [
            {
                "model_id": model_id,
                "model_name": model_registry.get(model_id, {}).get("name", model_id),
                **_batch_result_view(task, patch_id, model_id)
            }
            for model_id in task.get("model_ids", [])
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
    with Image.open(path) as source:
        img = source.convert("RGB")
    # 简单 LRU：超过 64 张就清空
    if len(_stained_img_cache) > 64:
        _stained_img_cache.clear()
    _stained_img_cache[key] = img
    return img


# 拼回概览图缓存: (task_id, model_id) -> PIL Image | None
# 低倍率视图下逐张加载上千个 patch 非常慢，这里预构建一张降采样拼图直接裁剪
ASSEMBLED_OVERVIEW_WIDTH = 4096
assembled_overview_cache = {}


def _task_bounds(task: dict):
    """计算任务所有 patch 在 Level 0 坐标系中的覆盖范围 (x0, y0, x1, y1)，无有效 patch 返回 None"""
    coords = [
        (patch_store[pid]["x"], patch_store[pid]["y"],
         patch_store[pid]["w"], patch_store[pid]["h"])
        for pid in task.get("patch_ids", []) if pid in patch_store
    ]
    if not coords:
        return None
    x0 = min(c[0] for c in coords)
    y0 = min(c[1] for c in coords)
    x1 = max(c[0] + c[2] for c in coords)
    y1 = max(c[1] + c[3] for c in coords)
    return x0, y0, x1, y1


def _patch_content(image, info):
    """Recover pixels representing the level-0 footprint, including legacy padding."""
    if info.get("content_box"):
        left, top, width, height = info["content_box"]
        return image.crop((left, top, left + width, top + height))
    # The original viewport ROI endpoint always resized the complete region.
    if os.path.basename(os.path.dirname(info.get("image_path", ""))) == "rois":
        return image
    # Old grid/normalized ROI files were centered on a black square canvas.
    width, height = min(info["w"], image.width), min(info["h"], image.height)
    left, top = (image.width - width) // 2, (image.height - height) // 2
    return image.crop((left, top, left + width, top + height))


def build_assembled_overview(task_id: str, model_id: str):
    """Create a bounded overview, scaling the full level-0 footprint of each ROI."""
    key = (task_id, model_id)
    task = batch_task_store.get(task_id, {})
    bounds = _task_bounds(task)
    if not bounds:
        assembled_overview_cache[key] = None
        return None
    x0, y0, x1, y1 = bounds
    bw, bh = x1 - x0, y1 - y0
    scale = min(1.0, ASSEMBLED_OVERVIEW_WIDTH / max(bw, bh))
    canvas = Image.new("RGB", (max(1, math.ceil(bw * scale)), max(1, math.ceil(bh * scale))), "white")
    pasted = False
    for pid in task.get("patch_ids", []):
        info = patch_store.get(pid)
        if not info:
            continue
        image = _get_stained_image(task_id, model_id, pid)
        if image is None:
            continue
        region = _patch_content(image, info)
        dx, dy = round((info["x"] - x0) * scale), round((info["y"] - y0) * scale)
        right = round((info["x"] + info["w"] - x0) * scale)
        bottom = round((info["y"] + info["h"] - y0) * scale)
        region = region.resize((max(1, right - dx), max(1, bottom - dy)), Image.Resampling.LANCZOS)
        canvas.paste(region, (dx, dy))
        pasted = True
    if len(assembled_overview_cache) > 8:
        assembled_overview_cache.clear()
    assembled_overview_cache[key] = canvas if pasted else None
    return assembled_overview_cache[key]


def prewarm_assembled_overviews(task_id: str):
    """任务完成后后台预构建各模型的拼回概览图"""
    for mid in batch_task_store.get(task_id, {}).get("model_ids", []):
        try:
            threading.Thread(target=build_assembled_overview, args=(task_id, mid), daemon=True).start()
        except Exception:
            pass


@app.get("/api/stain/assembled-block")
def get_assembled_stain_block(
    task_id: str = Query(...),
    model_id: str = Query(...),
    view_x: float = Query(..., allow_inf_nan=False),
    view_y: float = Query(..., allow_inf_nan=False),
    zoom: float = Query(..., ge=0.0001, le=10),
    window_w: int = Query(..., ge=1, le=4096),
    window_h: int = Query(..., ge=1, le=4096)
):
    """按视口实时拼接染色结果，返回区域 JPEG（避免生成超大整图）"""
    if task_id not in batch_task_store:
        raise HTTPException(status_code=404, detail="任务不存在")

    task = batch_task_store[task_id]
    if model_id not in task.get("model_ids", []):
        raise HTTPException(status_code=404, detail="该任务不包含所选模型")
    if task["status"] != "completed":
        raise HTTPException(status_code=400, detail="任务尚未完成")
    view_w, view_h = window_w / zoom, window_h / zoom
    vx, vy = view_x, view_y

    if max(view_w, view_h) > ASSEMBLED_OVERVIEW_WIDTH:
        key = (task_id, model_id)
        if key not in assembled_overview_cache:
            build_assembled_overview(task_id, model_id)
        overview = assembled_overview_cache.get(key)
        bounds = _task_bounds(task)
        if overview is not None and bounds:
            x0, y0, x1, y1 = bounds
            if vx + view_w <= x0 or vy + view_h <= y0 or vx >= x1 or vy >= y1:
                raise HTTPException(status_code=404, detail="视口内无染色结果")
            sx, sy = overview.width / (x1 - x0), overview.height / (y1 - y0)
            canvas = overview.transform(
                (window_w, window_h), Image.Transform.EXTENT,
                ((vx - x0) * sx, (vy - y0) * sy,
                 (vx + view_w - x0) * sx, (vy + view_h - y0) * sy),
                Image.Resampling.BICUBIC, fillcolor=(255, 255, 255)
            )
            return StreamingResponse(pil2bytes(canvas, "JPEG", 90), media_type="image/jpeg")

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

        stained = _patch_content(stained, patch_info)

        # 染色图像素空间与 level0 patch 空间的比例（ROI 裁切的 patch 是缩小的，如 72304→512）
        sx = stained.width / pw
        sy = stained.height / ph

        # 对共享边界只舍入一次，再用右/下边界减去左/上边界求尺寸。
        # 单独截断位置和宽高会在非整数倍率下给相邻 Patch 留出白缝。
        dx0, dy0 = round((ix0 - vx) * zoom), round((iy0 - vy) * zoom)
        dx1, dy1 = round((ix1 - vx) * zoom), round((iy1 - vy) * zoom)
        if dx1 <= dx0 or dy1 <= dy0:
            continue
        # 保留源图的分数坐标，避免平移时取整裁切造成内容跳动。
        region = stained.transform(
            (dx1 - dx0, dy1 - dy0), Image.Transform.EXTENT,
            ((ix0 - px) * sx, (iy0 - py) * sy,
             (ix1 - px) * sx, (iy1 - py) * sy),
            Image.Resampling.BICUBIC,
        )

        canvas.paste(region, (dx0, dy0))
        pasted = True

    if not pasted:
        raise HTTPException(status_code=404, detail="视口内无染色结果")

    return StreamingResponse(pil2bytes(canvas, "JPEG", 90), media_type="image/jpeg")


# ============================================================
# 【新增】医生诊断批注系统
# ============================================================

evaluation_store = {}  # evaluation_id -> evaluation data

EVAL_STORE_PATH = os.path.join(UPLOAD_DIR, "evaluations.json")


def save_evaluation_store():
    """持久化诊断批注（医生意见不能因重启丢失）"""
    try:
        _write_json_atomic(EVAL_STORE_PATH, evaluation_store)
    except Exception as e:
        print(f"⚠️ 保存诊断批注失败: {e}")


def load_evaluation_store():
    """启动时从磁盘恢复诊断批注"""
    global evaluation_store
    if not os.path.isfile(EVAL_STORE_PATH):
        return
    try:
        with open(EVAL_STORE_PATH, "r", encoding="utf-8") as f:
            evaluation_store = json.load(f)
        print(f"📝 已从磁盘恢复 {len(evaluation_store)} 条诊断批注")
    except Exception as e:
        print(f"⚠️ 加载诊断批注失败: {e}")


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
    task = batch_task_store.get(req.task_id)
    if not task or req.patch_id not in task.get("patch_ids", []):
        raise HTTPException(status_code=404, detail="染色任务或 Patch 不存在")
    if req.model_id not in task.get("model_ids", []) or _batch_result_view(task, req.patch_id, req.model_id)["status"] != "done":
        raise HTTPException(status_code=400, detail="仅能评价已成功生成的模型结果")
    eval_id = f"eval_{uuid.uuid4().hex[:8]}"

    # 先写完整副本，成功后才更新内存与原有最佳标记。
    updated = {eid: dict(value) for eid, value in evaluation_store.items()}
    if req.is_best:
        for previous in updated.values():
            if (previous.get("task_id"), previous.get("patch_id"), previous.get("evaluator")) == (req.task_id, req.patch_id, req.evaluator):
                previous["is_best"] = False
    updated[eval_id] = {
        "evaluation_id": eval_id,
        "task_id": req.task_id,
        "patch_id": req.patch_id,
        "model_id": req.model_id,
        "is_best": req.is_best,
        "diagnosis": req.diagnosis,
        "evaluator": req.evaluator,
        "evaluated_at": time.time()
    }
    try:
        _write_json_atomic(EVAL_STORE_PATH, updated)
    except OSError as exc:
        raise HTTPException(status_code=500, detail="批注保存失败，请检查磁盘后重试；原有批注未更改") from exc
    evaluation_store.clear()
    evaluation_store.update(updated)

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
        _write_json_atomic(CASE_STORE_PATH, case_store)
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
    age: Optional[int] = Field(None, ge=0, le=150)
    biopsy_site: Optional[str] = None
    clinical_diagnosis: Optional[str] = None


def _commit_case_store(updated):
    """病例写入成功后才提交内存状态，失败不改变归属或病人信息。"""
    try:
        _write_json_atomic(CASE_STORE_PATH, updated)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="病例信息保存失败，请检查磁盘后重试；原有信息未更改") from exc
    case_store.clear()
    case_store.update(updated)


@app.post("/api/cases")
async def create_case(req: CaseRequest):
    """创建病例"""
    case_id = f"case_{uuid.uuid4().hex[:8]}"

    case = {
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

    _commit_case_store({**case_store, case_id: case})
    return case


@app.put("/api/cases/{case_id}")
async def update_case(case_id: str, req: CaseRequest):
    if case_id not in case_store:
        raise HTTPException(status_code=404, detail="病例不存在")
    case = dict(case_store[case_id])
    case.update(req.model_dump(exclude_unset=True))
    case["updated_at"] = time.time()
    _commit_case_store({**case_store, case_id: case})
    return case


@app.delete("/api/cases/{case_id}")
async def delete_case(case_id: str):
    """删除病例档案与归属关系，保留切片、任务和批注。"""
    if case_id not in case_store:
        raise HTTPException(status_code=404, detail="病例不存在")
    remaining = {key: value for key, value in case_store.items() if key != case_id}
    try:
        _write_json_atomic(CASE_STORE_PATH, remaining)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="病例删除未保存，请稍后重试") from exc
    case_store.pop(case_id)
    return {"status": "success", "case_id": case_id}


@app.post("/api/cases/{case_id}/slides")
async def add_slide_to_case(case_id: str, file_id: str = Body(..., embed=True)):
    """将切片关联到病例"""
    if case_id not in case_store:
        raise HTTPException(status_code=404, detail="病例不存在")

    if file_id not in slide_cache:
        raise HTTPException(status_code=404, detail="切片不存在")

    for owner_id, owner in case_store.items():
        if owner_id != case_id and file_id in owner.get("slides", []):
            raise HTTPException(status_code=409, detail="该切片已属于其他病例")
    case = dict(case_store[case_id])
    if file_id not in case["slides"]:
        case["slides"] = [*case["slides"], file_id]
        case["updated_at"] = time.time()
        _commit_case_store({**case_store, case_id: case})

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
            **case,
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
