"""登录二维码渲染。

把扫码深链渲染成 PNG；依赖 ``qrcode[pil]``，导入失败时返回 None，
调用方回退为发送链接文本（深链无法直接点击，但至少可见）。
"""

from __future__ import annotations

from io import BytesIO


def render_qr_png(text: str, *, box_size: int = 8) -> bytes | None:
    try:
        import qrcode
    except ImportError:  # pragma: no cover - 未安装 qrcode 时回退
        return None
    qr = qrcode.QRCode(box_size=box_size, border=2)
    qr.add_data(text)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")  # pyright: ignore[reportCallIssue]
    return buffer.getvalue()


__all__ = ["render_qr_png"]
