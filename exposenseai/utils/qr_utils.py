"""QR code image creation."""
from pathlib import Path

import qrcode
from qrcode.constants import ERROR_CORRECT_M


def make_qr_png(url, path):
    """Create a QR code PNG for `url` and save it at `path`.

    ERROR_CORRECT_M lets the code still scan if a small part is smudged or
    folded, which matters for printed QR cards.
    """
    qr = qrcode.QRCode(
        version=None,              # pick the smallest size that fits the URL
        error_correction=ERROR_CORRECT_M,
        box_size=10,               # pixels per square
        border=4,                  # blank margin (4 squares is the standard)
    )
    qr.add_data(url)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    image.save(str(path))
