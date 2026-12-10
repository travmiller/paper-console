"""
QR Code module for printing QR codes offline.

Supports multiple QR code types:
- Plain text
- URLs
- WiFi credentials
- Contact cards (vCard)
- Phone numbers
- SMS
- Email addresses
"""

from app.config import QRCodeConfig
from app.receipt_notices import print_not_set_up
from app.drivers.printer_mock import PrinterDriver
from app.module_registry import register_module
from app.wifi_manager import generate_wifi_qr_payload
from app import receipt
from app import receipt_draw as rd
from app.receipt import print_top

CODE_SIZE = 180  # dots wide, about 28 mm


def _generate_vcard(first_name: str, last_name: str = "", phone: str = "", email: str = "") -> str:
    """Generate vCard QR code string format."""
    full_name = f"{first_name} {last_name}".strip()
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"N:{last_name};{first_name};;;",
        f"FN:{full_name}",
    ]
    if phone:
        lines.append(f"TEL:{phone}")
    if email:
        lines.append(f"EMAIL:{email}")
    lines.append("END:VCARD")
    return "\n".join(lines)


def _generate_phone(phone: str) -> str:
    """Generate phone number QR code string."""
    return f"tel:{phone}"


def _generate_sms(phone: str, message: str = "") -> str:
    """Generate SMS QR code string."""
    if message:
        return f"sms:{phone}?body={message}"
    return f"sms:{phone}"


def _generate_email(email: str, subject: str = "", body: str = "") -> str:
    """Generate email QR code string."""
    result = f"mailto:{email}"
    params = []
    if subject:
        params.append(f"subject={subject}")
    if body:
        params.append(f"body={body}")
    if params:
        result += "?" + "&".join(params)
    return result


@register_module(
    type_id="qrcode",
    label="QR Code",
    description="A QR code for a link, your Wi-Fi, a contact card and more",
    icon="qr-code",
    offline=True,
    category="utilities",
    config_schema={
        "type": "object",
        "description": "A QR code for a link, your Wi-Fi, a contact card and more.",
        "properties": {
            "qr_type": {
                "type": "string",
                "title": "What the code holds",
                "enum": ["url", "text", "wifi", "contact", "email", "phone", "sms"],
                "enumNames": ["Link", "Text", "Wi-Fi", "Contact", "Email", "Call", "Message"],
                "default": "text"
            },

            "text_content": {"type": "string", "title": "Text"},
            "url_content": {"type": "string", "title": "Link"},
            "email_address": {"type": "string", "title": "Email address"},
            "sms_phone": {"type": "string", "title": "Phone number"},
            "phone_number": {"type": "string", "title": "Phone number"},

            # WiFi Specifics
            "wifi_ssid": {"type": "string", "title": "Network name"},
            "wifi_password": {"type": "string", "title": "Password"},
            "wifi_security": {
                "type": "string",
                "title": "Security",
                "enum": ["WPA", "WEP", "nopass"],
                "enumNames": ["WPA, WPA2 or WPA3 (most networks)", "WEP (older networks)", "No password"],
                "default": "WPA",
            },

            # Contact Specifics
            "contact_name": {"type": "string", "title": "First name"},
            "contact_last_name": {"type": "string", "title": "Last name"},
            "contact_phone": {"type": "string", "title": "Phone"},
            "contact_email": {"type": "string", "title": "Email"},
        }
    },
    ui_schema={
        "qr_type": {
            "ui:widget": "chips",
            "ui:enumIcons": {
                "url": "link", "text": "text-t", "wifi": "wifi-high", "contact": "address-book",
                "email": "at", "phone": "phone", "sms": "chat-text",
            },
        },
        "text_content": {
            "ui:widget": "textarea",
            "ui:showWhen": {"field": "qr_type", "value": "text"}
        },
        "url_content": {
            "ui:placeholder": "https://",
            "ui:showWhen": {"field": "qr_type", "value": "url"}
        },
        "email_address": {
            "ui:showWhen": {"field": "qr_type", "value": "email"}
        },
        "sms_phone": {
            "ui:showWhen": {"field": "qr_type", "value": "sms"}
        },
        "phone_number": {
            "ui:showWhen": {"field": "qr_type", "value": "phone"}
        },
        "wifi_ssid": {
            "ui:showWhen": {"field": "qr_type", "value": "wifi"}
        },
        "wifi_password": {
            "ui:widget": "password",
            "ui:showWhen": {"field": "qr_type", "value": "wifi"}
        },
        "wifi_security": {
            "ui:widget": "select",
            "ui:showWhen": {"field": "qr_type", "value": "wifi"}
        },
        "contact_name": {
            "ui:showWhen": {"field": "qr_type", "value": "contact"}
        },
        "contact_last_name": {
            "ui:showWhen": {"field": "qr_type", "value": "contact"}
        },
        "contact_phone": {
            "ui:showWhen": {"field": "qr_type", "value": "contact"}
        },
        "contact_email": {
            "ui:showWhen": {"field": "qr_type", "value": "contact"}
        }
    }
)
def format_qrcode_receipt(printer: PrinterDriver, config: dict, module_name: str = None):
    """Print a QR code based on configuration."""
    # Map independent fields to content
    if isinstance(config, dict):
        qtype = config.get("qr_type", "text")
        if qtype == "text":
            config["content"] = config.get("text_content", "")
        elif qtype == "url":
            config["content"] = config.get("url_content", "")
        elif qtype == "email":
            config["content"] = config.get("email_address", "")
        elif qtype == "sms":
            config["content"] = config.get("sms_phone", "")
        elif qtype == "phone":
            config["content"] = config.get("phone_number", "")
            
    qr_config = QRCodeConfig(**config) if isinstance(config, dict) else config
    
    print_top(printer, module_name or "QR CODE", icon="qr-code")

    # Each type gives the data to encode, an action line, and what to print under
    # the code so the receipt still says what it holds once it's on the fridge.
    qr_type = qr_config.qr_type.lower()
    content = (qr_config.content or "").strip()
    qr_data = ""
    action = ""
    title = ""
    lines = []

    if qr_type == "wifi":
        if qr_config.wifi_ssid:
            qr_data = generate_wifi_qr_payload(
                ssid=qr_config.wifi_ssid,
                password=qr_config.wifi_password,
                security=qr_config.wifi_security,
                hidden=qr_config.wifi_hidden,
            )
        action = "Scan to join the Wi-Fi"
        title = qr_config.wifi_ssid
        if qr_config.wifi_security.upper() != "NOPASS":
            lines.append(f"Password: {qr_config.wifi_password}")
        else:
            lines.append("Open network, no password")
    elif qr_type == "contact":
        full_name = f"{qr_config.contact_name} {qr_config.contact_last_name}".strip()
        if full_name or qr_config.contact_phone or qr_config.contact_email:
            qr_data = _generate_vcard(
                first_name=qr_config.contact_name,
                last_name=qr_config.contact_last_name,
                phone=qr_config.contact_phone,
                email=qr_config.contact_email,
            )
        action = "Scan to add the contact"
        title = full_name
        lines = [x for x in (qr_config.contact_phone, qr_config.contact_email) if x]
    elif qr_type == "phone":
        qr_data = _generate_phone(content) if content else ""
        action, title = "Scan to call", content
    elif qr_type == "sms":
        qr_data = _generate_sms(content) if content else ""
        action, title = "Scan to text", content
    elif qr_type == "email":
        qr_data = _generate_email(content) if content else ""
        action, title = "Scan to email", content
    elif qr_type == "url":
        if content:
            qr_data = content if content.startswith(("http://", "https://")) else "https://" + content
        action = "Scan to open the link"
        lines = [content]
    else:  # plain text
        qr_data = content
        action = "Scan to read"
        text_lines = content.split("\n")
        lines = text_lines[:3] + (["..."] if len(text_lines) > 3 else [])

    if not qr_data:
        print_not_set_up(printer, "what the QR code should hold")
        return

    code = receipt.qr_image(qr_data, target=CODE_SIZE, error_correction=qr_config.error_correction, grow=True)

    def render_code(width):
        image, _ = rd.canvas(width, code.height)
        image.paste(code, ((width - code.width) // 2, 0))
        return image

    receipt.print_drawn(printer, render_code, space_after=16, text=qr_data)
    if title:
        receipt.print_headline(printer, title, size=22, align="center", space_after=2)
    for line in lines:
        if line.strip():
            receipt.print_headline(printer, line, size=18, line=24, weight="regular", align="center", space_after=0)
    receipt.space(printer, 6)
    receipt.print_headline(printer, action, size=18, line=24, weight="medium", align="center", space_after=0)
