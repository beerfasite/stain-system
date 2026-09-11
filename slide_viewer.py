# slide_viewer.py
import io
from PyQt5.QtWidgets import QWidget
from PyQt5.QtGui import QPainter, QImage, QPixmap
from PyQt5.QtCore import Qt, QRect


class WSICanvas(QWidget):
    """
    核心 WSI 渲染画布：支持鼠标拖拽平移、滚轮缩放、动态按需加载金字塔图像
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.slide = None

        # --- 核心视图状态参数 ---
        self.view_x = 0.0  # 视口左上角在 Level 0 (最高分辨率) 下的 X 坐标
        self.view_y = 0.0  # 视口左上角在 Level 0 下的 Y 坐标
        self.zoom_level = 1.0  # 当前缩放比例 (1.0 表示 1:1 显示最高分辨率，0.1 表示缩小到 10%)

        # 交互状态
        self.is_dragging = False
        self.last_mouse_pos = None

        # 缓存当前画面的 QPixmap
        self.current_pixmap = None

        # 开启鼠标追踪和焦点接收，以捕获滚轮和拖拽事件
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet("background-color: #ffffff;")  # 背景设为白色

    def load_slide(self, slide):
        """加载 OpenSlide 对象并初始化视图"""
        self.slide = slide
        # 默认视角：居中显示，并缩放到适合窗口大小 (类似 Overview)
        window_w, window_h = self.width(), self.height()
        slide_w, slide_h = self.slide.dimensions

        # 计算能把整张图塞进窗口的初始缩放比例
        scale_w = window_w / slide_w
        scale_h = window_h / slide_h
        self.zoom_level = min(scale_w, scale_h)

        # 计算居中坐标
        self.view_x = (slide_w - (window_w / self.zoom_level)) / 2
        self.view_y = (slide_h - (window_h / self.zoom_level)) / 2

        self.update_viewport()

    def update_viewport(self):
        """核心逻辑：根据当前的坐标和缩放比例，从 OpenSlide 读取对应的图像块"""
        if not self.slide:
            return

        window_w = self.width()
        window_h = self.height()

        print(f"[DEBUG update_viewport] window={window_w}x{window_h}, view=({self.view_x:.1f},{self.view_y:.1f}), zoom={self.zoom_level:.4f}")

        if window_w <= 0 or window_h <= 0:
            print(f"[DEBUG update_viewport] Window not initialized yet")
            return

        level0_w = int(window_w / self.zoom_level)
        level0_h = int(window_h / self.zoom_level)

        current_downsample = 1.0 / self.zoom_level

        best_level = self.slide.get_best_level_for_downsample(current_downsample)

        level_downsample = self.slide.level_downsamples[best_level]
        read_w = int(level0_w / level_downsample)
        read_h = int(level0_h / level_downsample)

        print(f"[DEBUG update_viewport] level0_read={level0_w}x{level0_h}, downsample={current_downsample:.2f}, best_level={best_level}, read_size={read_w}x{read_h}")

        try:
            patch = self.slide.read_region((int(self.view_x), int(self.view_y)), best_level, (read_w, read_h))
            patch = patch.convert("RGB")

            byte_io = io.BytesIO()
            patch.save(byte_io, format='PNG')
            qimg = QImage()
            qimg.loadFromData(byte_io.getvalue())

            pixmap = QPixmap.fromImage(qimg)
            self.current_pixmap = pixmap.scaled(window_w, window_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

            print(f"[DEBUG update_viewport] Successfully rendered pixmap {self.current_pixmap.width()}x{self.current_pixmap.height()}")
            self.update()

        except Exception as e:
            print(f"[DEBUG update_viewport] Error: {e}")

    def paintEvent(self, event):
        """由系统自动调用，负责将准备好的图片画到屏幕上"""
        painter = QPainter(self)
        if self.current_pixmap:
            painter.drawPixmap(0, 0, self.current_pixmap)
        else:
            painter.drawText(self.rect(), Qt.AlignCenter, "准备就绪，请加载 WSI 文件")

    # --- 鼠标交互逻辑 ---

    def wheelEvent(self, event):
        """鼠标滚轮缩放"""
        if not self.slide: return

        # 计算缩放系数：向上滚放大 1.2 倍，向下滚缩小 1.2 倍
        zoom_factor = 1.2 if event.angleDelta().y() > 0 else 1.0 / 1.2

        # 获取鼠标当前的屏幕坐标
        mouse_x = event.pos().x()
        mouse_y = event.pos().y()

        # 计算鼠标当前指向的物理坐标 (Level 0)
        # 我们希望缩放后，鼠标指向的物理位置保持不变
        level0_mouse_x = self.view_x + mouse_x / self.zoom_level
        level0_mouse_y = self.view_y + mouse_y / self.zoom_level

        # 更新缩放级别
        self.zoom_level *= zoom_factor

        # 限制最大最小缩放 (防止无限缩放导致崩溃)
        self.zoom_level = max(0.0001, min(self.zoom_level, 10.0))

        # 重新计算左上角坐标，使得鼠标位置对齐
        self.view_x = level0_mouse_x - mouse_x / self.zoom_level
        self.view_y = level0_mouse_y - mouse_y / self.zoom_level

        self.update_viewport()

    def mousePressEvent(self, event):
        """鼠标按下准备拖拽"""
        if event.button() == Qt.LeftButton:
            self.is_dragging = True
            self.last_mouse_pos = event.pos()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        """鼠标移动进行拖拽平移"""
        if self.is_dragging and self.slide:
            # 计算鼠标移动了多少像素
            delta_x = event.pos().x() - self.last_mouse_pos.x()
            delta_y = event.pos().y() - self.last_mouse_pos.y()

            # 将屏幕像素距离转换为物理距离，并反向移动视口
            self.view_x -= delta_x / self.zoom_level
            self.view_y -= delta_y / self.zoom_level

            self.last_mouse_pos = event.pos()
            self.update_viewport()

    def mouseReleaseEvent(self, event):
        """鼠标松开结束拖拽"""
        if event.button() == Qt.LeftButton:
            self.is_dragging = False
            self.setCursor(Qt.ArrowCursor)

    def resizeEvent(self, event):
        """窗口大小改变时，重新计算视口"""
        if self.slide:
            self.update_viewport()
        super().resizeEvent(event)