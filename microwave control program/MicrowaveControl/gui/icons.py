"""Small line icons for the bench and tab bar, drawn at twice display resolution."""
from PySide6 import QtCore as C, QtGui as G
from PySide6.QtSvg import QSvgRenderer

PATHS = {
    "scope":"M2 15h4l2-5 3 10 3-17 3 12h5",
    "bench":"M4 3h16v7H4z M4 14h16v7H4z M7 6.5h3 M7 17.5h3 M16 6.5h1 M16 17.5h1",
    "spectrum":"M2 19h4l2-4 2 2 3-14 3 13 2-3 2 6h2",
    "source":"M2 18h3V6h7v12h7V6h3",
    "scan":"M3 3v18h18 M6 15h3v3H6z M11 10h3v3h-3z M16 5h3v3h-3z",
    "map":"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    "analysis":"M3 3v18h18 M6 16l5-6 3 3 6-8",
    "settings":"M3 5h5m4 0h9M3 12h11m4 0h3M3 19h3m4 0h11 M8 3h4v4H8z M14 10h4v4h-4z M6 17h4v4H6z",
}


def icon(name, size=20, color="#69d9f0", tile=False):
    rect = '<rect width="32" height="32" rx="7" fill="#174054"/>' if tile else ''
    transform = "translate(4 4)" if tile else "scale(1.33)"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">{rect}'
           f'<path transform="{transform}" stroke="{color}" stroke-width="1.9" fill="none" '
           f'stroke-linecap="round" stroke-linejoin="round" d="{PATHS[name]}"/></svg>')
    pix = G.QPixmap(2*size, 2*size)
    pix.fill(C.Qt.transparent)
    painter = G.QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return G.QIcon(pix)
