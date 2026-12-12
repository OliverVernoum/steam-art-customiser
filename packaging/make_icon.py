"""Draw the app icon (rounded square, picture frame with a brush stroke) -> assets/icon.png, icon.ico, icon.icns.

Run from the repo root: QT_QPA_PLATFORM=offscreen python packaging/make_icon.py
"""
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPen, QPolygonF

ROOT = Path(__file__).resolve().parent.parent


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 256, size / 256)
    bg = QLinearGradient(0, 0, 0, 256)
    bg.setColorAt(0, QColor("#22304d"))
    bg.setColorAt(1, QColor("#0f141e"))
    p.setBrush(QBrush(bg))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 52, 52)
    accent = QColor("#4c9bff")
    p.setPen(QPen(accent, 14, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))  # the frame
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(52, 60, 152, 136), 10, 10)
    p.setPen(Qt.NoPen)
    p.setBrush(accent)  # a little mountain landscape inside the frame
    p.drawPolygon(QPolygonF([QPointF(70, 178), QPointF(112, 118), QPointF(142, 154), QPointF(160, 134),
                             QPointF(188, 178)]))
    p.drawEllipse(QPointF(170, 94), 13, 13)
    p.end()
    return img


def png(size: int) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    draw(size).save(buf, "PNG")
    return bytes(buf.data())


def main():
    QGuiApplication([])
    (ROOT / "steamart/ui/assets").mkdir(parents=True, exist_ok=True)
    big = png(256)
    (ROOT / "steamart/ui/assets/icon.png").write_bytes(big)
    # ICO with PNG-compressed entries (Windows Vista+); QImageWriter's ico plugin only writes one size.
    sizes = (16, 32, 48, 64, 128, 256)
    images = [png(s) for s in sizes]
    offset = 6 + 16 * len(sizes)
    head, body = struct.pack("<HHH", 0, 1, len(sizes)), b""
    for s, data in zip(sizes, images):
        head += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    (ROOT / "packaging/icon.ico").write_bytes(head + body)
    # ICNS: one 'ic08' (256px PNG) entry is enough for macOS.
    entry = b"ic08" + struct.pack(">I", 8 + len(big)) + big
    (ROOT / "packaging/icon.icns").write_bytes(b"icns" + struct.pack(">I", 8 + len(entry)) + entry)
    print("icons written")


if __name__ == "__main__":
    main()
