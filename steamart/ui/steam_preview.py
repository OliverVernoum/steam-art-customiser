"""A mock of a game's Steam library page, so art can be judged together before anything is written."""
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

from steamart.artnames import Art

WIDTH, HERO_H, GAP = 960, 310, 24  # Steam's hero is 1920x620: shown at half size
ACCENT = QColor("#4a9eff")
CAPSULE = QRect(GAP, HERO_H + 40, 200, 300)
WIDE = QRect(CAPSULE.right() + 1 + GAP, HERO_H + 40, 460, 215)


def compose(name: str, images: dict[Art, QImage | None], new: Art | None = None) -> QPixmap:
    """Draw the page. `images` holds what each slot would show; `new` is the slot being tried out."""
    out = QPixmap(WIDTH, CAPSULE.bottom() + GAP)
    out.fill(QColor("#1b2838"))
    p = QPainter(out)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    def draw(art, box, label):
        image = images.get(art)
        if image is None or image.isNull():
            p.fillRect(box, QColor("#2a3a4d"))
            p.setPen(QColor("#8f98a0"))
            p.drawText(box, Qt.AlignCenter, f"No {label.lower()} art")
            return
        size = image.size().scaled(box.size(), Qt.KeepAspectRatioByExpanding)  # fill the slot, cropping the rest
        target = QRect(box.topLeft(), size)
        target.moveCenter(box.center())
        p.setClipRect(box)
        p.drawImage(target, image)
        p.setClipping(False)

    hero = QRect(0, 0, WIDTH, HERO_H)
    draw(Art.HERO, hero, "Hero")
    # shortcut: always Steam's default logo spot (bottom left, half size); read {appid}.json if moved logos matter
    logo_box = QRect(GAP, HERO_H // 2 - GAP, WIDTH // 2, HERO_H // 2)
    logo = images.get(Art.LOGO)
    if logo is None or logo.isNull():  # Steam writes the game's name when there is no logo
        font = p.font()
        p.save()
        font.setPixelSize(36)
        font.setBold(True)
        p.setFont(font)
        p.setPen(Qt.white)
        p.drawText(logo_box, Qt.AlignLeft | Qt.AlignBottom | Qt.TextWordWrap, name)
        p.restore()
    else:
        target = QRect(logo_box.topLeft(), logo.size().scaled(logo_box.size(), Qt.KeepAspectRatio))
        target.moveBottom(logo_box.bottom())
        p.drawImage(target, logo)
    for art, box, label in ((Art.CAPSULE, CAPSULE, "Capsule"), (Art.WIDE, WIDE, "Wide")):
        draw(art, box, label)
        p.setPen(ACCENT if art is new else QColor("#c7d5e0"))
        p.drawText(box.x(), box.y() - 10, label + (" (new)" if art is new else ""))
    p.end()
    return out


def show(parent, name: str, images: dict[Art, QImage | None], new: Art | None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"Steam preview — {name}")
    page = QLabel()
    page.setPixmap(compose(name, images, new))
    page.setAccessibleName(f"Mock Steam library page for {name}")
    note = QLabel("A close mock-up, not Steam itself. Nothing has been changed yet.")
    layout = QVBoxLayout(dialog)
    layout.addWidget(page)
    layout.addWidget(note)
    dialog.exec()
    dialog.deleteLater()
