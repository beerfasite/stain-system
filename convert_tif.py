import os
import sys

# ==========================================
# pyvips 依赖说明（普通 TIFF/JPG 转金字塔时使用，WSI 上传流程的可选依赖）
#   1. pip install pyvips
#   2. Windows 用户下载 vips-dev 并解压，然后设置环境变量 VIPS_BIN_PATH 指向其 bin 目录
#      例如: set VIPS_BIN_PATH=D:\software\vips-dev-8.18\bin
#   未安装时本模块仍可正常导入，只是 convert_to_pyramid 会抛出明确错误。
# ==========================================
VIPS_PATH = os.environ.get("VIPS_BIN_PATH", "")

if VIPS_PATH:
    # 把 bin 目录加入到 PATH 环境变量中（针对 cffi 的 DLL 查找）
    os.environ['PATH'] = VIPS_PATH + os.pathsep + os.environ.get('PATH', '')
    # 再加上 Python 3.8+ 要求的 DLL 目录声明
    if os.name == 'nt':
        try:
            os.add_dll_directory(VIPS_PATH)
        except Exception as e:
            print(f"⚠️ 添加 DLL 目录警告 (可能不影响运行): {e}")
else:
    print("⚠️ 未设置 VIPS_BIN_PATH 环境变量（仅影响普通 TIFF/JPG 转金字塔功能）")

try:
    import pyvips

    print("✅ pyvips 底层库加载成功！")
except (ImportError, OSError) as e:
    pyvips = None
    print(f"⚠️ 导入 pyvips 失败: {e}")
    print("   普通 TIFF/JPG 转金字塔功能不可用。请 pip install pyvips 并设置 VIPS_BIN_PATH。")


# ============ 转换逻辑 ============
def convert_to_pyramid(input_path, output_path):
    if pyvips is None:
        raise RuntimeError(
            "pyvips 不可用：请先 pip install pyvips，并设置环境变量 VIPS_BIN_PATH 指向 vips 的 bin 目录"
        )
    print(f"\n[*] 正在读取原图: {input_path}")
    print("[*] (由于文件较大，读取可能需要几秒钟...)")

    image = pyvips.Image.new_from_file(input_path)
    print(f"[*] 原图尺寸: {image.width} x {image.height}")
    print(f"[*] 正在执行金字塔压制并保存至: {output_path}")
    print("[*] 正在努力计算中，这可能需要几分钟，CPU 会满载，请耐心等待...")

    image.tiffsave(
        output_path,
        tile=True,
        tile_width=256,
        tile_height=256,
        pyramid=True,
        compression="jpeg",
        Q=90,
        bigtiff=True
    )
    print("\n[+] 转换大功告成！")


if __name__ == '__main__':
    if len(sys.argv) != 3:
        print("用法: python convert_tif.py <输入图片路径> <输出金字塔TIFF路径>")
        sys.exit(1)
    convert_to_pyramid(sys.argv[1], sys.argv[2])
