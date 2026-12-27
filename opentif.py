import sys
import os
import io
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QHBoxLayout,
                             QLabel, QFileDialog, QMessageBox, QSplitter)
from PyQt5.QtGui import QPixmap, QImage
from PyQt5.QtCore import Qt
from PIL import Image

# 导入我们刚刚写好的核心渲染画布
from slide_viewer import WSICanvas

# ==========================================
# 1. 配置 OpenSlide DLL 路径（Windows 下通过环境变量 OPENSLIDE_BIN_PATH 指定）
# ==========================================
if os.name == 'nt':
    OPENSLIDE_PATH = os.environ.get("OPENSLIDE_BIN_PATH", "")
    if OPENSLIDE_PATH and os.path.exists(OPENSLIDE_PATH):
        try:
            os.add_dll_directory(OPENSLIDE_PATH)
            os.environ['PATH'] = OPENSLIDE_PATH + os.pathsep + os.environ.get('PATH', '')
        except Exception as e:
            print(f"添加 DLL 目录失败: {e}")
    else:
        print("⚠️ 未设置 OPENSLIDE_BIN_PATH 环境变量，OpenSlide DLL 可能加载失败")

try:
    import openslide
except ImportError as e:
    print(f"OpenSlide 导入失败: {e}")
    sys.exit(1)


class OverviewLabel(QLabel):
    """全局导航图，处理鼠标点击，实现点击定位"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.main_window = parent
        self.setCursor(Qt.CrossCursor)

    def mousePressEvent(self, event):
        if self.main_window.slide is None or self.pixmap() is None:
            print(f"[DEBUG OverviewLabel] Click ignored: slide={self.main_window.slide is not None}, pixmap={self.pixmap() is not None}")
            return

        label_w, label_h = self.width(), self.height()
        pix_w, pix_h = self.pixmap().width(), self.pixmap().height()

        offset_x = (label_w - pix_w) // 2
        offset_y = (label_h - pix_h) // 2

        img_x = event.pos().x() - offset_x
        img_y = event.pos().y() - offset_y

        print(f"[DEBUG OverviewLabel] Click: pos={event.pos().x()},{event.pos().y()} -> img={img_x},{img_y}, pixmap={pix_w}x{pix_h}")

        if 0 <= img_x < pix_w and 0 <= img_y < pix_h:
            print(f"[DEBUG OverviewLabel] Calling jump_to_overview_pos({img_x}, {img_y})")
            self.main_window.jump_to_overview_pos(img_x, img_y)


class WSIViewer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("WSI 智能分析系统 - 无极缩放版")
        self.resize(1200, 700)
        self.slide = None
        self.init_ui()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QHBoxLayout(central_widget)

        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter)

        # 左侧：全局导航图
        self.overview_label = OverviewLabel(self)
        self.overview_label.setAlignment(Qt.AlignCenter)
        self.overview_label.setStyleSheet("background-color: #f0f0f0; border: 1px solid #ccc;")
        self.overview_label.setToolTip("点击此处快速定位")
        splitter.addWidget(self.overview_label)

        # 右侧：【关键修改】使用我们自定义的交互画布替换原来的 QLabel
        self.canvas = WSICanvas(self)
        splitter.addWidget(self.canvas)

        # 设置左右面板宽度比例 (1:3)
        splitter.setSizes([300, 900])

        # 菜单栏
        menubar = self.menuBar()
        file_menu = menubar.addMenu('文件')
        open_action = file_menu.addAction('打开 WSI 文件...')
        open_action.triggered.connect(self.open_file)

    def open_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择 WSI 文件", "", "Whole Slide Images (*.tif *.tiff *.svs);;All Files (*)"
        )
        if file_path:
            self.load_slide(file_path)

    def load_slide(self, file_path):
        try:
            self.slide = openslide.OpenSlide(file_path)
            print(f"成功加载: {file_path}")

            thumb_size = (600, 600)
            overview_img = self.slide.get_thumbnail(thumb_size)
            print(f"[DEBUG load_slide] Thumbnail created: {overview_img.width}x{overview_img.height}, slide dims: {self.slide.dimensions}")

            self.overview_scale_x = self.slide.dimensions[0] / overview_img.width
            self.overview_scale_y = self.slide.dimensions[1] / overview_img.height
            print(f"[DEBUG load_slide] overview_scale: {self.overview_scale_x:.2f}x{self.overview_scale_y:.2f}")

            qimage = self.pil2qimage(overview_img)
            self.overview_label.setPixmap(QPixmap.fromImage(qimage))
            print(f"[DEBUG load_slide] Pixmap set on overview_label, label size: {self.overview_label.width()}x{self.overview_label.height()}")

            # 2. 【关键修改】将 slide 对象传给右侧画布，并让它初始化显示
            self.canvas.load_slide(self.slide)

        except Exception as e:
            QMessageBox.critical(self, "错误", f"无法打开文件:\n{e}")

    def jump_to_overview_pos(self, click_x, click_y):
        """当点击左侧导航图时，右侧画布平移到对应位置并居中"""
        if not self.slide or not self.canvas:
            print(f"[DEBUG jump_to_overview_pos] Early return: slide={self.slide is not None}, canvas={self.canvas is not None}")
            return

        print(f"[DEBUG jump_to_overview_pos] slide dims={self.slide.dimensions}, overview_scale={self.overview_scale_x:.2f},{self.overview_scale_y:.2f}")

        level0_x = click_x * self.overview_scale_x
        level0_y = click_y * self.overview_scale_y
        print(f"[DEBUG jump_to_overview_pos] click ({click_x},{click_y}) -> level0 ({level0_x:.1f},{level0_y:.1f})")

        window_w = self.canvas.width()
        window_h = self.canvas.height()
        print(f"[DEBUG jump_to_overview_pos] canvas size={window_w}x{window_h}, zoom={self.canvas.zoom_level:.4f}")

        self.canvas.view_x = level0_x - (window_w / self.canvas.zoom_level) / 2
        self.canvas.view_y = level0_y - (window_h / self.canvas.zoom_level) / 2
        print(f"[DEBUG jump_to_overview_pos] new view_x={self.canvas.view_x:.1f}, view_y={self.canvas.view_y:.1f}")

        self.canvas.update_viewport()

    def pil2qimage(self, pil_img):
        """使用最安全的内存序列化法，防止 C++ 底层崩溃 0xC0000005"""
        try:
            byte_io = io.BytesIO()
            pil_img.save(byte_io, format='PNG')
            png_bytes = byte_io.getvalue()
            qimg = QImage()
            qimg.loadFromData(png_bytes)
            return qimg
        except Exception as e:
            print(f"图像转换时发生错误: {e}")
            return QImage()


if __name__ == '__main__':
    app = QApplication(sys.argv)
    viewer = WSIViewer()
    viewer.show()
    sys.exit(app.exec_())