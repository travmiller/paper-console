from datetime import datetime
import logging
import base64
import io
from PIL import Image
from app.drivers.printer_mock import PrinterDriver
from app.module_registry import register_module
from app import receipt
from app import receipt_draw as rd
from app.receipt import print_top
from app.receipt_notices import print_notice, print_not_set_up
from app.config import current_datetime

logger = logging.getLogger(__name__)

MAX_WIDTH = 384  # Max width for most thermal printers in pixels

STYLES = ["full", "photo"]


@register_module(
    type_id="image",
    label="Image",
    description="Prints a photo or picture you upload",
    icon="image",
    offline=True,
    category="utilities",
    config_schema={
        "type": "object",
        "description": "Prints a photo or picture you upload.",
        "properties": {
            "image_data": {
                "type": "string",
                "title": "Picture",
                "format": "data-url",
            },
            "style": {
                "type": "string",
                "title": "Style",
                "enum": STYLES,
                "enumNames": ["Full width", "Instant photo"],
                "default": "full",
            },
            "caption": {
                "type": "string",
                "title": "Caption",
                "description": "Printed under the picture.",
            },
        },
        "required": ["image_data"]
    },
    ui_schema={
        "image_data": {
            "ui:widget": "image",
            "ui:options": {
                "accept": ".jpg,.jpeg,.png"
            }
        },
        "style": {
            "ui:enumHelp": {
                "full": "The picture across the paper, under the usual top.",
                "photo": "In a white frame with your caption and the date. No top.",
            },
        },
        "caption": {"ui:optional": True},
    }
)
def format_image_receipt(printer: PrinterDriver, config, module_name="IMAGE"):
    config = config or {}
    image_data = config.get("image_data")
    if not image_data:
        print_not_set_up(printer, "an image")
        return
    try:
        if "," in image_data:  # strip a data URL prefix
            image_data = image_data.split(",")[1]
        img = Image.open(io.BytesIO(base64.b64decode(image_data)))
        img.load()
    except Exception as e:
        logger.error(f"Failed to decode image from config: {e}")
        print_notice(printer, "Couldn't open this image.", "Upload it again in Settings as a JPG or PNG.", icon="image-broken")
        return

    caption = (config.get("caption") or "").strip()
    if config.get("style") == "photo":
        print_instant_photo(printer, img, caption)
    else:
        print_image_receipt(printer, img, module_name, caption)


def resize_and_convert_image(raw_data_uri):
    """Converts raw upload into a compact 1-bit PNG base64 string for config storage."""    
    if "," in raw_data_uri:
        raw_data_uri = raw_data_uri.split(",")[1]

    img_bytes = base64.b64decode(raw_data_uri)

    with Image.open(io.BytesIO(img_bytes)) as img:
        # Resize to printer width (384px) to save space in config.json
        if img.width > MAX_WIDTH:
            ratio = MAX_WIDTH / float(img.width)
            img = img.resize((MAX_WIDTH, int(img.height * ratio)), Image.LANCZOS)
        
        # Convert to 1-bit dithered
        img = img.convert("1")
        
        buf = io.BytesIO()
        img.save(buf, format="PNG")

        return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"

def print_image_receipt(printer: PrinterDriver, image, title, caption: str = ""):
    if not image:
        return

    print_top(printer, title, icon="image")
    printer.print_image(image)
    if caption:
        receipt.print_headline(printer, caption, size=18, line=24, space_after=0)


PHOTO_BORDER = 2
PHOTO_INSET = 16


def _on_white(image: Image.Image) -> Image.Image:
    """Greyscale, with any transparent areas printed as white paper."""
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        paper = Image.new("RGBA", image.size, (255, 255, 255, 255))
        image = Image.alpha_composite(paper, image)
    return image.convert("L")


def _render_instant_photo(width: int, image: Image.Image, caption: str, printed: str):
    inner = width - 2 * PHOTO_INSET
    picture = _on_white(image)
    height = max(1, round(picture.height * inner / picture.width))
    height = min(height, inner * 2)  # keep very tall pictures to a sensible length
    picture = picture.resize((inner, height), Image.LANCZOS).convert("1")

    caption_font = rd.font("medium_italic", 22)
    date_font = rd.font("regular", 18)
    caption_lines = rd.wrap(rd.clean(caption, caption_font), caption_font, inner) if caption else []
    text_height = 20 + len(caption_lines) * 30 + 24 + 6
    total = PHOTO_INSET + height + text_height + PHOTO_INSET
    frame, draw = rd.canvas(width, total)
    draw.rectangle([0, 0, width - 1, total - 1], outline=rd.BLACK, width=PHOTO_BORDER)
    frame.paste(picture, (PHOTO_INSET, PHOTO_INSET))
    y = PHOTO_INSET + height + 20
    for line in caption_lines:
        rd.text(draw, (width // 2, y + 22), line, caption_font, anchor="ms")
        y += 30
    rd.text(draw, (width // 2, y + 18), printed, date_font, anchor="ms")
    return frame


def print_instant_photo(printer: PrinterDriver, image, caption: str = "", now=None):
    """The picture in a frame with a handwritten-style caption and the date, no top."""
    now = now or current_datetime()
    printed = f"printed {now.strftime('%b')} {now.day}, {now.year}"
    receipt.print_drawn(
        printer,
        lambda width: _render_instant_photo(width, image, caption, printed),
        text="\n".join(x for x in (caption, printed) if x),
    )
