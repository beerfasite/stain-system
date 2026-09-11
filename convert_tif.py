import os
import sys

# ==========================================
# 【关键修改】：请严格填入你电脑上实际的 bin 文件夹路径！
# 例如: r"D:\software\vips-dev-8.18.1\bin"
# ==========================================
VIPS_PATH = r"C:\Users\tzy\Downloads\vips-dev-x64-all-8.18.1\vips-dev-8.18\bin"

# 1. 检查路径是否填对
if not os.path.exists(VIPS_PATH):
    print(f"❌ 致命错误: 找不到路径 {VIPS_PATH}")
    print("请检查你是否正确解压了文件，并且路径填写正确！")
    sys.exit(1)

# 2. 强行把 bin 目录加入到系统的 PATH 环境变量中 (针对 cffi 的终极杀招)
os.environ['PATH'] = VIPS_PATH + os.pathsep + os.environ.get('PATH', '')

# 3. 再加上 Python 3.8+ 要求的 DLL 目录声明
if os.name == 'nt':
    try:
        os.add_dll_directory(VIPS_PATH)
    except Exception as e:
        print(f"⚠️ 添加 DLL 目录警告 (可能不影响运行): {e}")

# 4. 现在再导入 pyvips，就不会报错了
try:
    import pyvips

    print("✅ pyvips 底层库加载成功！")
except ImportError as e:
    print(f"❌ 导入 pyvips 依然失败: {e}")
    sys.exit(1)


# ============ 下面保留原来的转换逻辑 ============
def convert_to_pyramid(input_path, output_path):
    print(f"\n[*] 正在读取原图: {input_path}")
    print("[*] (由于文件较大，读取可能需要几秒钟...)")

    try:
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

    except Exception as e:
        print(f"\n[-] 转换失败，错误信息: {e}")


if __name__ == '__main__':
    # 这里也要记得换成你那个 2GB 文件的真实英文路径哦
    input_file = r"C:\Users\tzy\PycharmProjects\PythonProject10\sample_11_stained.tif"
    output_file = r"C:\Users\tzy\PycharmProjects\PythonProject10\sample_11_pyramid.tif"

    convert_to_pyramid(input_file, output_file)